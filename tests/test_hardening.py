"""Parser fuzz, timezone, bind/auth, and self-chat spoofing checks."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from imessage_hub.config import HubConfig, PathsConfig, SecurityConfig, WatcherConfig
from imessage_hub.contacts import normalize_handle
from imessage_hub.imessage_client import decode_attributed_body
from imessage_hub.recipient import resolve_certain_recipient
from imessage_hub.server import create_app
from imessage_hub.services import HubService
from imessage_hub.watcher import IMessageWatcher


def test_normalize_handle_unicode_and_email():
    assert normalize_handle("  +1 (555) 010-1234 ") == "5550101234"
    assert normalize_handle("Thuy@example.com") == "thuy@example.com"
    assert normalize_handle("+84 912 345 678") == "4912345678"
    assert normalize_handle("") == ""


def test_attributed_body_rejects_truncated_and_huge_lengths():
    assert decode_attributed_body(b"") == ""
    assert decode_attributed_body(b"NSString") == ""
    blob = b"NSString\x01\x94\x84\x01+\x82" + (200_000).to_bytes(4, "little") + b"hi"
    assert decode_attributed_body(blob) == ""
    emoji = "ok 👍 chú"
    encoded = emoji.encode("utf-8")
    good = b"NSString\x01\x94\x84\x01+" + bytes([len(encoded)]) + encoded
    assert decode_attributed_body(good) == emoji


def test_group_and_partial_recipient_fuzz():
    chats = [
        {
            "chat_id": 3,
            "chat_identifier": "chat-family",
            "display_name": "Gia đình",
            "is_group": True,
            "message_count": 4,
            "service": "iMessage",
            "participants": [],
        }
    ]
    partial = resolve_certain_recipient("gia", chats=chats, saved_contacts=[])
    assert partial["certain"] is False
    exact = resolve_certain_recipient("Gia đình", chats=chats, saved_contacts=[])
    assert exact["certain"] is True
    assert exact["is_group"] is True


def test_naive_schedule_time_uses_local_zone_not_utc(tmp_path: Path):
    cfg = HubConfig(
        paths=PathsConfig(data_dir=tmp_path / "data", vault_dir=tmp_path / "vault", chat_db_path=tmp_path / "missing.db"),
        security=SecurityConfig(send_approval_mode="web_only"),
    )
    svc = HubService(cfg)
    naive = "2026-12-30T18:00:00"
    parsed = svc._parse_when(naive)
    local = datetime.fromisoformat(naive).replace(tzinfo=datetime.now().astimezone().tzinfo)
    assert parsed == local.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    assert parsed != datetime.fromisoformat(naive).replace(tzinfo=timezone.utc).isoformat() or local.utcoffset() == timedelta(0)


def test_empty_host_and_lan_client_are_rejected(tmp_path: Path):
    cfg = HubConfig(
        paths=PathsConfig(data_dir=tmp_path / "data", vault_dir=tmp_path / "vault", chat_db_path=tmp_path / "missing.db"),
        watcher=WatcherConfig(enabled=False),
    )
    app = create_app(cfg, enable_watcher=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        assert client.get("/api/health", headers={"Host": ""}).status_code == 403
        assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 403
        assert client.get("/api/health").status_code == 200
        assert "counts" not in client.get("/api/health").json()


def test_self_chat_yes_ignores_other_people_and_bare_ok(tmp_path: Path):
    chat_db = tmp_path / "chat.db"
    conn = sqlite3.connect(str(chat_db))
    conn.executescript(
        """
        CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT, service TEXT);
        CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, chat_identifier TEXT, guid TEXT, display_name TEXT, service_name TEXT);
        CREATE TABLE message (
            ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB,
            handle_id INTEGER, date INTEGER, is_from_me INTEGER, is_read INTEGER,
            cache_has_attachments INTEGER DEFAULT 0, associated_message_type INTEGER DEFAULT 0
        );
        CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
        CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
        CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, filename TEXT, mime_type TEXT, transfer_name TEXT, total_bytes INTEGER);
        CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
        """
    )
    conn.commit()
    conn.close()
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            outbox_dir=tmp_path / "outbox",
            chat_db_path=chat_db,
        ),
        security=SecurityConfig(owner_handles=["+15550109999"], send_approval_mode="web_only"),
        watcher=WatcherConfig(desktop_notifications=False),
    )
    svc = HubService(cfg)
    draft = svc.create_draft(recipient_handle="+15550101234", body="secret")
    watcher = IMessageWatcher(svc)

    spoof = watcher.process_single_message(
        {
            "rowid": 1,
            "chat_id": 9,
            "chat_identifier": "+15550101234",
            "sender_handle": "+15550101234",
            "is_from_me": False,
            "text": f"YES {draft['id']}",
        }
    )
    assert spoof.get("self_command") is None
    assert svc.db.get_draft(draft["id"])["status"] == "pending"

    bare_ok = watcher._maybe_handle_self_chat_command(
        {
            "rowid": 2,
            "chat_identifier": "+15550109999",
            "is_from_me": True,
            "text": f"ok {draft['id']}",
        }
    )
    assert bare_ok is None
    assert svc.db.get_draft(draft["id"])["status"] == "pending"
