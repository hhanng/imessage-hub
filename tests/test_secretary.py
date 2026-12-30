"""Secretary MCP tools: unread/new mail, triage, drafts, schedules, follow-ups, approval lock."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from imessage_hub.config import ExtractorConfig, HubConfig, PathsConfig, SecurityConfig, WatcherConfig
from imessage_hub.mcp_server import execute_rpc_action
from imessage_hub.secretary import looks_like_needs_reply, summarize_messages
from imessage_hub.services import HubService
from imessage_hub.watcher import IMessageWatcher


def _create_chat_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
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
    conn.execute("INSERT INTO handle VALUES (1, '+15550100101', 'iMessage')")
    conn.execute("INSERT INTO handle VALUES (2, '+15550100202', 'iMessage')")
    conn.execute(
        "INSERT INTO chat VALUES (1, '+15550100101', 'iMessage;-;+15550100101', 'Linh Nguyen', 'iMessage')"
    )
    conn.execute(
        "INSERT INTO chat VALUES (2, '+15550100202', 'iMessage;-;+15550100202', 'Minh Tran', 'iMessage')"
    )
    conn.execute("INSERT INTO chat_handle_join VALUES (1, 1)")
    conn.execute("INSERT INTO chat_handle_join VALUES (2, 2)")
    ts = 790_000_000 * 1_000_000_000
    conn.execute(
        "INSERT INTO message VALUES (1, 'g1', 'toi nay di an khong?', NULL, 1, ?, 0, 0, 0, 0)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO message VALUES (2, 'g2', 'ok', NULL, 1, ?, 1, 1, 0, 0)",
        (ts + 10_000_000_000,),
    )
    conn.execute(
        "INSERT INTO message VALUES (3, 'g3', 'gap qua, goi minh nhe', NULL, 2, ?, 0, 0, 0, 0)",
        (ts + 20_000_000_000,),
    )
    conn.execute("INSERT INTO chat_message_join VALUES (1, 1)")
    conn.execute("INSERT INTO chat_message_join VALUES (1, 2)")
    conn.execute("INSERT INTO chat_message_join VALUES (2, 3)")
    conn.commit()
    conn.close()


def _hub(tmp_path: Path) -> HubService:
    chat_db = tmp_path / "chat.db"
    _create_chat_db(chat_db)
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            outbox_dir=tmp_path / "outbox",
            chat_db_path=chat_db,
        ),
        security=SecurityConfig(send_approval_mode="web_only", owner_handles=["+15550109999"]),
        watcher=WatcherConfig(desktop_notifications=False),
        extractor=ExtractorConfig(backend="heuristic"),
    )
    return HubService(cfg)


def test_vietnamese_needs_reply_and_summary():
    assert looks_like_needs_reply("toi nay di an khong?")
    assert looks_like_needs_reply("gap qua, goi minh nhe")
    summary = summarize_messages(
        [
            {"is_from_me": False, "sender_name": "Linh", "text": "toi nay di an khong?"},
            {"is_from_me": True, "sender_name": "Me", "text": "de tui coi"},
            {"is_from_me": False, "sender_name": "Linh", "text": "ok nha, 7pm nhe"},
        ],
        display_name="Linh Nguyen",
    )
    assert summary["needs_reply"] is True
    assert summary["message_count"] == 3
    assert "casual Vietnamese" in summary["style_hint"]


def test_unread_new_needs_reply_and_briefing(tmp_path: Path):
    svc = _hub(tmp_path)
    unread = svc.list_unread()
    assert unread["ok"] is True
    assert unread["count"] == 2
    texts = [m["text"] for m in unread["messages"]]
    assert any("di an khong" in t for t in texts)

    new = svc.list_new_messages(since_rowid=0, incoming_only=True, mark_seen=True)
    assert new["count"] == 2
    assert svc.db.get_state("secretary_last_rowid") == "3"

    needs = svc.list_needs_reply()
    names = {item["display_name"] for item in needs["needs_reply"]}
    assert "Minh Tran" in names

    summary = svc.summarize_thread(contact="Minh")
    assert summary["found"] is True
    assert summary["summary"]["needs_reply"] is True

    briefing = svc.secretary_briefing()
    assert briefing["ok"] is True
    assert briefing["unread_count"] == 2
    assert "never" in briefing["send_policy"].lower() or "approve" in briefing["send_policy"].lower()


def test_draft_reply_queues_and_mcp_cannot_send(tmp_path: Path):
    svc = _hub(tmp_path)
    preview = svc.draft_reply(contact="+15550100101")
    assert preview["needs_body"] is True
    assert preview["recipient"]["handle"] == "+15550100101"

    queued = svc.draft_reply(contact="+15550100101", body="dc nha, 7pm")
    assert queued["ok"] is True
    draft_id = queued["draft"]["id"]
    assert queued["approval_required"] is True

    with patch.object(svc.imessage, "send_message_now", return_value={"status": "sent"}) as mock_send:
        res = execute_rpc_action(svc, "draft_request_send", {"draft_id": draft_id})
        assert res["sent"] is False
        assert res["awaiting_human_approval"] is True
        assert not any(
            call.kwargs.get("recipient_handle") == "+15550100101" for call in mock_send.call_args_list
        )
        assert svc.db.get_draft(draft_id)["status"] == "pending"

        sent = svc.approve_and_send_trusted(draft_id, method="web_inbox_click", actor="user_web_ui")
        assert sent["sent"] is True


def test_schedule_releases_to_pending_draft_never_sends(tmp_path: Path):
    svc = _hub(tmp_path)
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).replace(microsecond=0).isoformat()
    scheduled = svc.schedule_message(
        recipient="+15550100202",
        send_at=past,
        body="toi toi nhe",
    )
    assert scheduled["ok"] is True
    schedule_id = scheduled["scheduled"]["id"]

    with patch.object(svc.imessage, "send_message_now", return_value={"status": "sent"}) as mock_send:
        released = svc.release_due_schedules()
        assert released["released"] == 1
        draft_id = released["items"][0]["draft"]["id"]
        assert svc.db.get_draft(draft_id)["status"] == "pending"
        assert svc.db.get_scheduled_message(schedule_id)["status"] == "ready_for_approval"
        assert not any(
            call.kwargs.get("recipient_handle") == "+15550100202" for call in mock_send.call_args_list
        )

    cancelled = svc.cancel_scheduled_message(schedule_id)
    assert cancelled["ok"] is True
    assert svc.db.get_draft(draft_id)["status"] == "rejected"


def test_followups_and_rpc_tools(tmp_path: Path):
    svc = _hub(tmp_path)
    due = (datetime.now(timezone.utc) - timedelta(minutes=5)).replace(microsecond=0).isoformat()
    created = execute_rpc_action(
        svc,
        "followup_create",
        {"note": "Hoi lai Linh ve dinner", "due_at": due, "contact": "+15550100101"},
    )
    assert created["ok"] is True
    followup_id = created["followup"]["id"]

    listed = execute_rpc_action(svc, "followup_list", {"due_only": True})
    assert listed["count"] == 1

    watcher = IMessageWatcher(svc)
    with patch.object(svc.imessage, "send_message_now", return_value={"status": "sent"}):
        catchup = watcher.run_catchup_sync()
    assert catchup["ok"] is True
    assert catchup["followups_notified"] == 1

    done = execute_rpc_action(svc, "followup_update", {"followup_id": followup_id, "action": "done"})
    assert done["followup"]["status"] == "done"

    unread = execute_rpc_action(svc, "imsg_unread", {"limit": 10})
    assert unread["count"] == 2
    briefing = execute_rpc_action(svc, "imsg_secretary_briefing", {})
    assert briefing["ok"] is True


def test_permission_error_is_actionable(tmp_path: Path):
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            chat_db_path=tmp_path / "missing.db",
        ),
        security=SecurityConfig(send_approval_mode="web_only"),
    )
    svc = HubService(cfg)
    unread = svc.list_unread()
    assert unread["ok"] is False
    assert "Full Disk Access" in unread["fix"]
    status = svc.get_status()
    assert status["issues"]
    assert status["permissions"]["chat_db_readable"] is False
