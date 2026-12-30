"""Tests for photo/video/file attachment drafting, security validation, integrity checks, and sending."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from imessage_hub.config import HubConfig, PathsConfig, SecurityConfig, WatcherConfig
from imessage_hub.db import HubDB
from imessage_hub.security import ApprovalDecision, validate_attachment_path
from imessage_hub.server import create_app
from imessage_hub.services import HubService


def _make_service(tmp_path: Path, **sec_kwargs) -> HubService:
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            outbox_dir=tmp_path / "outbox",
            chat_db_path=tmp_path / "missing_chat.db",
        ),
        security=SecurityConfig(**sec_kwargs),
        watcher=WatcherConfig(enabled=False, desktop_notifications=False),
    )
    return HubService(cfg)


def test_validate_attachment_photo_video_and_security_blocks(tmp_path: Path):
    photo = tmp_path / "vacation.heic"
    photo.write_bytes(b"\x00\x00\x00\x18ftypheic" + b"x" * 64)
    v_photo = validate_attachment_path(str(photo))
    assert v_photo.path == photo.resolve()
    assert v_photo.mime_type == "image/heic"
    assert v_photo.size_bytes == photo.stat().st_size
    assert len(v_photo.sha256) == 64

    video = tmp_path / "clip.mov"
    video.write_bytes(b"\x00\x00\x00\x14ftypqt  " + b"y" * 128)
    v_video = validate_attachment_path(str(video))
    assert v_video.mime_type == "video/quicktime"

    # Missing, directory, empty, oversized
    with pytest.raises(ValueError, match="not found"):
        validate_attachment_path(str(tmp_path / "nope.jpg"))
    with pytest.raises(ValueError, match="regular file"):
        validate_attachment_path(str(tmp_path))

    empty_file = tmp_path / "empty.jpg"
    empty_file.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        validate_attachment_path(str(empty_file))

    with pytest.raises(ValueError, match="exceeds max size"):
        validate_attachment_path(str(video), max_bytes=16)

    # Sensitive filenames & extensions blocked
    for bad_name in (".env", ".env.production", "id_rsa", "private.pem", "tls.key", "vault.kdbx"):
        p = tmp_path / bad_name
        p.write_text("SECRET=123", encoding="utf-8")
        with pytest.raises(ValueError, match="Refusing to attach sensitive file"):
            validate_attachment_path(str(p))

    # Restricted directory blocked (e.g. ~/.imessage-hub/token or similar)
    restricted_dir = Path.home() / ".imessage-hub"
    if restricted_dir.exists():
        for candidate in restricted_dir.iterdir():
            if candidate.is_file():
                with pytest.raises(ValueError, match="Refusing to attach"):
                    validate_attachment_path(str(candidate))
                break


def test_attachment_only_and_caption_drafts_build_imsg_send_command(tmp_path: Path):
    svc = _make_service(tmp_path, send_approval_mode="session_aware")
    photo = tmp_path / "dog.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0" + b"imgdata" * 10)

    # Empty body + no attachment still rejected
    with pytest.raises(ValueError, match="non-empty body or an attachment_path"):
        svc.create_draft(recipient_handle="+15550000199", body="   ")

    # Attachment-only draft works and omits --text when calling imsg send
    draft_only = svc.create_draft(recipient_handle="+15550000199", attachment_path=str(photo))
    assert draft_only["body"] == ""
    assert draft_only["attachment_path"] == str(photo.resolve())
    assert draft_only["attachment_mime"] == "image/jpeg"

    fake_proc = MagicMock(returncode=0, stdout='{"sent": true}', stderr="")
    with (
        patch("imessage_hub.imessage_client.shutil.which", return_value="/opt/homebrew/bin/imsg"),
        patch("imessage_hub.imessage_client.subprocess.run", return_value=fake_proc) as mock_run,
    ):
        res = svc.approve_and_send_trusted(draft_only["id"], method="cli_approval", actor="user_cli")
        assert res["sent"] is True
        cmd = mock_run.call_args.args[0]
        assert "--file" in cmd
        assert str(photo.resolve()) in cmd
        assert "--text" not in cmd

    # Text + video draft passes both --text and --file
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"v" * 40)
    draft_both = svc.create_draft(
        recipient_handle="+15550000199",
        body="Check out this clip!",
        attachment_path=str(video),
    )
    with (
        patch("imessage_hub.imessage_client.shutil.which", return_value="/opt/homebrew/bin/imsg"),
        patch("imessage_hub.imessage_client.subprocess.run", return_value=fake_proc) as mock_run2,
    ):
        res2 = svc.approve_and_send_trusted(draft_both["id"], method="cli_approval", actor="user_cli")
        assert res2["sent"] is True
        cmd2 = mock_run2.call_args.args[0]
        assert "--text" in cmd2
        assert "Check out this clip!" in cmd2
        assert "--file" in cmd2
        assert str(video.resolve()) in cmd2


def test_attachment_tamper_or_deletion_aborts_send_and_dialog_shows_attachment(tmp_path: Path):
    svc = _make_service(tmp_path, send_approval_mode="mac_dialog")
    pic = tmp_path / "cat.png"
    pic.write_bytes(b"\x89PNG\r\n\x1a\n" + b"original")

    draft = svc.create_draft(recipient_handle="+15550000199", body="Cute cat", attachment_path=str(pic))

    # Dialog receives attachment details
    with (
        patch(
            "imessage_hub.services.confirm_send_via_mac_dialog",
            return_value=ApprovalDecision(False, "mac_dialog", "Cancelled"),
        ) as mock_dialog,
        patch.object(svc.imessage, "send_message_now") as mock_send,
    ):
        res = svc.request_send_via_mcp(draft["id"])
        assert res["sent"] is False
        mock_send.assert_not_called()
        kwargs = mock_dialog.call_args.kwargs
        assert kwargs["attachment_path"] == str(pic.resolve())
        assert kwargs["attachment_mime"] == "image/png"
        assert kwargs["attachment_bytes"] == pic.stat().st_size

    # Swap file contents on disk -> integrity check MUST abort!
    pic.write_bytes(b"\x89PNG\r\n\x1a\n" + b"TAMPERED_PAYLOAD")
    with patch.object(svc.imessage, "send_message_now") as mock_send2:
        with pytest.raises(RuntimeError, match="attachment integrity check failed"):
            svc.approve_and_send_trusted(draft["id"], method="cli_approval", actor="user_cli")
        mock_send2.assert_not_called()

    # Delete file -> integrity check MUST abort!
    pic2 = tmp_path / "temp.jpg"
    pic2.write_bytes(b"\xff\xd8\xff\xe0abc")
    draft2 = svc.create_draft(recipient_handle="+15550000199", attachment_path=str(pic2))
    pic2.unlink()
    with patch.object(svc.imessage, "send_message_now") as mock_send3:
        with pytest.raises(RuntimeError, match="attachment integrity check failed"):
            svc.approve_and_send_trusted(draft2["id"], method="cli_approval", actor="user_cli")
        mock_send3.assert_not_called()


def test_live_schema_migration_adds_attachment_columns(tmp_path: Path):
    db_path = tmp_path / "legacy_hub.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE drafts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER,
            recipient_handle TEXT NOT NULL,
            recipient_name TEXT NOT NULL DEFAULT '',
            service TEXT NOT NULL DEFAULT 'auto',
            body TEXT NOT NULL,
            body_sha256 TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'agent_interactive',
            status TEXT NOT NULL DEFAULT 'pending',
            approval_method TEXT NOT NULL DEFAULT '',
            approved_at TEXT,
            sent_at TEXT,
            error TEXT NOT NULL DEFAULT '',
            source_message_rowid INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        INSERT INTO drafts (recipient_handle, body, body_sha256, created_at, updated_at)
        VALUES ('+15550000199', 'Legacy draft', 'abc', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
        """
    )
    conn.commit()
    conn.close()

    db = HubDB(db_path)
    legacy = db.get_draft(1)
    assert legacy is not None
    assert legacy["body"] == "Legacy draft"
    assert legacy["attachment_path"] == ""
    assert legacy["attachment_sha256"] == ""
    assert legacy["attachment_mime"] == ""
    assert legacy["attachment_bytes"] == 0


def test_web_ui_attachment_preview_edit_and_rpc_update(tmp_path: Path):
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            outbox_dir=tmp_path / "outbox",
            chat_db_path=tmp_path / "missing_chat.db",
        ),
        security=SecurityConfig(send_approval_mode="web_only"),
        watcher=WatcherConfig(enabled=False),
    )
    app = create_app(cfg, enable_watcher=False)

    img1 = tmp_path / "first.png"
    img1.write_bytes(b"\x89PNG\r\n\x1a\nfirst-image")
    img2 = tmp_path / "second.mp4"
    img2.write_bytes(b"\x00\x00\x00\x18ftypmp42second-video")

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        token = app.state.bearer_token
        csrf = app.state.csrf_token

        # Create attachment-only draft via RPC
        r_create = client.post(
            "/api/rpc",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "action": "draft_create",
                "params": {
                    "recipient_handle": "+15550001234",
                    "attachment_path": str(img1),
                },
            },
        )
        assert r_create.status_code == 200, r_create.text
        draft_id = r_create.json()["id"]
        assert r_create.json()["attachment_mime"] == "image/png"

        # Preview blocked without CSRF
        assert client.get(f"/ui/api/drafts/{draft_id}/attachment").status_code == 403

        # Preview succeeds with CSRF
        r_prev = client.get(f"/ui/api/drafts/{draft_id}/attachment", headers={"X-CSRF-Token": csrf})
        assert r_prev.status_code == 200
        assert r_prev.content == img1.read_bytes()
        assert r_prev.headers["content-type"].startswith("image/png")

        # Update draft via RPC to swap attachment to video + add caption
        r_upd = client.post(
            "/api/rpc",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "action": "draft_update_or_discard",
                "params": {
                    "draft_id": draft_id,
                    "body": "Here is the video!",
                    "attachment_path": str(img2),
                },
            },
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["body"] == "Here is the video!"
        assert r_upd.json()["attachment_mime"] == "video/mp4"

        # Clearing body in Web UI still works because video is attached
        r_edit = client.post(
            f"/ui/api/drafts/{draft_id}/edit",
            headers={"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1:8765"},
            json={"body": ""},
        )
        assert r_edit.status_code == 200
        assert r_edit.json()["body"] == ""

        # Approve & send via Web UI forwards attachment_path to imessage.send_message_now
        with patch.object(
            app.state.hub_service.imessage,
            "send_message_now",
            return_value={"sent": True},
        ) as mock_send:
            r_app = client.post(
                f"/ui/api/drafts/{draft_id}/approve",
                headers={"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1:8765"},
            )
            assert r_app.status_code == 200
            assert r_app.json()["sent"] is True
            mock_send.assert_called_once_with(
                recipient_handle="+15550001234",
                body="",
                attachment_path=str(img2.resolve()),
                chat_id=None,
                service="auto",
            )
