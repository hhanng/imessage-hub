"""Tests for Voice Twin profiler, MCP actions, and Web UI endpoints."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from imessage_hub.config import HubConfig, PathsConfig
from imessage_hub.mcp_server import execute_rpc_action
from imessage_hub.server import create_app
from imessage_hub.services import HubService


def _make_synthetic_chat_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT, service TEXT);
        CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, chat_identifier TEXT, display_name TEXT, service_name TEXT);
        CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
        CREATE TABLE message (
            ROWID INTEGER PRIMARY KEY,
            guid TEXT,
            text TEXT,
            attributedBody BLOB,
            handle_id INTEGER,
            service TEXT,
            date INTEGER,
            is_from_me INTEGER,
            associated_message_type INTEGER,
            cache_has_attachments INTEGER DEFAULT 0
        );
        CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
        """
    )
    conn.execute("INSERT INTO handle VALUES (1, '+15551234567', 'iMessage')")
    conn.execute("INSERT INTO chat VALUES (1, 'iMessage;-;+15551234567', '+15551234567', 'Minh', 'iMessage')")
    conn.execute("INSERT INTO chat_handle_join VALUES (1, 1)")
    base_ns = 780_000_000 * 1_000_000_000
    rows = [
        (1, "g1", "ê bro tối nay đi ăn phở ko", None, 1, "iMessage", base_ns, 1, 0, 0),
        (2, "g2", "tầm 7pm nha lol 🔥", None, 1, "iMessage", base_ns + 6_000_000_000, 1, 0, 0),
        (3, "g3", "ok bro", None, 1, "iMessage", base_ns + 60_000_000_000, 0, 0, 0),
        (4, "g4", "my otp code is 998877", None, 1, "iMessage", base_ns + 90_000_000_000, 1, 0, 0),
    ]
    conn.executemany("INSERT INTO message VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    for r in rows:
        conn.execute("INSERT INTO chat_message_join VALUES (1, ?)", (r[0],))
    conn.commit()
    conn.close()


def test_voice_twin_rpc_and_social_ingest(tmp_path: Path):
    chat_db = tmp_path / "chat.db"
    _make_synthetic_chat_db(chat_db)
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            outbox_dir=tmp_path / "outbox",
            chat_db_path=chat_db,
        )
    )
    svc = HubService(cfg)

    built = execute_rpc_action(svc, "voice_build_profile", {"max_imessages": 100})
    assert built["ok"] is True
    assert built["total_samples"] == 2  # OTP message redacted
    assert (tmp_path / "vault" / "voice_profile.md").exists()

    # Ingest Meta-mojibake Instagram JSON + manual social text
    mojibake = "đi cà phê thôi bro".encode("utf-8").decode("latin-1")
    ig = tmp_path / "ig.json"
    ig.write_text(json.dumps({"messages": [{"content": mojibake}]}), encoding="utf-8")

    ing = execute_rpc_action(
        svc,
        "voice_ingest_social",
        {"text": "shipping tonight fr\nno cap", "file_path": str(ig), "source_name": "threads"},
    )
    assert ing["ok"] is True
    assert ing["total_samples"] == 5

    got = execute_rpc_action(svc, "voice_get_profile", {"contact": "+15551234567"})
    assert got["ok"] is True
    assert len(got["contact_specific_sent_examples"]) == 2
    assert "🔥" in got["voice_guide"]


def test_voice_twin_web_ui_endpoints(tmp_path: Path):
    chat_db = tmp_path / "chat.db"
    _make_synthetic_chat_db(chat_db)
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            outbox_dir=tmp_path / "outbox",
            chat_db_path=chat_db,
        )
    )
    app = create_app(cfg, enable_watcher=False)
    csrf = app.state.csrf_token
    headers = {"X-CSRF-Token": csrf}

    with TestClient(app) as client:
        r0 = client.get("/ui/api/voice", headers=headers)
        assert r0.status_code == 200
        assert r0.json()["status"] == "not_built"

        r1 = client.post("/ui/api/voice/rebuild", headers=headers)
        assert r1.status_code == 200
        assert r1.json()["ok"] is True

        r2 = client.post(
            "/ui/api/voice/ingest",
            headers=headers,
            json={"text": "vừa build xong cái hub ngon vãi", "source_name": "x"},
        )
        assert r2.status_code == 200
        assert r2.json()["ok"] is True
        assert r2.json()["total_samples"] == 3
