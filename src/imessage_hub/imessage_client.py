"""macOS iMessage reader (read-only chat.db + attributedBody decoder + imsg fallback) and sender."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from imessage_hub.config import HubConfig
from imessage_hub.contacts import ContactsResolver, normalize_handle

APPLE_EPOCH_OFFSET = 978307200  # Seconds between 1970-01-01 and 2001-01-01


def apple_timestamp_to_iso(raw_ts: int | float | None) -> str:
    """Convert macOS Messages Core Data timestamp (ns or s since 2001-01-01) to UTC ISO8601."""
    if not raw_ts:
        return ""
    val = float(raw_ts)
    if abs(val) > 1e12:
        val /= 1_000_000_000.0
    elif abs(val) > 1e9:
        val /= 1_000.0
    unix_ts = val + APPLE_EPOCH_OFFSET
    try:
        return datetime.fromtimestamp(unix_ts, tz=timezone.utc).replace(microsecond=0).isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def decode_attributed_body(blob: bytes | memoryview | None) -> str:
    """Extract UTF-8 message text from macOS Messages `attributedBody` typedstream blob.

    Modern macOS (Ventura through macOS 27+) frequently stores message text inside
    `message.attributedBody` while leaving `message.text` NULL.
    """
    if not blob:
        return ""
    data = bytes(blob)
    marker = b"NSString"
    idx = data.find(marker)
    if idx == -1:
        return ""

    # Look for '+' (0x2b) length-prefixed string payload right after NSString preamble
    plus_idx = data.find(b"+", idx + len(marker), idx + len(marker) + 32)
    if plus_idx == -1 or plus_idx + 1 >= len(data):
        return ""

    pos = plus_idx + 1
    first = data[pos]
    pos += 1

    if first < 0x80:
        length = first
    elif first == 0x81 and pos + 2 <= len(data):
        length = int.from_bytes(data[pos : pos + 2], "little")
        pos += 2
    elif first == 0x82 and pos + 4 <= len(data):
        length = int.from_bytes(data[pos : pos + 4], "little")
        pos += 4
    else:
        # Fallback: scan until NSDictionary / trailing control bytes
        end = data.find(b"NSDictionary", pos)
        raw = data[pos : end if end != -1 else pos + 2048]
        return raw.decode("utf-8", errors="ignore").strip("\x00\x01\x02\x03\x04\x05\x06\x07\x08\x0b\x0c\x0e\x0f")

    if length <= 0 or length > 100_000 or pos + length > len(data):
        return ""
    return data[pos : pos + length].decode("utf-8", errors="replace").strip()


def extract_message_text(text: str | None, attributed_body: bytes | memoryview | None) -> str:
    if text and text.strip():
        return text
    return decode_attributed_body(attributed_body)


class IMessageClient:
    """Read-only iMessage query engine + safeguarded `imsg send` wrapper."""

    transport_name: str = "imessage"
    supports_live_watch: bool = True

    def __init__(self, cfg: HubConfig, contacts: ContactsResolver) -> None:
        self.cfg = cfg
        self.contacts = contacts

    def is_ready(self) -> tuple[bool, str]:
        return self.can_read_chat_db()

    def fetch_contacts(self) -> list[tuple[str, str]]:
        # macOS Apple Contacts are read natively by ContactsResolver.
        return []

    @property
    def chat_db_path(self) -> Path:
        return self.cfg.paths.chat_db_path

    def can_read_chat_db(self) -> tuple[bool, str]:
        p = self.chat_db_path
        if not p.exists():
            return False, f"chat.db not found at {p}"
        try:
            conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=2.0)
            try:
                conn.execute("SELECT 1 FROM message LIMIT 1").fetchone()
            finally:
                conn.close()
            return True, "ok"
        except Exception as exc:
            return False, (
                f"Cannot read {p}: {exc}. Grant Full Disk Access in "
                "System Settings > Privacy & Security > Full Disk Access."
            )

    def _connect_ro(self) -> sqlite3.Connection:
        ok, err = self.can_read_chat_db()
        if not ok:
            raise PermissionError(err)
        conn = sqlite3.connect(f"file:{self.chat_db_path}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def check_permissions(self) -> dict[str, Any]:
        chat_ok, chat_msg = self.can_read_chat_db()
        imsg_path = shutil.which(self.cfg.paths.imsg_bin) or shutil.which("imsg")
        remindctl_path = shutil.which("remindctl")
        memo_path = shutil.which("memo")
        ollama_path = shutil.which("ollama")
        return {
            "transport": self.transport_name,
            "transport_ready": chat_ok,
            "transport_message": chat_msg,
            "chat_db_readable": chat_ok,
            "chat_db_message": chat_msg,
            "chat_db_path": str(self.chat_db_path),
            "resolved_python_bin": os.path.realpath(sys.executable),
            "contacts_readable": self.contacts.addressbook_accessible,
            "imsg_available": bool(imsg_path),
            "imsg_path": imsg_path or "",
            "remindctl_available": bool(remindctl_path),
            "memo_available": bool(memo_path),
            "ollama_available": bool(ollama_path),
            "gemini_api_key_set": bool(os.environ.get("GEMINI_API_KEY")),
            "anthropic_api_key_set": bool(os.environ.get("ANTHROPIC_API_KEY")),
        }

    def get_latest_rowid(self) -> int:
        conn = self._connect_ro()
        try:
            row = conn.execute("SELECT MAX(ROWID) AS max_id FROM message").fetchone()
            return int(row["max_id"] or 0) if row else 0
        finally:
            conn.close()

    def _chat_participants(self, conn: sqlite3.Connection, chat_id: int) -> list[dict[str, str]]:
        rows = conn.execute(
            """
            SELECT h.id AS handle, h.service AS service
            FROM chat_handle_join chj
            JOIN handle h ON h.ROWID = chj.handle_id
            WHERE chj.chat_id = ?
            """,
            (chat_id,),
        ).fetchall()
        out = []
        for r in rows:
            handle = str(r["handle"])
            out.append(
                {
                    "handle": handle,
                    "name": self.contacts.resolve(handle),
                    "service": str(r["service"] or ""),
                }
            )
        return out

    def _list_chats_via_applescript(self, limit: int = 25, query: str = "") -> list[dict[str, Any]]:
        """Fallback chat listing via Messages.app AppleScript when chat.db lacks Full Disk Access."""
        script = r"""
on run argv
    set maxCount to (item 1 of argv) as integer
    set filterText to item 2 of argv
    set outLines to {}
    tell application "Messages"
        repeat with c in every chat
            try
                set cid to id of c
                set cname to ""
                try
                    set cname to name of c
                    if cname is missing value then set cname to ""
                end try
                set pHandles to {}
                try
                    repeat with p in participants of c
                        set end of pHandles to handle of p
                    end repeat
                end try
                set AppleScript's text item delimiters to ","
                set pStr to pHandles as string
                set AppleScript's text item delimiters to ""
                set combined to cname & " " & cid & " " & pStr
                if filterText is "" or combined contains filterText then
                    set end of outLines to (cid & tab & cname & tab & pStr)
                    if (count of outLines) >= maxCount then exit repeat
                end if
            end try
        end repeat
    end tell
    set AppleScript's text item delimiters to linefeed
    return outLines as string
end run
"""
        proc = subprocess.run(
            ["osascript", "-", str(limit), query or ""],
            input=script,
            text=True,
            capture_output=True,
            timeout=25,
            check=False,
        )
        if proc.returncode != 0:
            return []
        results: list[dict[str, Any]] = []
        for idx, line in enumerate(proc.stdout.splitlines(), start=1):
            if not line.strip():
                continue
            parts = line.split("\t")
            guid = parts[0] if len(parts) > 0 else ""
            cname = parts[1] if len(parts) > 1 else ""
            pstr = parts[2] if len(parts) > 2 else ""
            handles = [p for p in pstr.split(",") if p]
            participants = [
                {"handle": h, "name": self.contacts.resolve(h), "service": ""}
                for h in handles
            ]
            ident = guid.split(";")[-1] if ";" in guid else guid
            display = cname or ", ".join(p["name"] for p in participants) or self.contacts.resolve(ident)
            results.append(
                {
                    "chat_id": idx,
                    "chat_identifier": ident,
                    "guid": guid,
                    "display_name": display,
                    "service": "iMessage" if "iMessage" in guid else "SMS",
                    "is_group": len(participants) > 1 or ";+;" in guid,
                    "participants": participants,
                    "last_message_at": "",
                    "last_message_rowid": 0,
                    "last_message_is_from_me": False,
                    "last_message_preview": "",
                    "message_count": 0,
                    "source": "messages_applescript_fallback",
                }
            )
        return results

    def list_chats(self, limit: int = 25, query: str = "") -> list[dict[str, Any]]:
        try:
            conn = self._connect_ro()
        except PermissionError:
            return self._list_chats_via_applescript(limit=limit, query=query)
        try:
            rows = conn.execute(
                """
                SELECT
                    c.ROWID AS chat_id,
                    c.chat_identifier,
                    c.guid,
                    c.display_name,
                    c.service_name,
                    MAX(m.date) AS last_date,
                    MAX(m.ROWID) AS last_rowid,
                    COUNT(m.ROWID) AS message_count
                FROM chat c
                LEFT JOIN chat_message_join cmj ON cmj.chat_id = c.ROWID
                LEFT JOIN message m ON m.ROWID = cmj.message_id
                GROUP BY c.ROWID
                ORDER BY last_date DESC
                LIMIT ?
                """,
                (max(limit * 4, 100) if query.strip() else limit,),
            ).fetchall()

            results: list[dict[str, Any]] = []
            q = query.strip().lower()
            for r in rows:
                chat_id = int(r["chat_id"])
                participants = self._chat_participants(conn, chat_id)
                display = (r["display_name"] or "").strip()
                if not display:
                    if participants:
                        display = ", ".join(p["name"] for p in participants)
                    else:
                        display = self.contacts.resolve(str(r["chat_identifier"] or ""))

                # Fetch last message preview
                last_msg_text = ""
                last_is_from_me = False
                if r["last_rowid"]:
                    m_row = conn.execute(
                        "SELECT text, attributedBody, is_from_me FROM message WHERE ROWID = ?",
                        (r["last_rowid"],),
                    ).fetchone()
                    if m_row:
                        last_msg_text = extract_message_text(m_row["text"], m_row["attributedBody"])
                        last_is_from_me = bool(m_row["is_from_me"])

                item = {
                    "chat_id": chat_id,
                    "chat_identifier": str(r["chat_identifier"] or ""),
                    "guid": str(r["guid"] or ""),
                    "display_name": display,
                    "service": str(r["service_name"] or ""),
                    "is_group": len(participants) > 1 or ";+;" in str(r["guid"] or ""),
                    "participants": participants,
                    "last_message_at": apple_timestamp_to_iso(r["last_date"]),
                    "last_message_rowid": int(r["last_rowid"] or 0),
                    "last_message_is_from_me": last_is_from_me,
                    "last_message_preview": last_msg_text[:160],
                    "message_count": int(r["message_count"] or 0),
                }

                if q:
                    haystack = " ".join(
                        [
                            display,
                            item["chat_identifier"],
                            " ".join(p["name"] + " " + p["handle"] for p in participants),
                        ]
                    ).lower()
                    if q not in haystack:
                        continue

                results.append(item)
                if len(results) >= limit:
                    break
            return results
        finally:
            conn.close()

    def _attachments_for_message(self, conn: sqlite3.Connection, message_rowid: int) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT a.ROWID, a.filename, a.mime_type, a.transfer_name, a.total_bytes
            FROM message_attachment_join maj
            JOIN attachment a ON a.ROWID = maj.attachment_id
            WHERE maj.message_id = ?
            """,
            (message_rowid,),
        ).fetchall()
        return [
            {
                "id": int(r["ROWID"]),
                "filename": str(r["transfer_name"] or r["filename"] or ""),
                "mime_type": str(r["mime_type"] or ""),
                "bytes": int(r["total_bytes"] or 0),
            }
            for r in rows
        ]

    def resolve_chat_id(self, chat_id: int | None = None, contact: str | None = None) -> int | None:
        if chat_id is not None:
            return chat_id
        if not contact:
            return None
        matches = self.list_chats(limit=10, query=contact)
        if matches:
            return int(matches[0]["chat_id"])
        # Try matching normalized phone/email directly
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
        resolved_id = self.resolve_chat_id(chat_id=chat_id, contact=contact)
        if resolved_id is None:
            return None, []

        conn = self._connect_ro()
        try:
            c_row = conn.execute(
                "SELECT ROWID, chat_identifier, guid, display_name, service_name FROM chat WHERE ROWID = ?",
                (resolved_id,),
            ).fetchone()
            if not c_row:
                return None, []

            participants = self._chat_participants(conn, resolved_id)
            display = (c_row["display_name"] or "").strip() or (
                ", ".join(p["name"] for p in participants)
                if participants
                else self.contacts.resolve(str(c_row["chat_identifier"] or ""))
            )
            chat_info = {
                "chat_id": resolved_id,
                "chat_identifier": str(c_row["chat_identifier"] or ""),
                "display_name": display,
                "service": str(c_row["service_name"] or ""),
                "participants": participants,
            }

            reaction_filter = "" if include_reactions else "AND COALESCE(m.associated_message_type, 0) = 0"
            rows = conn.execute(
                f"""
                SELECT
                    m.ROWID AS rowid,
                    m.text,
                    m.attributedBody,
                    m.date,
                    m.is_from_me,
                    m.is_read,
                    m.cache_has_attachments,
                    m.associated_message_type,
                    h.id AS sender_handle
                FROM chat_message_join cmj
                JOIN message m ON m.ROWID = cmj.message_id
                LEFT JOIN handle h ON h.ROWID = m.handle_id
                WHERE cmj.chat_id = ? {reaction_filter}
                ORDER BY m.date DESC, m.ROWID DESC
                LIMIT ?
                """,
                (resolved_id, limit),
            ).fetchall()

            messages: list[dict[str, Any]] = []
            for r in reversed(rows):
                is_from_me = bool(r["is_from_me"])
                handle = "me" if is_from_me else str(r["sender_handle"] or c_row["chat_identifier"] or "")
                sender_name = "Me" if is_from_me else self.contacts.resolve(handle)
                body = extract_message_text(r["text"], r["attributedBody"])
                attachments = (
                    self._attachments_for_message(conn, int(r["rowid"]))
                    if r["cache_has_attachments"]
                    else []
                )
                messages.append(
                    {
                        "rowid": int(r["rowid"]),
                        "chat_id": resolved_id,
                        "timestamp": apple_timestamp_to_iso(r["date"]),
                        "sender_handle": handle,
                        "sender_name": sender_name,
                        "is_from_me": is_from_me,
                        "is_read": bool(r["is_read"]),
                        "text": body,
                        "attachments": attachments,
                    }
                )
            return chat_info, messages
        finally:
            conn.close()

    def search_messages(
        self,
        *,
        query: str,
        contact: str | None = None,
        direction: str = "all",
        limit: int = 30,
        scan_window: int = 4000,
    ) -> list[dict[str, Any]]:
        """Search across recent messages (both `text` and decoded `attributedBody`)."""
        q = query.strip().lower()
        if not q:
            return []

        conn = self._connect_ro()
        try:
            clauses = ["COALESCE(m.associated_message_type, 0) = 0"]
            params: list[Any] = []

            if direction == "from_me":
                clauses.append("m.is_from_me = 1")
            elif direction == "from_others":
                clauses.append("m.is_from_me = 0")

            if contact:
                cid = self.resolve_chat_id(contact=contact)
                if cid is not None:
                    clauses.append("cmj.chat_id = ?")
                    params.append(cid)

            where = " AND ".join(clauses)
            rows = conn.execute(
                f"""
                SELECT
                    m.ROWID AS rowid,
                    cmj.chat_id AS chat_id,
                    c.chat_identifier AS chat_identifier,
                    m.text,
                    m.attributedBody,
                    m.date,
                    m.is_from_me,
                    h.id AS sender_handle
                FROM message m
                LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
                LEFT JOIN chat c ON c.ROWID = cmj.chat_id
                LEFT JOIN handle h ON h.ROWID = m.handle_id
                WHERE {where}
                ORDER BY m.ROWID DESC
                LIMIT ?
                """,
                [*params, scan_window],
            ).fetchall()

            hits: list[dict[str, Any]] = []
            for r in rows:
                body = extract_message_text(r["text"], r["attributedBody"])
                if not body or q not in body.lower():
                    continue
                is_from_me = bool(r["is_from_me"])
                handle = "me" if is_from_me else str(r["sender_handle"] or r["chat_identifier"] or "")
                hits.append(
                    {
                        "rowid": int(r["rowid"]),
                        "chat_id": int(r["chat_id"]) if r["chat_id"] is not None else None,
                        "timestamp": apple_timestamp_to_iso(r["date"]),
                        "sender_handle": handle,
                        "sender_name": "Me" if is_from_me else self.contacts.resolve(handle),
                        "is_from_me": is_from_me,
                        "text": body,
                        "attachments": [],
                    }
                )
                if len(hits) >= limit:
                    break
            return hits
        finally:
            conn.close()

    def get_messages_since_rowid(self, since_rowid: int, limit: int = 100) -> list[dict[str, Any]]:
        conn = self._connect_ro()
        try:
            rows = conn.execute(
                """
                SELECT
                    m.ROWID AS rowid,
                    cmj.chat_id AS chat_id,
                    c.chat_identifier AS chat_identifier,
                    c.display_name AS chat_display_name,
                    m.text,
                    m.attributedBody,
                    m.date,
                    m.is_from_me,
                    m.is_read,
                    m.cache_has_attachments,
                    h.id AS sender_handle
                FROM message m
                LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
                LEFT JOIN chat c ON c.ROWID = cmj.chat_id
                LEFT JOIN handle h ON h.ROWID = m.handle_id
                WHERE m.ROWID > ? AND COALESCE(m.associated_message_type, 0) = 0
                ORDER BY m.ROWID ASC
                LIMIT ?
                """,
                (since_rowid, limit),
            ).fetchall()

            out: list[dict[str, Any]] = []
            for r in rows:
                body = extract_message_text(r["text"], r["attributedBody"])
                is_from_me = bool(r["is_from_me"])
                counterpart = str(r["sender_handle"] or r["chat_identifier"] or "")
                handle = counterpart
                out.append(
                    {
                        "rowid": int(r["rowid"]),
                        "chat_id": int(r["chat_id"]) if r["chat_id"] is not None else None,
                        "chat_identifier": str(r["chat_identifier"] or ""),
                        "chat_display_name": str(r["chat_display_name"] or self.contacts.resolve(counterpart)),
                        "timestamp": apple_timestamp_to_iso(r["date"]),
                        "sender_handle": handle,
                        "sender_name": "Me" if is_from_me else self.contacts.resolve(handle),
                        "counterpart_name": self.contacts.resolve(counterpart),
                        "is_from_me": is_from_me,
                        "is_read": bool(r["is_read"]),
                        "text": body,
                        "attachments": (
                            self._attachments_for_message(conn, int(r["rowid"]))
                            if r["cache_has_attachments"]
                            else []
                        ),
                    }
                )
            return out
        finally:
            conn.close()

    def list_unread_messages(self, limit: int = 50) -> list[dict[str, Any]]:
        """Incoming messages Messages.app still marks unread."""
        conn = self._connect_ro()
        try:
            rows = conn.execute(
                """
                SELECT
                    m.ROWID AS rowid,
                    cmj.chat_id AS chat_id,
                    c.chat_identifier AS chat_identifier,
                    c.display_name AS chat_display_name,
                    m.text,
                    m.attributedBody,
                    m.date,
                    m.is_from_me,
                    m.is_read,
                    m.cache_has_attachments,
                    h.id AS sender_handle
                FROM message m
                LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
                LEFT JOIN chat c ON c.ROWID = cmj.chat_id
                LEFT JOIN handle h ON h.ROWID = m.handle_id
                WHERE m.is_from_me = 0
                  AND COALESCE(m.is_read, 0) = 0
                  AND COALESCE(m.associated_message_type, 0) = 0
                ORDER BY m.date DESC, m.ROWID DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                handle = str(r["sender_handle"] or r["chat_identifier"] or "")
                out.append(
                    {
                        "rowid": int(r["rowid"]),
                        "chat_id": int(r["chat_id"]) if r["chat_id"] is not None else None,
                        "chat_identifier": str(r["chat_identifier"] or ""),
                        "chat_display_name": str(
                            r["chat_display_name"] or self.contacts.resolve(handle)
                        ),
                        "timestamp": apple_timestamp_to_iso(r["date"]),
                        "sender_handle": handle,
                        "sender_name": self.contacts.resolve(handle),
                        "is_from_me": False,
                        "is_read": False,
                        "text": extract_message_text(r["text"], r["attributedBody"]),
                        "attachments": (
                            self._attachments_for_message(conn, int(r["rowid"]))
                            if r["cache_has_attachments"]
                            else []
                        ),
                    }
                )
            return out
        finally:
            conn.close()

    def get_sent_messages_for_voice(
        self,
        *,
        limit: int = 3000,
        contact: str | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch user-sent messages for Voice Twin profiling."""
        conn = self._connect_ro()
        try:
            clauses = ["m.is_from_me = 1", "COALESCE(m.associated_message_type, 0) = 0"]
            params: list[Any] = []
            if contact:
                like = f"%{contact.strip()}%"
                clauses.append("(h.id LIKE ? OR c.chat_identifier LIKE ? OR c.display_name LIKE ?)")
                params.extend([like, like, like])
            sql = f"""
            SELECT
                m.text,
                m.attributedBody,
                m.date,
                COALESCE(c.chat_identifier, h.id, '') AS recipient
            FROM message m
            LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
            LEFT JOIN chat c ON c.ROWID = cmj.chat_id
            LEFT JOIN handle h ON h.ROWID = m.handle_id
            WHERE {' AND '.join(clauses)}
            ORDER BY m.date DESC
            LIMIT ?
            """
            rows = conn.execute(sql, [*params, limit * 2]).fetchall()
        finally:
            conn.close()

        out: list[dict[str, Any]] = []
        for r in rows:
            raw_text = extract_message_text(r["text"], r["attributedBody"])
            if not raw_text:
                continue
            raw_ts = float(r["date"] or 0)
            sec = raw_ts / 1_000_000_000.0 if abs(raw_ts) > 1e12 else raw_ts
            unix_ts = sec + APPLE_EPOCH_OFFSET if raw_ts else 0.0
            out.append(
                {
                    "text": raw_text,
                    "source": "imessage",
                    "timestamp": unix_ts,
                    "recipient": str(r["recipient"] or ""),
                }
            )
            if len(out) >= limit:
                break
        out.reverse()
        return out

    def _send_via_applescript(
        self,
        *,
        recipient_handle: str,
        body: str,
        service: str = "auto",
    ) -> dict[str, Any]:
        """Zero-dependency macOS Messages.app fallback using safe `on run argv` passing."""
        script = r"""
on run argv
    set targetHandle to item 1 of argv
    set msgText to item 2 of argv
    set preferredService to item 3 of argv
    tell application "Messages"
        if preferredService is "sms" then
            set targetService to first account whose service type = SMS
            send msgText to participant targetHandle of targetService
            return "SMS"
        else if preferredService is "imessage" then
            set targetService to first account whose service type = iMessage
            send msgText to participant targetHandle of targetService
            return "iMessage"
        else
            try
                set targetService to first account whose service type = iMessage
                send msgText to participant targetHandle of targetService
                return "iMessage"
            on error
                set targetService to first account whose service type = SMS
                send msgText to participant targetHandle of targetService
                return "SMS"
            end try
        end if
    end tell
end run
"""
        proc = subprocess.run(
            ["osascript", "-", recipient_handle, body, service.lower()],
            input=script,
            text=True,
            capture_output=True,
            timeout=25,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"AppleScript Messages send failed (rc={proc.returncode}): {err}")
        return {
            "sent": True,
            "via": "applescript_fallback",
            "service": (proc.stdout or "iMessage").strip(),
            "recipient": recipient_handle,
        }

    def send_message_now(
        self,
        *,
        recipient_handle: str,
        body: str = "",
        attachment_path: str | None = None,
        chat_id: int | None = None,
        service: str = "auto",
    ) -> dict[str, Any]:
        """Execute outbound send via `imsg send --json` (or safe AppleScript fallback for text).

        IMPORTANT: Never call this directly from an MCP tool or watcher!
        Only the approval gateway in `services.py` may invoke this after human approval.
        """
        if not body and not attachment_path:
            raise ValueError("Cannot send an empty message without text or an attachment.")

        imsg_bin = shutil.which(self.cfg.paths.imsg_bin) or shutil.which("imsg")
        if not imsg_bin:
            if attachment_path:
                raise RuntimeError(
                    f"imsg CLI not found at {self.cfg.paths.imsg_bin}. Install via `brew install steipete/tap/imsg` to send attachments."
                )
            return self._send_via_applescript(
                recipient_handle=recipient_handle,
                body=body,
                service=service,
            )

        cmd = [imsg_bin, "send", "--json"]
        if body:
            cmd.extend(["--text", body])
        if attachment_path:
            cmd.extend(["--file", str(attachment_path)])
        if chat_id is not None:
            cmd.extend(["--chat-id", str(chat_id)])
        else:
            cmd.extend(["--to", recipient_handle])
        if service in {"imessage", "sms", "auto"}:
            cmd.extend(["--service", service])

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60 if attachment_path else 30,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"imsg send failed (rc={proc.returncode}): {err}")

        raw_out = (proc.stdout or "").strip()
        try:
            parsed = json.loads(raw_out) if raw_out else {"sent": True}
        except json.JSONDecodeError:
            parsed = {"sent": True, "raw": raw_out}
        return parsed
