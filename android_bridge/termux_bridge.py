#!/usr/bin/env python3
"""Zero-dependency Android Termux companion bridge for imessage-hub (`android_http` transport).

Run this directly on your Android phone inside Termux (with Termux:API installed):

    pkg install python termux-api
    ANDROID_BRIDGE_TOKEN="<your-token>" python3 termux_bridge.py

By default, listens strictly on 127.0.0.1:8766 for safe USB forwarding:
    adb forward tcp:8766 tcp:8766

For Wi-Fi LAN or Tailscale use, pass `--host 0.0.0.0` (Bearer token auth is always mandatory).
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import secrets
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse


def _parse_termux_timestamp(raw: Any) -> tuple[str, float]:
    """Parse Termux `received` timestamp ('YYYY-MM-DD HH:MM:SS' or epoch ms) to (ISO8601, unix_sec)."""
    if raw is None or raw == "":
        return "", 0.0
    if isinstance(raw, (int, float)):
        sec = float(raw) / 1000.0 if float(raw) > 1e11 else float(raw)
        iso = datetime.fromtimestamp(sec, tz=timezone.utc).replace(microsecond=0).isoformat()
        return iso, sec
    text = str(raw).strip()
    if text.isdigit():
        return _parse_termux_timestamp(int(text))
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(text, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat(), dt.timestamp()
        except ValueError:
            continue
    return text, 0.0


def _stable_thread_id(number: str, raw_thread_id: Any = None) -> int:
    if raw_thread_id is not None and str(raw_thread_id).isdigit():
        return int(raw_thread_id)
    digits = "".join(ch for ch in (number or "") if ch.isdigit())
    key = digits[-10:] if len(digits) >= 10 else (digits or (number or "unknown").lower())
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


class TermuxBackend:
    """Adapter around Termux:API CLI commands (`termux-sms-list`, `termux-sms-send`, `termux-contact-list`)."""

    def __init__(
        self,
        *,
        runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
        device_name: str | None = None,
    ) -> None:
        self._runner = runner or self._default_runner
        self._device_name = device_name or os.environ.get("ANDROID_DEVICE_NAME") or "android-termux"

    @staticmethod
    def _default_runner(cmd: list[str]) -> tuple[int, str, str]:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        return proc.returncode, proc.stdout or "", proc.stderr or ""

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "platform": "android",
            "bridge": "termux_bridge",
            "device": self._device_name,
            "capabilities": ["sms", "contacts"],
            "termux_sms_list": bool(shutil.which("termux-sms-list")) if self._runner == self._default_runner else True,
            "termux_sms_send": bool(shutil.which("termux-sms-send")) if self._runner == self._default_runner else True,
        }

    def list_raw_sms(self, *, limit: int = 500, sms_type: str = "all") -> list[dict[str, Any]]:
        rc, out, err = self._runner(["termux-sms-list", "-l", str(limit), "-t", sms_type])
        if rc != 0:
            raise RuntimeError(f"termux-sms-list failed (rc={rc}): {err.strip() or out.strip()}")
        if not out.strip():
            return []
        raw_items = json.loads(out)
        if not isinstance(raw_items, list):
            return []
        normalized: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_items, start=1):
            if not isinstance(item, dict):
                continue
            rowid = int(item.get("_id") or item.get("id") or idx)
            number = str(item.get("number") or item.get("address") or "").strip()
            thread_id = _stable_thread_id(number, item.get("threadid") or item.get("thread_id"))
            msg_type = str(item.get("type") or "inbox").lower()
            is_from_me = msg_type not in {"inbox", "1"}
            iso_ts, unix_ts = _parse_termux_timestamp(item.get("received") or item.get("date"))
            is_read = bool(item.get("read", True)) if "read" in item else is_from_me
            normalized.append(
                {
                    "rowid": rowid,
                    "chat_id": thread_id,
                    "chat_identifier": number,
                    "chat_display_name": str(item.get("sender") or number),
                    "timestamp": iso_ts,
                    "timestamp_unix": unix_ts,
                    "sender_handle": "me" if is_from_me else number,
                    "sender_name": "Me" if is_from_me else str(item.get("sender") or number),
                    "is_from_me": is_from_me,
                    "is_read": is_read,
                    "service": "SMS",
                    "text": str(item.get("body") or ""),
                    "attachments": [],
                }
            )
        normalized.sort(key=lambda m: (m["rowid"], m["timestamp_unix"]))
        return normalized

    def list_chats(self, *, limit: int = 25, query: str = "") -> list[dict[str, Any]]:
        msgs = self.list_raw_sms(limit=max(limit * 20, 400))
        by_chat: dict[int, dict[str, Any]] = {}
        for m in msgs:
            cid = int(m["chat_id"])
            ident = str(m["chat_identifier"])
            display = str(m["chat_display_name"] or ident)
            entry = by_chat.get(cid)
            if entry is None:
                entry = {
                    "chat_id": cid,
                    "chat_identifier": ident,
                    "guid": f"SMS;-;{ident}",
                    "display_name": display,
                    "service": "SMS",
                    "is_group": False,
                    "participants": [{"handle": ident, "name": display, "service": "SMS"}] if ident else [],
                    "last_message_at": m["timestamp"],
                    "last_message_rowid": m["rowid"],
                    "last_message_is_from_me": m["is_from_me"],
                    "last_message_preview": m["text"][:160],
                    "message_count": 0,
                    "_sort": (m["timestamp_unix"], m["rowid"]),
                }
                by_chat[cid] = entry
            entry["message_count"] += 1
            if (m["timestamp_unix"], m["rowid"]) >= entry["_sort"]:
                entry["_sort"] = (m["timestamp_unix"], m["rowid"])
                entry["last_message_at"] = m["timestamp"]
                entry["last_message_rowid"] = m["rowid"]
                entry["last_message_is_from_me"] = m["is_from_me"]
                entry["last_message_preview"] = m["text"][:160]

        ordered = sorted(by_chat.values(), key=lambda c: c["_sort"], reverse=True)
        q = query.strip().lower()
        out: list[dict[str, Any]] = []
        for c in ordered:
            c.pop("_sort", None)
            if q and q not in f"{c['display_name']} {c['chat_identifier']}".lower():
                continue
            out.append(c)
            if len(out) >= limit:
                break
        return out

    def read_chat(self, chat_id: int, *, limit: int = 30) -> dict[str, Any]:
        msgs = [m for m in self.list_raw_sms(limit=1000) if int(m["chat_id"]) == int(chat_id)]
        if not msgs:
            return {"chat": None, "messages": []}
        ident = str(msgs[-1]["chat_identifier"])
        display = str(msgs[-1]["chat_display_name"] or ident)
        return {
            "chat": {
                "chat_id": int(chat_id),
                "chat_identifier": ident,
                "display_name": display,
                "service": "SMS",
                "participants": [{"handle": ident, "name": display, "service": "SMS"}] if ident else [],
            },
            "messages": msgs[-limit:],
        }

    def messages_since(self, since_rowid: int, *, limit: int = 100) -> dict[str, Any]:
        all_msgs = self.list_raw_sms(limit=1000)
        latest = max((int(m["rowid"]) for m in all_msgs), default=0)
        newer = [m for m in all_msgs if int(m["rowid"]) > int(since_rowid)][:limit]
        return {"latest_rowid": latest, "messages": newer}

    def unread_messages(self, *, limit: int = 50) -> list[dict[str, Any]]:
        inbox = self.list_raw_sms(limit=500, sms_type="inbox")
        unread = [m for m in inbox if not m["is_from_me"] and not m["is_read"]]
        unread.reverse()
        return unread[:limit]

    def search_messages(
        self,
        *,
        query: str,
        direction: str = "all",
        chat_id: int | None = None,
        contact: str | None = None,
        limit: int = 30,
        scan_window: int = 2000,
    ) -> list[dict[str, Any]]:
        q = query.strip().lower()
        if not q:
            return []
        sms_type = "sent" if direction == "from_me" else ("inbox" if direction == "from_others" else "all")
        msgs = self.list_raw_sms(limit=min(scan_window, 2000), sms_type=sms_type)
        hits: list[dict[str, Any]] = []
        for m in reversed(msgs):
            if chat_id is not None and int(m["chat_id"]) != int(chat_id):
                continue
            if contact and contact.lower() not in f"{m['chat_display_name']} {m['chat_identifier']}".lower():
                continue
            if q in m["text"].lower():
                hits.append(m)
                if len(hits) >= limit:
                    break
        return hits

    def sent_messages(self, *, limit: int = 1000, contact: str | None = None) -> list[dict[str, Any]]:
        msgs = self.list_raw_sms(limit=limit, sms_type="sent")
        if contact:
            q = contact.strip().lower()
            msgs = [
                m
                for m in msgs
                if q in f"{m['chat_display_name']} {m['chat_identifier']}".lower()
            ]
        return msgs[-limit:]

    def list_contacts(self) -> list[dict[str, Any]]:
        rc, out, err = self._runner(["termux-contact-list"])
        if rc != 0:
            raise RuntimeError(f"termux-contact-list failed (rc={rc}): {err.strip() or out.strip()}")
        if not out.strip():
            return []
        raw = json.loads(out)
        grouped: dict[str, list[str]] = {}
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            number = str(item.get("number") or "").strip()
            if name and number:
                grouped.setdefault(name, [])
                if number not in grouped[name]:
                    grouped[name].append(number)
        return [{"name": n, "handles": hs} for n, hs in grouped.items()]

    def send_sms(self, *, to: str, body: str, attachment_filename: str | None = None) -> dict[str, Any]:
        if attachment_filename:
            raise RuntimeError(
                "termux-sms-send supports text SMS only; MMS attachments require a custom Android companion app."
            )
        if not to.strip() or not body.strip():
            raise ValueError("'to' and 'body' are required.")
        rc, out, err = self._runner(["termux-sms-send", "-n", to.strip(), body])
        if rc != 0:
            raise RuntimeError(f"termux-sms-send failed (rc={rc}): {err.strip() or out.strip()}")
        return {
            "sent": True,
            "via": "android_termux_bridge",
            "service": "SMS",
            "recipient": to.strip(),
            "raw": out.strip(),
        }


def make_bridge_server(
    *,
    host: str,
    port: int,
    token: str,
    backend: TermuxBackend | None = None,
) -> ThreadingHTTPServer:
    """Create a Bearer-authenticated HTTP server serving the `/v1/*` Android bridge API."""
    resolved_backend = backend or TermuxBackend()
    expected_auth = f"Bearer {token}"

    class BridgeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Never log tokens or message bodies
            sys.stderr.write(f"[android-bridge] {self.address_string()} - {format % args}\n")

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _check_auth(self) -> bool:
            auth = self.headers.get("Authorization") or ""
            if not hmac.compare_digest(auth, expected_auth):
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            path = parsed.path.rstrip("/") or "/"
            try:
                if path == "/v1/health":
                    self._send_json(200, resolved_backend.health())
                elif path == "/v1/chats":
                    limit = int(qs.get("limit", ["25"])[0])
                    query = qs.get("query", [""])[0]
                    self._send_json(200, {"chats": resolved_backend.list_chats(limit=limit, query=query)})
                elif path.startswith("/v1/chats/") and path.endswith("/messages"):
                    cid_str = path[len("/v1/chats/") : -len("/messages")]
                    limit = int(qs.get("limit", ["30"])[0])
                    self._send_json(200, resolved_backend.read_chat(int(cid_str), limit=limit))
                elif path.startswith("/v1/messages/since/"):
                    since_str = path[len("/v1/messages/since/") :]
                    limit = int(qs.get("limit", ["100"])[0])
                    self._send_json(200, resolved_backend.messages_since(int(since_str), limit=limit))
                elif path == "/v1/messages/unread":
                    limit = int(qs.get("limit", ["50"])[0])
                    self._send_json(200, {"messages": resolved_backend.unread_messages(limit=limit)})
                elif path == "/v1/messages/search":
                    cid = int(qs["chat_id"][0]) if "chat_id" in qs else None
                    hits = resolved_backend.search_messages(
                        query=qs.get("query", [""])[0],
                        direction=qs.get("direction", ["all"])[0],
                        chat_id=cid,
                        contact=qs.get("contact", [None])[0],
                        limit=int(qs.get("limit", ["30"])[0]),
                        scan_window=int(qs.get("scan_window", ["2000"])[0]),
                    )
                    self._send_json(200, {"messages": hits})
                elif path == "/v1/messages/sent":
                    limit = int(qs.get("limit", ["1000"])[0])
                    contact = qs.get("contact", [None])[0]
                    self._send_json(200, {"messages": resolved_backend.sent_messages(limit=limit, contact=contact)})
                elif path == "/v1/contacts":
                    self._send_json(200, {"contacts": resolved_backend.list_contacts()})
                else:
                    self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            if path != "/v1/send":
                self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {path}"})
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
                if length <= 0 or length > 25 * 1024 * 1024:
                    self._send_json(400, {"ok": False, "error": "Invalid Content-Length"})
                    return
                raw = self.rfile.read(length)
                data = json.loads(raw.decode("utf-8"))
                res = resolved_backend.send_sms(
                    to=str(data.get("to") or ""),
                    body=str(data.get("body") or ""),
                    attachment_filename=data.get("attachment_filename"),
                )
                self._send_json(200, res)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})

    return ThreadingHTTPServer((host, port), BridgeHandler)


def main() -> int:
    parser = argparse.ArgumentParser(description="Android Termux HTTP bridge for imessage-hub")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1 for adb forward)")
    parser.add_argument("--port", type=int, default=8766, help="Bind port (default 8766)")
    parser.add_argument("--token", default=None, help="Shared Bearer token (or set ANDROID_BRIDGE_TOKEN)")
    args = parser.parse_args()

    token = (args.token or os.environ.get("ANDROID_BRIDGE_TOKEN") or "").strip()
    if not token:
        token = secrets.token_urlsafe(32)
        print(
            "[android-bridge] Generated one-time token (copy into `imessage-hub android-token --set`):\n"
            f"  {token}",
            file=sys.stderr,
        )

    server = make_bridge_server(host=args.host, port=args.port, token=token)
    print(f"[android-bridge] Listening on http://{args.host}:{args.port} (auth enabled)", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
