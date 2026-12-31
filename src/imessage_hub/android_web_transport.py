"""Google Messages for Web (`android_web`) transport — zero phone app, SMS + RCS + MMS/GIFs.

Pairs once with your Android phone by scanning the QR code at `https://messages.google.com/web/`
using `imessage-hub android-pair`. Session cookies stay strictly local inside
`~/.imessage-hub/google_messages_profile` (`chmod 700`).

Supports macOS, Linux, and Windows with zero cloud relays or phone proxies.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from imessage_hub.android_transport import iso_to_epoch_seconds, sanitize_sms_recipient
from imessage_hub.config import HubConfig
from imessage_hub.contacts import ContactsResolver, normalize_handle

GOOGLE_MESSAGES_URL = "https://messages.google.com/web/conversations"
GOOGLE_MESSAGES_AUTH_URL = "https://messages.google.com/web/authentication"

_CONV_ID_RE = re.compile(r"/conversations/([^/?#]+)")


def playwright_available() -> bool:
    return importlib.util.find_spec("playwright") is not None


class MessagesWebDriver(Protocol):
    """Abstract driver for Google Messages for Web (Playwright in production, fake in tests)."""

    def check_paired(self) -> tuple[bool, str]: ...

    def list_conversations(self, *, limit: int = 25) -> list[dict[str, Any]]: ...

    def read_conversation(self, conversation_id: str, *, limit: int = 30) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]: ...

    def send_message(
        self,
        *,
        recipient: str,
        body: str = "",
        attachment_path: str | None = None,
        conversation_id: str | None = None,
    ) -> dict[str, Any]: ...

    def close(self) -> None: ...


class _AndroidWebStateStore:
    """Persists deterministic `conversation_id -> int chat_id` and monotonic `msg_key -> int rowid`."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {
            "next_chat_id": 1,
            "next_rowid": 1,
            "conv_to_chat": {},
            "chat_to_conv": {},
            "conv_meta": {},
            "msg_to_rowid": {},
        }
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._data.update(raw)
        except Exception:
            pass

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._data, ensure_ascii=False, indent=2).encode("utf-8")
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, payload)
        finally:
            os.close(fd)
        os.chmod(self.path, 0o600)

    def chat_id_for_conversation(self, conv_id: str, meta: dict[str, Any] | None = None) -> int:
        with self._lock:
            conv_to_chat: dict[str, int] = self._data["conv_to_chat"]
            changed = False
            if conv_id in conv_to_chat:
                cid = int(conv_to_chat[conv_id])
            else:
                cid = int(self._data["next_chat_id"])
                self._data["next_chat_id"] = cid + 1
                conv_to_chat[conv_id] = cid
                self._data["chat_to_conv"][str(cid)] = conv_id
                changed = True
            if meta:
                existing = self._data["conv_meta"].get(conv_id) or {}
                merged = {**existing, **{k: v for k, v in meta.items() if v}}
                if merged != existing:
                    self._data["conv_meta"][conv_id] = merged
                    changed = True
            if changed:
                self._save()
            return cid

    def conversation_for_chat_id(self, chat_id: int) -> str | None:
        with self._lock:
            val = self._data["chat_to_conv"].get(str(int(chat_id)))
            return str(val) if val else None

    def meta_for_conversation(self, conv_id: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._data["conv_meta"].get(conv_id) or {})

    def rowid_for_message(self, conv_id: str, msg_fingerprint: str) -> int:
        key = f"{conv_id}:{msg_fingerprint}"
        with self._lock:
            msg_to_rowid: dict[str, int] = self._data["msg_to_rowid"]
            if key in msg_to_rowid:
                return int(msg_to_rowid[key])
            rid = int(self._data["next_rowid"])
            self._data["next_rowid"] = rid + 1
            msg_to_rowid[key] = rid
            # Keep bounded to recent 25k fingerprints to avoid unbounded file growth
            if len(msg_to_rowid) > 25_000:
                oldest = sorted(msg_to_rowid.items(), key=lambda kv: kv[1])[:5_000]
                for k, _ in oldest:
                    msg_to_rowid.pop(k, None)
            self._save()
            return rid

    def latest_rowid(self) -> int:
        with self._lock:
            return max(0, int(self._data["next_rowid"]) - 1)


def _message_fingerprint(msg: dict[str, Any]) -> str:
    raw_id = str(msg.get("message_id") or "").strip()
    if raw_id:
        return raw_id
    basis = "|".join(
        [
            "1" if msg.get("is_from_me") else "0",
            str(msg.get("timestamp") or ""),
            str(msg.get("text") or ""),
            str(len(msg.get("attachments") or [])),
        ]
    )
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:20]


class PlaywrightMessagesWebDriver:
    """Thread-safe persistent-profile Playwright driver for `https://messages.google.com/web/`."""

    def __init__(self, profile_dir: Path, *, headless: bool = True, timeout_seconds: int = 25) -> None:
        self.profile_dir = profile_dir
        self.headless = headless
        self.timeout_ms = max(5, int(timeout_seconds)) * 1000
        # Playwright's sync API must stay on a single dedicated worker thread
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="imessage-hub-gmsg",
        )
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None

    def _run_on_worker(self, fn, *args, **kwargs):
        return self._executor.submit(fn, *args, **kwargs).result()

    def _ensure_page(self) -> Any:
        if self._page is not None and not self._page.is_closed():
            return self._page
        if not playwright_available():
            raise PermissionError(
                "Playwright is not installed. Run:\n"
                "  pip install playwright && playwright install chromium\n"
                "then pair once with `imessage-hub android-pair`."
            )
        from playwright.sync_api import sync_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.profile_dir, 0o700)
        self._pw = sync_playwright().start()
        self._context = self._pw.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_dir),
            headless=self.headless,
            viewport={"width": 1280, "height": 860},
            args=["--disable-blink-features=AutomationControlled"],
        )
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        self._page.set_default_timeout(self.timeout_ms)
        return self._page

    def _ensure_conversations_loaded(self, page: Any) -> tuple[bool, str]:
        if "messages.google.com/web" not in (page.url or ""):
            page.goto(GOOGLE_MESSAGES_URL, wait_until="domcontentloaded", timeout=self.timeout_ms)
        try:
            page.wait_for_selector(
                "mws-conversation-list-item, mw-qr-code, img[alt*='QR'], [data-e2e-start-button]",
                timeout=min(self.timeout_ms, 12_000),
            )
        except Exception:
            pass

        url = (page.url or "").lower()
        qr_visible = bool(
            page.locator("mw-qr-code, canvas[aria-label*='QR'], img[alt*='QR']").count()
            or "/authentication" in url
        )
        if qr_visible and not page.locator("mws-conversation-list-item").count():
            return (
                False,
                "Google Messages for Web is not paired yet. Run `imessage-hub android-pair` and scan the QR code on your Android phone.",
            )
        if page.locator("mws-conversation-list-item, [data-e2e-start-button]").count():
            return True, "paired:google_messages_web"
        return (
            False,
            "Google Messages for Web did not load conversations. Run `imessage-hub android-pair` to sign in or re-pair.",
        )

    def check_paired(self) -> tuple[bool, str]:
        if not playwright_available():
            return (
                False,
                "Playwright is not installed. Install via `pip install playwright && playwright install chromium`.",
            )
        if not self.profile_dir.exists() or not any(self.profile_dir.iterdir()):
            return (
                False,
                "Google Messages for Web is not paired yet. Run `imessage-hub android-pair` and scan the QR code once.",
            )

        def _check():
            page = self._ensure_page()
            return self._ensure_conversations_loaded(page)

        try:
            return self._run_on_worker(_check)
        except Exception as exc:
            return False, str(exc)

    def list_conversations(self, *, limit: int = 25) -> list[dict[str, Any]]:
        def _list():
            page = self._ensure_page()
            ok, err = self._ensure_conversations_loaded(page)
            if not ok:
                raise PermissionError(err)
            if "/conversations" not in (page.url or ""):
                page.goto(GOOGLE_MESSAGES_URL, wait_until="domcontentloaded", timeout=self.timeout_ms)
                page.wait_for_selector("mws-conversation-list-item", timeout=self.timeout_ms)

            raw_items = page.evaluate(
                """(maxItems) => {
                  const nodes = Array.from(document.querySelectorAll('mws-conversation-list-item'));
                  return nodes.slice(0, maxItems).map((el) => {
                    const link = el.querySelector('a[href*="/conversations/"]');
                    const href = link ? (link.getAttribute('href') || '') : '';
                    const nameEl = el.querySelector('[data-e2e-conversation-name], .name, h2, h3');
                    const snipEl = el.querySelector('[data-e2e-conversation-snippet], .snippet-text, .snippet');
                    const tsEl = el.querySelector('mws-relative-timestamp, .timestamp, time');
                    const unread = Boolean(
                      el.querySelector('.unread, [data-e2e-is-unread="true"]') ||
                      el.classList.contains('unread') ||
                      (link && link.getAttribute('aria-label') && /unread/i.test(link.getAttribute('aria-label')))
                    );
                    const snippet = (snipEl ? snipEl.innerText : '').trim();
                    const isFromMe = /^you:/i.test(snippet);
                    return {
                      href,
                      display_name: (nameEl ? nameEl.innerText : '').trim(),
                      snippet: snippet.replace(/^you:\\s*/i, ''),
                      is_from_me: isFromMe,
                      unread,
                      relative_time: (tsEl ? tsEl.innerText : '').trim(),
                    };
                  });
                }""",
                limit,
            )
            results: list[dict[str, Any]] = []
            for item in raw_items or []:
                m = _CONV_ID_RE.search(str(item.get("href") or ""))
                if not m:
                    continue
                conv_id = m.group(1)
                name = str(item.get("display_name") or "").strip() or f"Conversation {conv_id}"
                results.append(
                    {
                        "conversation_id": conv_id,
                        "display_name": name,
                        "handle": name,
                        "service": "RCS/SMS",
                        "last_message_preview": str(item.get("snippet") or "")[:160],
                        "last_message_is_from_me": bool(item.get("is_from_me")),
                        "unread": bool(item.get("unread")),
                        "last_message_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                    }
                )
            return results

        return self._run_on_worker(_list)

    def read_conversation(
        self,
        conversation_id: str,
        *,
        limit: int = 30,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        def _read():
            page = self._ensure_page()
            ok, err = self._ensure_conversations_loaded(page)
            if not ok:
                raise PermissionError(err)
            target_url = f"{GOOGLE_MESSAGES_URL}/{conversation_id}"
            if (page.url or "").rstrip("/") != target_url.rstrip("/"):
                page.goto(target_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            try:
                page.wait_for_selector("mws-message-wrapper, mws-text-message-part", timeout=self.timeout_ms)
            except Exception:
                pass

            payload = page.evaluate(
                """(maxMsgs) => {
                  const headerEl = document.querySelector(
                    'mws-conversation-header h2, [data-e2e-conversation-name], header h2, .title-container'
                  );
                  const title = (headerEl ? headerEl.innerText : '').trim();
                  const subEl = document.querySelector('mws-conversation-header .subtitle, [data-e2e-contact-phone]');
                  const subtitle = (subEl ? subEl.innerText : '').trim();
                  const wrappers = Array.from(document.querySelectorAll('mws-message-wrapper'));
                  const sliced = wrappers.slice(-maxMsgs);
                  const messages = sliced.map((w, idx) => {
                    const isOutgoing = (
                      w.getAttribute('is-outgoing') === 'true' ||
                      w.classList.contains('outgoing') ||
                      Boolean(w.querySelector('.outgoing, [data-e2e-is-outgoing="true"]'))
                    );
                    const textParts = Array.from(
                      w.querySelectorAll('mws-text-message-part, [data-e2e-message-text], .text-msg-content')
                    ).map(p => (p.innerText || '').trim()).filter(Boolean);
                    const text = textParts.join('\\n').trim();
                    const tsEl = w.querySelector('mws-relative-timestamp, [data-e2e-message-timestamp], .timestamp, time');
                    const aria = w.getAttribute('aria-label') || '';
                    const msgId = w.getAttribute('message-id') || w.getAttribute('data-e2e-message-id') || '';
                    return {
                      message_id: msgId,
                      is_from_me: isOutgoing,
                      text,
                      timestamp_hint: (tsEl ? tsEl.innerText : '').trim() || aria,
                      index: idx,
                    };
                  }).filter(m => m.text);
                  return { title, subtitle, messages };
                }""",
                limit,
            )
            title = str((payload or {}).get("title") or "").strip() or f"Conversation {conversation_id}"
            subtitle = str((payload or {}).get("subtitle") or "").strip()
            handle = subtitle if any(ch.isdigit() for ch in subtitle) else title
            chat_info = {
                "conversation_id": conversation_id,
                "display_name": title,
                "handle": handle,
                "service": "RCS/SMS",
            }
            now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
            msgs: list[dict[str, Any]] = []
            for m in (payload or {}).get("messages") or []:
                msgs.append(
                    {
                        "message_id": str(m.get("message_id") or ""),
                        "is_from_me": bool(m.get("is_from_me")),
                        "text": str(m.get("text") or ""),
                        "timestamp": now_iso,
                        "attachments": [],
                    }
                )
            return chat_info, msgs

        return self._run_on_worker(_read)

    def send_message(
        self,
        *,
        recipient: str,
        body: str = "",
        attachment_path: str | None = None,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        def _send():
            page = self._ensure_page()
            ok, err = self._ensure_conversations_loaded(page)
            if not ok:
                raise PermissionError(err)

            if conversation_id:
                target_url = f"{GOOGLE_MESSAGES_URL}/{conversation_id}"
                page.goto(target_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            else:
                page.goto(f"{GOOGLE_MESSAGES_URL}/new", wait_until="domcontentloaded", timeout=self.timeout_ms)
                contact_input = page.locator(
                    "input[data-e2e-contact-input], mws-chips-input input, input[placeholder*='Type a name']"
                ).first
                contact_input.wait_for(state="visible", timeout=self.timeout_ms)
                contact_input.fill(recipient)
                contact_input.press("Enter")
                # Click first suggested contact chip if a dropdown appears
                try:
                    first_opt = page.locator("mws-contact-selector-button, [role='option']").first
                    if first_opt.is_visible(timeout=2000):
                        first_opt.click()
                except Exception:
                    pass

            if attachment_path:
                file_input = page.locator("input[type='file']").first
                file_input.set_input_files(str(attachment_path))
                page.wait_for_timeout(800)

            composer = page.locator(
                "textarea[data-e2e-message-input-box], mws-autosize-textarea textarea, textarea[placeholder*='message' i], [contenteditable='true'][role='textbox']"
            ).first
            composer.wait_for(state="visible", timeout=self.timeout_ms)
            if body:
                composer.click()
                composer.fill(body)

            send_btn = page.locator(
                "button[data-e2e-send-text-button], mws-message-send-button button, button[aria-label*='Send' i]"
            ).first
            try:
                if send_btn.is_visible(timeout=2000) and send_btn.is_enabled():
                    send_btn.click()
                else:
                    composer.press("Enter")
            except Exception:
                composer.press("Enter")

            page.wait_for_timeout(600)
            return {
                "sent": True,
                "via": "google_messages_web",
                "service": "RCS/SMS",
                "recipient": recipient,
                "conversation_id": conversation_id or "",
            }

        return self._run_on_worker(_send)

    def close(self) -> None:
        def _close():
            try:
                if self._context is not None:
                    self._context.close()
            except Exception:
                pass
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception:
                pass
            self._page = None
            self._context = None
            self._pw = None

        try:
            self._run_on_worker(_close)
        except Exception:
            pass
        self._executor.shutdown(wait=False)


def pair_google_messages_interactive(cfg: HubConfig, *, timeout_seconds: int = 180) -> dict[str, Any]:
    """Open a visible local Chromium window at messages.google.com/web so the user can scan QR once."""
    if not playwright_available():
        return {
            "ok": False,
            "error": (
                "Playwright is not installed. Run:\n"
                "  pip install playwright && playwright install chromium"
            ),
        }
    from playwright.sync_api import sync_playwright

    profile_dir = cfg.paths.google_messages_profile_dir
    profile_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(profile_dir, 0o700)

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=False,
            viewport={"width": 1180, "height": 820},
            args=["--disable-blink-features=AutomationControlled"],
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(GOOGLE_MESSAGES_AUTH_URL, wait_until="domcontentloaded", timeout=30_000)
            # Wait until conversations list loads (user scanned QR or signed into Google pairing)
            page.wait_for_selector("mws-conversation-list-item", timeout=timeout_seconds * 1000)
            count = page.locator("mws-conversation-list-item").count()
            return {
                "ok": True,
                "paired": True,
                "profile_dir": str(profile_dir),
                "conversations_detected": count,
            }
        except Exception as exc:
            return {
                "ok": False,
                "paired": False,
                "profile_dir": str(profile_dir),
                "error": f"Pairing timed out or cancelled before conversations loaded: {exc}",
            }
        finally:
            ctx.close()


class GoogleMessagesWebTransport:
    """`MessagingTransport` backed by Google Messages for Web (zero phone app, SMS + RCS + media)."""

    transport_name: str = "android_web"
    supports_live_watch: bool = False

    def __init__(
        self,
        cfg: HubConfig,
        contacts: ContactsResolver,
        *,
        driver: MessagesWebDriver | None = None,
    ) -> None:
        self.cfg = cfg
        self.contacts = contacts
        self._state = _AndroidWebStateStore(cfg.paths.android_web_state_path)
        self._driver: MessagesWebDriver = driver or PlaywrightMessagesWebDriver(
            cfg.paths.google_messages_profile_dir,
            headless=cfg.transport.google_messages_headless,
            timeout_seconds=cfg.transport.google_messages_timeout_seconds,
        )

    def is_ready(self) -> tuple[bool, str]:
        return self._driver.check_paired()

    def can_read_chat_db(self) -> tuple[bool, str]:
        return self.is_ready()

    def check_permissions(self) -> dict[str, Any]:
        ready, msg = self.is_ready()
        ollama_path = shutil.which("ollama")
        return {
            "transport": self.transport_name,
            "transport_ready": ready,
            "transport_message": msg,
            "chat_db_readable": ready,
            "chat_db_message": msg,
            "playwright_available": playwright_available(),
            "google_messages_profile_dir": str(self.cfg.paths.google_messages_profile_dir),
            "resolved_python_bin": os.path.realpath(sys.executable),
            "contacts_readable": self.contacts.addressbook_accessible or ready,
            "ollama_available": bool(ollama_path),
            "gemini_api_key_set": bool(os.environ.get("GEMINI_API_KEY")),
            "anthropic_api_key_set": bool(os.environ.get("ANTHROPIC_API_KEY")),
        }

    def fetch_contacts(self) -> list[tuple[str, str]]:
        """Derive Android contact names/handles from paired Google Messages conversations."""
        try:
            convs = self._driver.list_conversations(limit=100)
        except Exception:
            return []
        pairs: list[tuple[str, str]] = []
        for c in convs:
            name = str(c.get("display_name") or "").strip()
            handle = str(c.get("handle") or "").strip()
            if name and handle:
                pairs.append((name, handle))
        return pairs

    def _to_hub_messages(
        self,
        conv_id: str,
        chat_id: int,
        chat_meta: dict[str, Any],
        raw_messages: list[dict[str, Any]],
        *,
        keep_counterpart_sender: bool = False,
        default_unread: bool = False,
    ) -> list[dict[str, Any]]:
        handle = str(chat_meta.get("handle") or chat_meta.get("display_name") or conv_id)
        display = str(chat_meta.get("display_name") or self.contacts.resolve(handle))
        out: list[dict[str, Any]] = []
        for idx, m in enumerate(raw_messages):
            is_from_me = bool(m.get("is_from_me"))
            fp = _message_fingerprint(m)
            rowid = self._state.rowid_for_message(conv_id, fp)
            is_last = idx == len(raw_messages) - 1
            is_read = True if is_from_me else (not (default_unread and is_last))
            out.append(
                {
                    "rowid": rowid,
                    "chat_id": chat_id,
                    "chat_identifier": handle,
                    "chat_display_name": display,
                    "timestamp": str(m.get("timestamp") or ""),
                    "sender_handle": handle if keep_counterpart_sender else ("me" if is_from_me else handle),
                    "sender_name": "Me" if is_from_me else display,
                    "counterpart_name": display,
                    "is_from_me": is_from_me,
                    "is_read": bool(m.get("is_read", is_read)),
                    "service": str(chat_meta.get("service") or "RCS/SMS"),
                    "text": str(m.get("text") or ""),
                    "attachments": list(m.get("attachments") or []),
                }
            )
        return out

    def list_chats(self, limit: int = 25, query: str = "") -> list[dict[str, Any]]:
        fetch_limit = max(limit * 3, 60) if query.strip() else limit
        convs = self._driver.list_conversations(limit=fetch_limit)
        q = query.strip().lower()
        results: list[dict[str, Any]] = []
        for c in convs:
            conv_id = str(c["conversation_id"])
            handle = str(c.get("handle") or c.get("display_name") or conv_id)
            display = str(c.get("display_name") or self.contacts.resolve(handle))
            cid = self._state.chat_id_for_conversation(
                conv_id,
                meta={"display_name": display, "handle": handle, "service": str(c.get("service") or "RCS/SMS")},
            )
            item = {
                "chat_id": cid,
                "chat_identifier": handle,
                "guid": f"GMSG;-;{conv_id}",
                "display_name": display,
                "service": str(c.get("service") or "RCS/SMS"),
                "is_group": bool(c.get("is_group", False)),
                "participants": [{"handle": handle, "name": display, "service": str(c.get("service") or "RCS/SMS")}],
                "last_message_at": str(c.get("last_message_at") or ""),
                "last_message_rowid": self._state.latest_rowid(),
                "last_message_is_from_me": bool(c.get("last_message_is_from_me")),
                "last_message_preview": str(c.get("last_message_preview") or "")[:160],
                "message_count": int(c.get("message_count") or 1),
                "unread": bool(c.get("unread")),
            }
            if q:
                haystack = f"{display} {handle}".lower()
                if q not in haystack:
                    continue
            results.append(item)
            if len(results) >= limit:
                break
        return results

    def resolve_chat_id(self, chat_id: int | None = None, contact: str | None = None) -> int | None:
        if chat_id is not None:
            return int(chat_id)
        if not contact:
            return None
        matches = self.list_chats(limit=10, query=contact)
        if matches:
            return int(matches[0]["chat_id"])
        norm = normalize_handle(contact)
        if norm:
            for c in self.list_chats(limit=80):
                if normalize_handle(c["chat_identifier"]) == norm:
                    return int(c["chat_id"])
        return None

    def read_chat(
        self,
        *,
        chat_id: int | None = None,
        contact: str | None = None,
        limit: int = 30,
        include_reactions: bool = False,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        del include_reactions
        resolved_id = self.resolve_chat_id(chat_id=chat_id, contact=contact)
        if resolved_id is None:
            return None, []
        conv_id = self._state.conversation_for_chat_id(resolved_id)
        if not conv_id:
            return None, []
        raw_chat, raw_msgs = self._driver.read_conversation(conv_id, limit=limit)
        if raw_chat is None:
            return None, []
        handle = str(raw_chat.get("handle") or raw_chat.get("display_name") or conv_id)
        display = str(raw_chat.get("display_name") or self.contacts.resolve(handle))
        self._state.chat_id_for_conversation(conv_id, meta={"display_name": display, "handle": handle})
        chat_info = {
            "chat_id": resolved_id,
            "chat_identifier": handle,
            "display_name": display,
            "service": str(raw_chat.get("service") or "RCS/SMS"),
            "participants": [{"handle": handle, "name": display, "service": str(raw_chat.get("service") or "RCS/SMS")}],
        }
        messages = self._to_hub_messages(conv_id, resolved_id, chat_info, raw_msgs)
        return chat_info, messages

    def get_latest_rowid(self) -> int:
        # Refresh top recent conversations so fingerprints are registered before anchoring
        try:
            convs = self._driver.list_conversations(limit=10)
            for c in convs[:5]:
                conv_id = str(c["conversation_id"])
                cid = self._state.chat_id_for_conversation(conv_id, meta=c)
                raw_chat, raw_msgs = self._driver.read_conversation(conv_id, limit=10)
                if raw_chat and raw_msgs:
                    self._to_hub_messages(conv_id, cid, raw_chat, raw_msgs, default_unread=bool(c.get("unread")))
        except Exception:
            pass
        return self._state.latest_rowid()

    def get_messages_since_rowid(self, since_rowid: int, limit: int = 100) -> list[dict[str, Any]]:
        convs = self._driver.list_conversations(limit=15)
        collected: list[dict[str, Any]] = []
        for c in convs[:10]:
            conv_id = str(c["conversation_id"])
            cid = self._state.chat_id_for_conversation(conv_id, meta=c)
            raw_chat, raw_msgs = self._driver.read_conversation(conv_id, limit=20)
            if not raw_chat or not raw_msgs:
                continue
            msgs = self._to_hub_messages(
                conv_id,
                cid,
                raw_chat,
                raw_msgs,
                keep_counterpart_sender=True,
                default_unread=bool(c.get("unread")),
            )
            for m in msgs:
                if int(m["rowid"]) > int(since_rowid):
                    collected.append(m)
        collected.sort(key=lambda m: int(m["rowid"]))
        return collected[:limit]

    def list_unread_messages(self, limit: int = 50) -> list[dict[str, Any]]:
        convs = self._driver.list_conversations(limit=40)
        unread_msgs: list[dict[str, Any]] = []
        for c in convs:
            if not c.get("unread"):
                continue
            conv_id = str(c["conversation_id"])
            cid = self._state.chat_id_for_conversation(conv_id, meta=c)
            raw_chat, raw_msgs = self._driver.read_conversation(conv_id, limit=10)
            if not raw_chat or not raw_msgs:
                continue
            msgs = self._to_hub_messages(conv_id, cid, raw_chat, raw_msgs, default_unread=True)
            incoming = [m for m in msgs if not m["is_from_me"]]
            if incoming:
                latest = dict(incoming[-1])
                latest["is_read"] = False
                unread_msgs.append(latest)
            if len(unread_msgs) >= limit:
                break
        return unread_msgs

    def search_messages(
        self,
        *,
        query: str,
        contact: str | None = None,
        direction: str = "all",
        limit: int = 30,
        scan_window: int = 4000,
    ) -> list[dict[str, Any]]:
        del scan_window
        q = query.strip().lower()
        if not q:
            return []
        if contact:
            chat_info, msgs = self.read_chat(contact=contact, limit=50)
            pool = msgs if chat_info else []
        else:
            pool = []
            for c in self._driver.list_conversations(limit=15):
                conv_id = str(c["conversation_id"])
                cid = self._state.chat_id_for_conversation(conv_id, meta=c)
                raw_chat, raw_msgs = self._driver.read_conversation(conv_id, limit=25)
                if raw_chat and raw_msgs:
                    pool.extend(self._to_hub_messages(conv_id, cid, raw_chat, raw_msgs))
        hits: list[dict[str, Any]] = []
        for m in reversed(pool):
            if direction == "from_me" and not m["is_from_me"]:
                continue
            if direction == "from_others" and m["is_from_me"]:
                continue
            if q in str(m.get("text") or "").lower():
                hits.append(m)
                if len(hits) >= limit:
                    break
        return hits

    def get_sent_messages_for_voice(
        self,
        *,
        limit: int = 3000,
        contact: str | None = None,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if contact:
            chat_info, msgs = self.read_chat(contact=contact, limit=min(limit, 80))
            sources = [msgs] if chat_info else []
        else:
            sources = []
            for c in self._driver.list_conversations(limit=20):
                conv_id = str(c["conversation_id"])
                cid = self._state.chat_id_for_conversation(conv_id, meta=c)
                raw_chat, raw_msgs = self._driver.read_conversation(conv_id, limit=40)
                if raw_chat and raw_msgs:
                    sources.append(self._to_hub_messages(conv_id, cid, raw_chat, raw_msgs))
        for msgs in sources:
            for m in msgs:
                if not m.get("is_from_me"):
                    continue
                txt = str(m.get("text") or "").strip()
                if not txt:
                    continue
                out.append(
                    {
                        "text": txt,
                        "source": "android_sms",
                        "timestamp": iso_to_epoch_seconds(str(m.get("timestamp") or "")),
                        "recipient": str(m.get("chat_identifier") or ""),
                    }
                )
                if len(out) >= limit:
                    return out
        return out

    def send_message_now(
        self,
        *,
        recipient_handle: str,
        body: str = "",
        attachment_path: str | None = None,
        chat_id: int | None = None,
        service: str = "auto",
    ) -> dict[str, Any]:
        """Send an SMS/RCS/MMS message via paired Google Messages for Web.

        IMPORTANT: Never call directly from MCP tools or watcher; only via `services.py` approval gate.
        """
        del service
        if not body and not attachment_path:
            raise ValueError("Cannot send an empty message without text or an attachment.")
        recipient = sanitize_sms_recipient(recipient_handle)
        conv_id = self._state.conversation_for_chat_id(chat_id) if chat_id is not None else None
        if not conv_id:
            # Try matching an existing conversation by handle/name so we reply in-thread cleanly
            resolved_cid = self.resolve_chat_id(contact=recipient)
            if resolved_cid is not None:
                conv_id = self._state.conversation_for_chat_id(resolved_cid)
        return self._driver.send_message(
            recipient=recipient,
            body=body,
            attachment_path=attachment_path,
            conversation_id=conv_id,
        )
