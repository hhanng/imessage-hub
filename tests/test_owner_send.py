"""Owner-command auto-send: certainty checks, cancel window, denylist, GIF drafts, digest."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from imessage_hub.config import (
    ExtractorConfig,
    HubConfig,
    PathsConfig,
    SecurityConfig,
    WatcherConfig,
    read_owner_command_token,
)
from imessage_hub.gif_search import download_gif
from imessage_hub.recipient import resolve_certain_recipient
from imessage_hub.services import HubService

MINIMAL_GIF = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"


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
    conn.execute("INSERT INTO handle VALUES (1, '+15550101234', 'iMessage')")
    conn.execute("INSERT INTO handle VALUES (2, '+15550105678', 'iMessage')")
    conn.execute("INSERT INTO handle VALUES (3, '+15550109911', 'iMessage')")
    conn.execute("INSERT INTO chat VALUES (1, '+15550101234', 'iMessage;-;+15550101234', 'Thuy Nguyen', 'iMessage')")
    conn.execute("INSERT INTO chat VALUES (2, '+15550105678', 'iMessage;-;+15550105678', 'Thuy Tran', 'iMessage')")
    conn.execute("INSERT INTO chat VALUES (3, 'chat-family', 'iMessage;+;chat-family', 'Family Group', 'iMessage')")
    conn.execute("INSERT INTO chat_handle_join VALUES (1, 1)")
    conn.execute("INSERT INTO chat_handle_join VALUES (2, 2)")
    conn.execute("INSERT INTO chat_handle_join VALUES (3, 1)")
    conn.execute("INSERT INTO chat_handle_join VALUES (3, 3)")
    ts = 790_000_000 * 1_000_000_000
    conn.execute("INSERT INTO message VALUES (1, 'g1', 'toi toi nhe', NULL, 1, ?, 0, 1, 0, 0)", (ts,))
    conn.execute("INSERT INTO message VALUES (2, 'g2', 'ok', NULL, 2, ?, 0, 1, 0, 0)", (ts + 1,))
    conn.execute("INSERT INTO message VALUES (3, 'g3', 'hello group', NULL, 1, ?, 0, 1, 0, 0)", (ts + 2,))
    conn.execute("INSERT INTO chat_message_join VALUES (1, 1)")
    conn.execute("INSERT INTO chat_message_join VALUES (2, 2)")
    conn.execute("INSERT INTO chat_message_join VALUES (3, 3)")
    conn.commit()
    conn.close()


def _hub(tmp_path: Path, **sec) -> HubService:
    chat_db = tmp_path / "chat.db"
    _create_chat_db(chat_db)
    defaults = dict(
        owner_command_autosend=True,
        owner_command_cancel_window_seconds=0,
        owner_handles=["+15550109999"],
    )
    defaults.update(sec)
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            outbox_dir=tmp_path / "outbox",
            chat_db_path=chat_db,
        ),
        security=SecurityConfig(**defaults),
        watcher=WatcherConfig(desktop_notifications=False),
        extractor=ExtractorConfig(backend="heuristic"),
    )
    svc = HubService(cfg)
    svc.owner_token = read_owner_command_token(cfg)
    svc.contacts.list_saved_contacts = lambda: [  # type: ignore[method-assign]
        {"name": "Thuy Nguyen", "handles": ["+15550101234", "thuy.nguyen@example.com"]},
        {"name": "Thuy Tran", "handles": ["+15550105678"]},
        {"name": "Linh Pham", "handles": ["+15550107777"]},
    ]
    return svc


def test_partial_and_ambiguous_names_do_not_autosend(tmp_path: Path):
    svc = _hub(tmp_path)
    with patch.object(svc.imessage, "send_message_now") as mock_send:
        partial = svc.send_now(owner_token=svc.owner_token, recipient="Thuy", body="t toi tre 10 phut", cancel_window_seconds=0)
        assert partial["sent"] is False
        assert partial["needs_confirmation"] is True
        names = {c["name"] for c in partial["candidates"]}
        assert "Thuy Nguyen" in names and "Thuy Tran" in names
        mock_send.assert_not_called()

        nick = svc.send_now(owner_token=svc.owner_token, recipient="Nguyen", body="hello", cancel_window_seconds=0)
        assert nick["sent"] is False
        assert nick["needs_confirmation"] is True
        mock_send.assert_not_called()


def test_exact_name_with_one_recent_handle_sends_and_reads_back(tmp_path: Path):
    svc = _hub(tmp_path)
    with patch.object(svc.imessage, "send_message_now", return_value={"status": "sent"}) as mock_send:
        res = svc.send_now(owner_token=svc.owner_token, recipient="Thuy Tran", body="t toi tre 10 phut", cancel_window_seconds=0)
        assert res["sent"] is True
        assert res["recipient_handle"] == "+15550105678"
        assert "Thuy Tran" in res["read_back"]
        assert "+1 555-010-5678" in res["read_back"]
        mock_send.assert_called_once()
        logs = svc.db.list_audit_logs()
        assert any(l["event_type"] == "owner_command_autosent" for l in logs)
        assert svc.db.get_draft(res["draft_id"])["status"] == "approved_sent"


def test_multiple_handles_picks_only_the_recent_imessage_handle(tmp_path: Path):
    svc = _hub(tmp_path)
    certain = svc.resolve_owner_send_target("Thuy Nguyen")
    assert certain["certain"] is True
    assert certain["handle"] == "+15550101234"

    # If both handles had recent chats, refuse.
    chats = [
        {
            "chat_id": 1,
            "chat_identifier": "+15550101234",
            "display_name": "Thuy Nguyen",
            "is_group": False,
            "message_count": 3,
            "service": "iMessage",
            "participants": [{"handle": "+15550101234"}],
        },
        {
            "chat_id": 9,
            "chat_identifier": "thuy.nguyen@example.com",
            "display_name": "Thuy Nguyen",
            "is_group": False,
            "message_count": 2,
            "service": "iMessage",
            "participants": [{"handle": "thuy.nguyen@example.com"}],
        },
    ]
    resolved = resolve_certain_recipient(
        "Thuy Nguyen",
        chats=chats,
        saved_contacts=[{"name": "Thuy Nguyen", "handles": ["+15550101234", "thuy.nguyen@example.com"]}],
    )
    assert resolved["certain"] is False
    assert resolved["reason"] == "multiple_handles"
    assert len(resolved["candidates"]) == 2


def test_never_messaged_unknown_handle_does_not_send(tmp_path: Path):
    svc = _hub(tmp_path)
    with patch.object(svc.imessage, "send_message_now") as mock_send:
        res = svc.send_now(owner_token=svc.owner_token, recipient="+15550100000", body="hi", cancel_window_seconds=0)
        assert res["sent"] is False
        assert res["needs_confirmation"] is True
        mock_send.assert_not_called()

    # Saved handle with no chat history is allowed.
    with patch.object(svc.imessage, "send_message_now", return_value={"status": "sent"}):
        saved_unmessaged = svc.send_now(owner_token=svc.owner_token, recipient="+15550107777", body="hi", cancel_window_seconds=0)
    assert saved_unmessaged["sent"] is True
    assert saved_unmessaged["recipient_name"] == "Linh Pham"


def test_group_requires_exact_name(tmp_path: Path):
    svc = _hub(tmp_path)
    with patch.object(svc.imessage, "send_message_now") as mock_send:
        partial = svc.send_now(owner_token=svc.owner_token, recipient="Family", body="hi", cancel_window_seconds=0)
        assert partial["sent"] is False
        assert partial["needs_confirmation"] is True
        mock_send.assert_not_called()
    with patch.object(svc.imessage, "send_message_now", return_value={"status": "sent"}) as mock_send:
        exact = svc.send_now(owner_token=svc.owner_token, recipient="Family Group", body="hi", cancel_window_seconds=0)
        assert exact["sent"] is True
        mock_send.assert_called_once()


def test_denylist_and_disabled_flag_block_autosend(tmp_path: Path):
    svc = _hub(tmp_path, owner_command_denylist=["Thuy Tran"])
    with patch.object(svc.imessage, "send_message_now") as mock_send:
        denied = svc.send_now(owner_token=svc.owner_token, recipient="Thuy Tran", body="hi", cancel_window_seconds=0)
        assert denied["sent"] is False
        assert denied["denied"] is True
        mock_send.assert_not_called()

    off_dir = tmp_path / "off"
    off_dir.mkdir()
    svc2 = _hub(off_dir, owner_command_autosend=False)
    blocked = svc2.send_now(owner_token=svc2.owner_token, recipient="Thuy Tran", body="hi", cancel_window_seconds=0)
    assert blocked["sent"] is False
    assert blocked["autosend_disabled"] is True


def test_cancel_window_stops_send(tmp_path: Path):
    svc = _hub(tmp_path)
    started = threading.Event()

    def slow_send(**kwargs):
        started.set()
        return {"status": "sent"}

    result: dict = {}

    def run():
        with patch.object(svc.imessage, "send_message_now", side_effect=slow_send) as mock_send:
            result["res"] = svc.send_now(owner_token=svc.owner_token, 
                recipient="Thuy Tran",
                body="wait",
                cancel_window_seconds=2,
            )
            result["calls"] = mock_send.call_count

    t = threading.Thread(target=run)
    t.start()
    time.sleep(0.3)
    pending = svc.db.list_drafts(status="pending")
    assert pending
    cancel = svc.cancel_owner_send(int(pending[0]["id"]))
    assert cancel["cancelled"] is True
    t.join(timeout=5)
    assert result["res"]["sent"] is False
    assert result["res"]["cancelled"] is True
    assert result["calls"] == 0


def test_send_now_requires_owner_token(tmp_path: Path):
    svc = _hub(tmp_path)
    with patch.object(svc.imessage, "send_message_now") as mock_send:
        missing = svc.send_now(recipient="Thuy Tran", body="hi", cancel_window_seconds=0)
        assert missing["sent"] is False
        assert "owner command token" in missing["error"]
        forged = svc.send_now(
            recipient="Thuy Tran",
            body="hi",
            owner_token="not-the-token",
            cancel_window_seconds=0,
        )
        assert forged["sent"] is False
        mock_send.assert_not_called()


def test_agent_initiated_send_now_refused(tmp_path: Path):
    svc = _hub(tmp_path)
    res = svc.send_now(owner_token=svc.owner_token, recipient="Thuy Tran", body="auto reply", owner_commanded=False, cancel_window_seconds=0)
    assert res["sent"] is False
    assert "direct owner command" in res["error"]


def test_download_gif_rejects_bad_hosts_and_gif_send_queues_draft(tmp_path: Path):
    with pytest.raises(ValueError, match="Failed to download valid GIF"):
        download_gif("https://evil.example.com/payload.gif", tmp_path)

    svc = _hub(tmp_path)
    fake_search = {
        "ok": True,
        "query": "homer bush",
        "provider": "tenor_public",
        "count": 1,
        "results": [
            {
                "title": "the simpsons bush",
                "url": "https://media.tenor.com/abcAAAAC/the-simpsons-bush.gif",
                "preview_url": "https://media.tenor.com/abcAAAAM/the-simpsons-bush.gif",
                "provider": "tenor_public",
            }
        ],
    }
    fake_resp = MagicMock()
    fake_resp.content = MINIMAL_GIF
    fake_resp.is_redirect = False
    fake_resp.url = "https://media.tenor.com/abcAAAAC/the-simpsons-bush.gif"
    fake_resp.raise_for_status = MagicMock()
    fake_client = MagicMock()
    fake_client.__enter__.return_value.get.return_value = fake_resp
    with (
        patch("imessage_hub.services._search_gifs", return_value=fake_search),
        patch("imessage_hub.gif_search.httpx.Client", return_value=fake_client),
        patch.object(svc.imessage, "send_message_now") as mock_send,
    ):
        res = svc.send_gif(contact="Thuy Tran", query="homer bush", caption="Me right now")
        assert res["sent"] is False
        assert res["approval_required"] is True
        mock_send.assert_not_called()


def test_action_summary_and_digest_quiet_when_empty(tmp_path: Path):
    svc = _hub(tmp_path)
    svc.db.record_triage_event(
        message_rowid=10,
        chat_id=1,
        sender_handle="+15550101234",
        sender_name="Thuy Nguyen",
        is_from_me=False,
        received_at="2026-12-29T15:00:00+00:00",
        sanitized_preview="Sounds good thanks!",
        redacted_otp=False,
        injection_score=0,
        injection_flags=[],
        urgency="low",
        needs_reply=False,
        summary="Simple acknowledgement.",
        llm_backend="gemini",
    )
    empty = svc.get_action_summary(hours=24)
    assert empty["action_needed_count"] == 0
    with patch.object(svc, "send_owner_receipt") as mock_receipt:
        d0 = svc.run_action_digest(force=True)
        assert d0["notified"] is False
        mock_receipt.assert_not_called()

    svc.db.record_triage_event(
        message_rowid=12,
        chat_id=1,
        sender_handle="+15550101234",
        sender_name="Thuy Nguyen",
        is_from_me=False,
        received_at="2026-12-29T15:05:00+00:00",
        sanitized_preview="Can you pick up snacks before 5pm?",
        redacted_otp=False,
        injection_score=0,
        injection_flags=[],
        urgency="high",
        needs_reply=True,
        summary="Asked if you can pick up snacks before 5pm.",
        llm_backend="gemini",
    )
    summary = svc.get_action_summary(hours=24)
    assert summary["action_needed_count"] == 1
    with patch.object(svc, "send_owner_receipt") as mock_receipt:
        d1 = svc.run_action_digest(force=True)
        assert d1["notified"] is True
        mock_receipt.assert_called_once()
        d2 = svc.run_action_digest(force=True)
        assert d2["notified"] is False
        assert mock_receipt.call_count == 1
