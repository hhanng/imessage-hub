"""Android messaging transports: ADB (USB/Wireless) and HTTP Companion Bridge (Termux/LAN).

Cross-platform (macOS, Linux, Windows). Implements the same `MessagingTransport` contract
as `IMessageClient` so all 40 MCP tools, Voice Twin, prompt-injection quarantine, and the
human approval gateway work identically for Android SMS/MMS/RCS phones.
"""

from __future__ import annotations

import base64
import mimetypes
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from imessage_hub.config import HubConfig, read_android_bridge_token
from imessage_hub.contacts import ContactsResolver, normalize_handle

_ROW_SPLIT_RE = re.compile(r"(?m)^Row:\s+\d+\s+")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def epoch_ms_to_iso(raw_ms: int | float | str | None) -> str:
    """Convert Android Unix epoch milliseconds (or seconds) to UTC ISO8601."""
    if raw_ms is None or raw_ms == "":
        return ""
    try:
        val = float(raw_ms)
    except (TypeError, ValueError):
        return ""
    if val <= 0:
        return ""
    if val > 1e11:
        val /= 1000.0
    try:
        return datetime.fromtimestamp(val, tz=timezone.utc).replace(microsecond=0).isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def iso_to_epoch_seconds(iso_str: str) -> float:
    if not iso_str:
        return 0.0
    try:
        return datetime.fromisoformat(iso_str.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def parse_adb_content_rows(
    stdout: str,
    keys: tuple[str, ...],
) -> list[dict[str, str]]:
    """Parse Android `content query` output safely, preserving commas/newlines in the last column."""
    if not stdout or not stdout.strip():
        return []
    text = stdout.strip()
    if text.startswith("No result found"):
        return []

    chunks = _ROW_SPLIT_RE.split(text)
    rows: list[dict[str, str]] = []
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk:
            continue
        parsed: dict[str, str] = {}
        remainder = chunk
        valid = True
        for idx, key in enumerate(keys):
            prefix = f"{key}="
            if idx == 0:
                if not remainder.startswith(prefix):
                    valid = False
                    break
                remainder = remainder[len(prefix) :]
            if idx + 1 < len(keys):
                next_marker = f", {keys[idx + 1]}="
                if idx == len(keys) - 2:
                    # For 2-column queries like (display_name, data1), split from right so commas
                    # inside display_name ("Doe, Jane") stay intact.
                    pos = remainder.rfind(next_marker) if len(keys) == 2 else remainder.find(next_marker)
                else:
                    pos = remainder.find(next_marker)
                if pos == -1:
                    valid = False
                    break
                val = remainder[:pos]
                remainder = remainder[pos + len(next_marker) :]
            else:
                val = remainder
            parsed[key] = "" if val == "NULL" else val
        if valid and parsed:
            rows.append(parsed)
    return rows


def sanitize_sms_recipient(handle: str) -> str:
    """Validate and normalize an outbound SMS phone number/short-code before shell quoting."""
    clean = _CONTROL_RE.sub("", (handle or "").strip())
    if not clean:
        raise ValueError("Recipient phone number/handle cannot be empty.")
    if len(clean) > 64:
        raise ValueError("Recipient handle is too long.")
    return clean


def list_adb_devices(adb_bin: str = "adb") -> list[dict[str, str]]:
    """Return attached ADB devices from `adb devices -l`."""
    resolved = shutil.which(adb_bin) or (adb_bin if Path(adb_bin).exists() else None)
    if not resolved:
        return []
    try:
        proc = subprocess.run(
            [resolved, "devices", "-l"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except Exception:
        return []
    if proc.returncode != 0:
        return []
    devices: list[dict[str, str]] = []
    for line in proc.stdout.splitlines()[1:]:
        line = line.strip()
        if not line or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        meta: dict[str, str] = {"serial": serial, "state": state}
        for token in parts[2:]:
            if ":" in token:
                k, v = token.split(":", 1)
                meta[k] = v
        devices.append(meta)
    return devices


def _build_chats_from_messages(
    messages: list[dict[str, Any]],
    contacts: ContactsResolver,
    *,
    limit: int = 25,
    query: str = "",
) -> list[dict[str, Any]]:
    """Group flat SMS/MMS message dicts into the canonical hub chat summary format."""
    by_chat: dict[int, dict[str, Any]] = {}
    for msg in messages:
        cid = int(msg["chat_id"])
        handle = str(msg.get("chat_identifier") or msg.get("sender_handle") or "")
        if handle == "me":
            handle = str(msg.get("chat_identifier") or "")
        entry = by_chat.get(cid)
        if entry is None:
            display = contacts.resolve(handle) if handle else f"Thread #{cid}"
            entry = {
                "chat_id": cid,
                "chat_identifier": handle,
                "guid": f"SMS;-;{handle}" if handle else f"SMS;-;{cid}",
                "display_name": display,
                "service": str(msg.get("service") or "SMS"),
                "is_group": False,
                "participants": (
                    [{"handle": handle, "name": display, "service": str(msg.get("service") or "SMS")}]
                    if handle
                    else []
                ),
                "last_message_at": str(msg.get("timestamp") or ""),
                "last_message_rowid": int(msg.get("rowid") or 0),
                "last_message_is_from_me": bool(msg.get("is_from_me")),
                "last_message_preview": str(msg.get("text") or "")[:160],
                "message_count": 0,
                "_last_sort_key": (str(msg.get("timestamp") or ""), int(msg.get("rowid") or 0)),
            }
            by_chat[cid] = entry
        entry["message_count"] += 1
        sort_key = (str(msg.get("timestamp") or ""), int(msg.get("rowid") or 0))
        if sort_key >= entry["_last_sort_key"]:
            entry["_last_sort_key"] = sort_key
            entry["last_message_at"] = str(msg.get("timestamp") or "")
            entry["last_message_rowid"] = int(msg.get("rowid") or 0)
            entry["last_message_is_from_me"] = bool(msg.get("is_from_me"))
            entry["last_message_preview"] = str(msg.get("text") or "")[:160]

    ordered = sorted(by_chat.values(), key=lambda c: c["_last_sort_key"], reverse=True)
    q = query.strip().lower()
    results: list[dict[str, Any]] = []
    for item in ordered:
        item.pop("_last_sort_key", None)
        if q:
            haystack = " ".join(
                [
                    str(item["display_name"]),
                    str(item["chat_identifier"]),
                    " ".join(f"{p['name']} {p['handle']}" for p in item["participants"]),
                ]
            ).lower()
            if q not in haystack:
                continue
        results.append(item)
        if len(results) >= limit:
            break
    return results


class AndroidAdbTransport:
    """Read/send Android SMS and contacts directly over USB or Wireless ADB."""

    transport_name: str = "android_adb"
    supports_live_watch: bool = False

    def __init__(self, cfg: HubConfig, contacts: ContactsResolver) -> None:
        self.cfg = cfg
        self.contacts = contacts
        self._cached_sdk: int | None = None

    def _adb_bin(self) -> str | None:
        configured = self.cfg.transport.adb_bin
        if configured and Path(configured).exists():
            return configured
        return shutil.which(configured or "adb") or shutil.which("adb")

    def _adb_base_cmd(self) -> list[str]:
        adb = self._adb_bin()
        if not adb:
            raise PermissionError(
                "Android `adb` binary not found. Install Android Platform Tools "
                "(e.g. `brew install android-platform-tools` on macOS, `apt install adb` on Linux, "
                "or Google Platform Tools on Windows)."
            )
        cmd = [adb]
        serial = (self.cfg.transport.adb_serial or "").strip()
        if serial:
            cmd.extend(["-s", serial])
        return cmd

    def _run_adb_shell(self, remote_cmd: str, *, timeout: int = 20) -> str:
        cmd = [*self._adb_base_cmd(), "shell", remote_cmd]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            if "no devices" in err.lower() or "not found" in err.lower() or "unauthorized" in err.lower():
                raise PermissionError(f"Android ADB device not ready: {err}")
            raise RuntimeError(f"ADB command failed (rc={proc.returncode}): {err}")
        return proc.stdout or ""

    def _get_android_sdk(self) -> int:
        if self._cached_sdk is not None:
            return self._cached_sdk
        try:
            out = self._run_adb_shell("getprop ro.build.version.sdk", timeout=8).strip()
            self._cached_sdk = int(out)
        except Exception:
            self._cached_sdk = 33
        return self._cached_sdk

    def is_ready(self) -> tuple[bool, str]:
        adb = self._adb_bin()
        if not adb:
            return False, "adb binary not found. Install android-platform-tools."
        devices = list_adb_devices(adb)
        serial = (self.cfg.transport.adb_serial or "").strip()
        if serial:
            matched = [d for d in devices if d["serial"] == serial]
            if not matched:
                return False, f"Configured Android device {serial!r} is not connected via ADB."
            if matched[0]["state"] != "device":
                return False, f"Android device {serial!r} state is {matched[0]['state']!r} (authorize USB debugging on phone)."
            return True, f"connected:{serial}"
        ready = [d for d in devices if d["state"] == "device"]
        if ready:
            return True, f"connected:{ready[0]['serial']}"
        unauth = [d for d in devices if d["state"] == "unauthorized"]
        if unauth:
            return False, f"Android device {unauth[0]['serial']} is unauthorized. Tap 'Allow USB debugging' on your phone."
        return False, "No Android device connected. Plug in via USB or run `adb connect <phone-ip>:<port>`."

    def can_read_chat_db(self) -> tuple[bool, str]:
        return self.is_ready()

    def check_permissions(self) -> dict[str, Any]:
        ready, msg = self.is_ready()
        adb_path = self._adb_bin() or ""
        devices = list_adb_devices(adb_path) if adb_path else []
        ollama_path = shutil.which("ollama")
        return {
            "transport": self.transport_name,
            "transport_ready": ready,
            "transport_message": msg,
            "chat_db_readable": ready,
            "chat_db_message": msg,
            "adb_available": bool(adb_path),
            "adb_path": adb_path,
            "adb_serial": self.cfg.transport.adb_serial,
            "adb_devices": devices,
            "resolved_python_bin": os.path.realpath(sys.executable),
            "contacts_readable": self.contacts.addressbook_accessible,
            "ollama_available": bool(ollama_path),
            "gemini_api_key_set": bool(os.environ.get("GEMINI_API_KEY")),
            "anthropic_api_key_set": bool(os.environ.get("ANTHROPIC_API_KEY")),
        }

    def _query_sms(
        self,
        *,
        where: str = "",
        sort: str = "_id DESC",
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        parts = [
            "content",
            "query",
            "--uri",
            "content://sms",
            "--projection",
            "_id:thread_id:address:date:type:read:body",
        ]
        if where:
            parts.extend(["--where", shlex.quote(where)])
        if sort:
            parts.extend(["--sort", shlex.quote(sort)])
        raw = self._run_adb_shell(" ".join(parts), timeout=25)
        rows = parse_adb_content_rows(
            raw,
            ("_id", "thread_id", "address", "date", "type", "read", "body"),
        )
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                rowid = int(r["_id"])
                thread_id = int(r["thread_id"] or 0)
                msg_type = int(r["type"] or 1)
                is_read = int(r["read"] or 0) != 0
            except ValueError:
                continue
            is_from_me = msg_type != 1
            address = (r["address"] or "").strip()
            ts_iso = epoch_ms_to_iso(r["date"])
            sender_handle = "me" if is_from_me else address
            counterpart_name = self.contacts.resolve(address) if address else f"Thread #{thread_id}"
            out.append(
                {
                    "rowid": rowid,
                    "chat_id": thread_id,
                    "chat_identifier": address,
                    "chat_display_name": counterpart_name,
                    "timestamp": ts_iso,
                    "sender_handle": sender_handle if is_from_me else address,
                    "sender_name": "Me" if is_from_me else counterpart_name,
                    "counterpart_name": counterpart_name,
                    "is_from_me": is_from_me,
                    "is_read": is_read,
                    "service": "SMS",
                    "text": r["body"],
                    "attachments": [],
                }
            )
            if limit is not None and len(out) >= limit:
                break
        return out

    def fetch_contacts(self) -> list[tuple[str, str]]:
        """Read Android Contacts phone numbers via `content://com.android.contacts/data/phones`."""
        try:
            raw = self._run_adb_shell(
                "content query --uri content://com.android.contacts/data/phones --projection display_name:data1",
                timeout=15,
            )
        except Exception:
            return []
        rows = parse_adb_content_rows(raw, ("display_name", "data1"))
        pairs: list[tuple[str, str]] = []
        for r in rows:
            name = (r.get("display_name") or "").strip()
            number = (r.get("data1") or "").strip()
            if name and number:
                pairs.append((name, number))
        return pairs

    def get_latest_rowid(self) -> int:
        rows = self._query_sms(sort="_id DESC", limit=1)
        return int(rows[0]["rowid"]) if rows else 0

    def list_chats(self, limit: int = 25, query: str = "") -> list[dict[str, Any]]:
        msgs = self._query_sms(sort="_id DESC", limit=max(limit * 20, 400))
        return _build_chats_from_messages(msgs, self.contacts, limit=limit, query=query)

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
            for c in self.list_chats(limit=100):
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
        del include_reactions  # SMS does not store iMessage tapback rows separately
        resolved_id = self.resolve_chat_id(chat_id=chat_id, contact=contact)
        if resolved_id is None:
            return None, []
        rows = self._query_sms(where=f"thread_id={int(resolved_id)}", sort="_id DESC", limit=limit)
        if not rows:
            return None, []
        handle = str(rows[0].get("chat_identifier") or "")
        display = self.contacts.resolve(handle) if handle else f"Thread #{resolved_id}"
        chat_info = {
            "chat_id": resolved_id,
            "chat_identifier": handle,
            "display_name": display,
            "service": "SMS",
            "participants": [{"handle": handle, "name": display, "service": "SMS"}] if handle else [],
        }
        return chat_info, list(reversed(rows))

    def search_messages(
        self,
        *,
        query: str,
        contact: str | None = None,
        direction: str = "all",
        limit: int = 30,
        scan_window: int = 4000,
    ) -> list[dict[str, Any]]:
        q = query.strip().lower()
        if not q:
            return []
        where_parts: list[str] = []
        if direction == "from_me":
            where_parts.append("type!=1")
        elif direction == "from_others":
            where_parts.append("type=1")
        if contact:
            cid = self.resolve_chat_id(contact=contact)
            if cid is not None:
                where_parts.append(f"thread_id={int(cid)}")
        rows = self._query_sms(where=" AND ".join(where_parts), sort="_id DESC", limit=scan_window)
        hits: list[dict[str, Any]] = []
        for m in rows:
            if q in str(m.get("text") or "").lower():
                hits.append(m)
                if len(hits) >= limit:
                    break
        return hits

    def get_messages_since_rowid(self, since_rowid: int, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._query_sms(where=f"_id>{int(since_rowid)}", sort="_id ASC", limit=limit)
        # Watcher expects sender_handle = counterpart handle on outgoing rows too (for policy/vault)
        for m in rows:
            if m.get("is_from_me"):
                m["sender_handle"] = str(m.get("chat_identifier") or "")
        return rows

    def list_unread_messages(self, limit: int = 50) -> list[dict[str, Any]]:
        return self._query_sms(where="type=1 AND read=0", sort="_id DESC", limit=limit)

    def get_sent_messages_for_voice(
        self,
        *,
        limit: int = 3000,
        contact: str | None = None,
    ) -> list[dict[str, Any]]:
        where_parts = ["type!=1"]
        if contact:
            cid = self.resolve_chat_id(contact=contact)
            if cid is not None:
                where_parts.append(f"thread_id={int(cid)}")
        rows = self._query_sms(where=" AND ".join(where_parts), sort="_id DESC", limit=limit)
        out: list[dict[str, Any]] = []
        for m in reversed(rows):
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
        return out

    def _build_isms_shell_command(self, recipient: str, body: str, sdk: int) -> str:
        """Build a shell-quoted `service call isms` command safe against shell metacharacters."""
        q_dest = shlex.quote(recipient)
        q_body = shlex.quote(body)
        if sdk >= 30:
            # Android 11–15: ISms.sendTextForSubscriber(subId, callingPkg, attributionTag, dest, sc, text, sentIntent, deliveryIntent, persistMessage)
            return (
                f"service call isms 7 i32 0 s16 com.android.shell s16 null "
                f"s16 {q_dest} s16 null s16 {q_body} s16 null s16 null i32 1"
            )
        if sdk == 29:
            return (
                f"service call isms 5 i32 0 s16 com.android.shell "
                f"s16 {q_dest} s16 null s16 {q_body} s16 null s16 null"
            )
        return (
            f"service call isms 7 i32 0 s16 com.android.shell "
            f"s16 {q_dest} s16 null s16 {q_body} s16 null s16 null"
        )

    def _build_termux_adb_shell_command(self, recipient: str, body: str) -> str:
        q_dest = shlex.quote(recipient)
        q_body = shlex.quote(body)
        return f"termux-sms-send -n {q_dest} {q_body}"

    def send_message_now(
        self,
        *,
        recipient_handle: str,
        body: str = "",
        attachment_path: str | None = None,
        chat_id: int | None = None,
        service: str = "auto",
    ) -> dict[str, Any]:
        """Send an SMS via ADB. Only invoked by the approval gateway in `services.py`."""
        del chat_id, service
        if attachment_path:
            raise RuntimeError(
                "Sending MMS/media attachments is not supported over raw ADB `isms`. "
                "Switch to `android_http` with the Termux/Android companion bridge to send attachments."
            )
        if not body or not body.strip():
            raise ValueError("Cannot send an empty SMS message.")
        recipient = sanitize_sms_recipient(recipient_handle)
        method = self.cfg.transport.adb_send_method

        if method == "termux_adb":
            out = self._run_adb_shell(self._build_termux_adb_shell_command(recipient, body), timeout=30)
            return {"sent": True, "via": "android_adb_termux", "service": "SMS", "recipient": recipient, "raw": out.strip()}

        sdk = self._get_android_sdk()
        isms_cmd = self._build_isms_shell_command(recipient, body, sdk)
        try:
            out = self._run_adb_shell(isms_cmd, timeout=30)
            if "SecurityException" in out or "Exception" in out or "error" in out.lower():
                raise RuntimeError(f"Android ISms rejected send: {out.strip()}")
            return {
                "sent": True,
                "via": "android_adb_isms",
                "service": "SMS",
                "recipient": recipient,
                "android_sdk": sdk,
                "raw": out.strip(),
            }
        except Exception as isms_exc:
            if method == "isms":
                raise
            # Auto fallback: try termux-sms-send over adb if installed on the device
            try:
                out = self._run_adb_shell(self._build_termux_adb_shell_command(recipient, body), timeout=30)
                return {
                    "sent": True,
                    "via": "android_adb_termux_fallback",
                    "service": "SMS",
                    "recipient": recipient,
                    "raw": out.strip(),
                }
            except Exception:
                raise RuntimeError(
                    f"Android ADB send failed ({isms_exc}). On Android 14+ OEMs that restrict `service call isms`, "
                    "use `imessage-hub transport android_http` with `android_bridge/termux_bridge.py`."
                ) from isms_exc


class AndroidHttpTransport:
    """Android messaging transport backed by a Bearer-authenticated companion HTTP bridge.

    Works with the bundled `android_bridge/termux_bridge.py` (over USB `adb forward tcp:8766 tcp:8766`
    or LAN/Tailscale) or any compatible Android companion app implementing `/v1/*`.
    """

    transport_name: str = "android_http"
    supports_live_watch: bool = False

    def __init__(self, cfg: HubConfig, contacts: ContactsResolver) -> None:
        self.cfg = cfg
        self.contacts = contacts

    def _base_url(self) -> str:
        raw = (self.cfg.transport.android_bridge_url or "http://127.0.0.1:8766").strip().rstrip("/")
        parsed = urlparse(raw)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Invalid android_bridge_url {raw!r}; must start with http:// or https://")
        return raw

    def _headers(self) -> dict[str, str]:
        token = read_android_bridge_token(self.cfg)
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        req_timeout = timeout or max(5, int(self.cfg.transport.android_bridge_timeout_seconds))
        with httpx.Client(base_url=self._base_url(), trust_env=False, timeout=req_timeout) as client:
            try:
                resp = client.request(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    headers=self._headers(),
                )
            except httpx.ConnectError as exc:
                raise PermissionError(
                    f"Cannot reach Android bridge at {self._base_url()}. "
                    "Start `termux_bridge.py` on your Android phone (and run `adb forward tcp:8766 tcp:8766` if using USB)."
                ) from exc
            except httpx.TimeoutException as exc:
                raise RuntimeError(f"Android bridge timed out on {method} {path}") from exc

        if resp.status_code in {401, 403}:
            raise PermissionError(
                "Android bridge rejected Bearer token. Make sure `~/.imessage-hub/android_bridge_token` "
                "(or ANDROID_BRIDGE_TOKEN) matches the token on your Android phone."
            )
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("error") or resp.json().get("detail") or resp.text
            except ValueError:
                detail = resp.text
            raise RuntimeError(f"Android bridge HTTP {resp.status_code}: {detail}")
        data = resp.json()
        if not isinstance(data, dict):
            raise RuntimeError("Android bridge returned non-object JSON payload.")
        return data

    def is_ready(self) -> tuple[bool, str]:
        try:
            data = self._request("GET", "/v1/health", timeout=6)
        except Exception as exc:
            return False, str(exc)
        if not data.get("ok"):
            return False, str(data.get("error") or "Android bridge reported not ok")
        device = str(data.get("device") or "android")
        return True, f"connected:{device}"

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
            "android_bridge_url": self._base_url(),
            "resolved_python_bin": os.path.realpath(sys.executable),
            "contacts_readable": self.contacts.addressbook_accessible,
            "ollama_available": bool(ollama_path),
            "gemini_api_key_set": bool(os.environ.get("GEMINI_API_KEY")),
            "anthropic_api_key_set": bool(os.environ.get("ANTHROPIC_API_KEY")),
        }

    def _normalize_message(self, raw: dict[str, Any], *, keep_counterpart_sender: bool = False) -> dict[str, Any]:
        is_from_me = bool(raw.get("is_from_me"))
        chat_identifier = str(raw.get("chat_identifier") or raw.get("address") or raw.get("sender_handle") or "")
        if chat_identifier == "me":
            chat_identifier = str(raw.get("recipient") or "")
        counterpart = self.contacts.resolve(chat_identifier) if chat_identifier else str(raw.get("chat_display_name") or "Unknown")
        sender_handle = (
            chat_identifier
            if keep_counterpart_sender
            else ("me" if is_from_me else str(raw.get("sender_handle") or chat_identifier))
        )
        sender_name = "Me" if is_from_me else self.contacts.resolve(sender_handle)
        ts = str(raw.get("timestamp") or "")
        if not ts and raw.get("date_ms"):
            ts = epoch_ms_to_iso(raw["date_ms"])
        return {
            "rowid": int(raw.get("rowid") or 0),
            "chat_id": int(raw["chat_id"]) if raw.get("chat_id") is not None else None,
            "chat_identifier": chat_identifier,
            "chat_display_name": str(raw.get("chat_display_name") or counterpart),
            "timestamp": ts,
            "sender_handle": sender_handle,
            "sender_name": sender_name,
            "counterpart_name": counterpart,
            "is_from_me": is_from_me,
            "is_read": bool(raw.get("is_read", True)),
            "service": str(raw.get("service") or "SMS"),
            "text": str(raw.get("text") or ""),
            "attachments": list(raw.get("attachments") or []),
        }

    def fetch_contacts(self) -> list[tuple[str, str]]:
        try:
            data = self._request("GET", "/v1/contacts", timeout=10)
        except Exception:
            return []
        pairs: list[tuple[str, str]] = []
        for item in data.get("contacts") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            handles = item.get("handles")
            if isinstance(handles, list):
                for h in handles:
                    hs = str(h or "").strip()
                    if name and hs:
                        pairs.append((name, hs))
            elif item.get("handle"):
                hs = str(item["handle"]).strip()
                if name and hs:
                    pairs.append((name, hs))
        return pairs

    def get_latest_rowid(self) -> int:
        data = self._request("GET", "/v1/messages/since/0", params={"limit": 1})
        if data.get("latest_rowid") is not None:
            return int(data["latest_rowid"])
        msgs = data.get("messages") or []
        return max((int(m.get("rowid") or 0) for m in msgs), default=0)

    def list_chats(self, limit: int = 25, query: str = "") -> list[dict[str, Any]]:
        fetch_limit = max(limit * 4, 100) if query.strip() else limit
        data = self._request("GET", "/v1/chats", params={"limit": fetch_limit, "query": ""})
        chats: list[dict[str, Any]] = []
        q = query.strip().lower()
        for raw in data.get("chats") or []:
            ident = str(raw.get("chat_identifier") or "")
            participants = raw.get("participants") or []
            resolved_participants = []
            for p in participants:
                h = str(p.get("handle") or "")
                resolved_participants.append(
                    {
                        "handle": h,
                        "name": self.contacts.resolve(h) if h else str(p.get("name") or ""),
                        "service": str(p.get("service") or raw.get("service") or "SMS"),
                    }
                )
            display = str(raw.get("display_name") or "").strip()
            if not display or display == ident:
                display = self.contacts.resolve(ident) if ident else f"Chat #{raw.get('chat_id')}"
            item = {
                "chat_id": int(raw["chat_id"]),
                "chat_identifier": ident,
                "guid": str(raw.get("guid") or f"SMS;-;{ident}"),
                "display_name": display,
                "service": str(raw.get("service") or "SMS"),
                "is_group": bool(raw.get("is_group", len(resolved_participants) > 1)),
                "participants": resolved_participants
                or ([{"handle": ident, "name": display, "service": str(raw.get("service") or "SMS")}] if ident else []),
                "last_message_at": str(raw.get("last_message_at") or ""),
                "last_message_rowid": int(raw.get("last_message_rowid") or 0),
                "last_message_is_from_me": bool(raw.get("last_message_is_from_me")),
                "last_message_preview": str(raw.get("last_message_preview") or "")[:160],
                "message_count": int(raw.get("message_count") or 0),
            }
            if q:
                haystack = " ".join(
                    [
                        display,
                        ident,
                        " ".join(f"{p['name']} {p['handle']}" for p in item["participants"]),
                    ]
                ).lower()
                if q not in haystack:
                    continue
            chats.append(item)
            if len(chats) >= limit:
                break
        return chats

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
            for c in self.list_chats(limit=100):
                if normalize_handle(c["chat_identifier"]) == norm:
                    return int(c["chat_id"])
                for p in c["participants"]:
                    if normalize_handle(p["handle"]) == norm:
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
        data = self._request("GET", f"/v1/chats/{resolved_id}/messages", params={"limit": limit})
        raw_chat = data.get("chat")
        if not raw_chat:
            return None, []
        ident = str(raw_chat.get("chat_identifier") or "")
        display = str(raw_chat.get("display_name") or "").strip()
        if not display or display == ident:
            display = self.contacts.resolve(ident) if ident else f"Chat #{resolved_id}"
        chat_info = {
            "chat_id": int(raw_chat.get("chat_id", resolved_id)),
            "chat_identifier": ident,
            "display_name": display,
            "service": str(raw_chat.get("service") or "SMS"),
            "participants": raw_chat.get("participants")
            or ([{"handle": ident, "name": display, "service": str(raw_chat.get("service") or "SMS")}] if ident else []),
        }
        messages = [self._normalize_message(m) for m in (data.get("messages") or [])]
        return chat_info, messages

    def search_messages(
        self,
        *,
        query: str,
        contact: str | None = None,
        direction: str = "all",
        limit: int = 30,
        scan_window: int = 4000,
    ) -> list[dict[str, Any]]:
        q = query.strip()
        if not q:
            return []
        params: dict[str, Any] = {
            "query": q,
            "direction": direction,
            "limit": limit,
            "scan_window": scan_window,
        }
        if contact:
            cid = self.resolve_chat_id(contact=contact)
            if cid is not None:
                params["chat_id"] = cid
            else:
                params["contact"] = contact
        data = self._request("GET", "/v1/messages/search", params=params)
        return [self._normalize_message(m) for m in (data.get("messages") or [])][:limit]

    def get_messages_since_rowid(self, since_rowid: int, limit: int = 100) -> list[dict[str, Any]]:
        data = self._request("GET", f"/v1/messages/since/{int(since_rowid)}", params={"limit": limit})
        return [
            self._normalize_message(m, keep_counterpart_sender=True)
            for m in (data.get("messages") or [])
        ][:limit]

    def list_unread_messages(self, limit: int = 50) -> list[dict[str, Any]]:
        data = self._request("GET", "/v1/messages/unread", params={"limit": limit})
        return [self._normalize_message(m) for m in (data.get("messages") or [])][:limit]

    def get_sent_messages_for_voice(
        self,
        *,
        limit: int = 3000,
        contact: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": limit}
        if contact:
            params["contact"] = contact
        data = self._request("GET", "/v1/messages/sent", params=params)
        out: list[dict[str, Any]] = []
        for raw in data.get("messages") or []:
            txt = str(raw.get("text") or "").strip()
            if not txt:
                continue
            ts = str(raw.get("timestamp") or "")
            out.append(
                {
                    "text": txt,
                    "source": "android_sms",
                    "timestamp": float(raw.get("timestamp_unix") or iso_to_epoch_seconds(ts)),
                    "recipient": str(raw.get("recipient") or raw.get("chat_identifier") or ""),
                }
            )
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
        """Send an SMS/MMS via the Android HTTP companion bridge.

        IMPORTANT: Never call directly from MCP tools or watcher; only via `services.py` approval gate.
        """
        if not body and not attachment_path:
            raise ValueError("Cannot send an empty message without text or an attachment.")
        recipient = sanitize_sms_recipient(recipient_handle)
        payload: dict[str, Any] = {
            "to": recipient,
            "body": body,
            "service": "sms" if service in {"auto", "imessage", "sms"} else service,
        }
        if chat_id is not None:
            payload["chat_id"] = int(chat_id)
        if attachment_path:
            p = Path(attachment_path)
            if not p.is_file():
                raise ValueError(f"Attachment file not found: {attachment_path}")
            mime_type, _ = mimetypes.guess_type(str(p))
            payload["attachment_filename"] = p.name
            payload["attachment_mime"] = mime_type or "application/octet-stream"
            payload["attachment_base64"] = base64.b64encode(p.read_bytes()).decode("ascii")

        return self._request(
            "POST",
            "/v1/send",
            json_body=payload,
            timeout=60 if attachment_path else 30,
        )
