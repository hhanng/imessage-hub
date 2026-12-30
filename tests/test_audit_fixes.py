"""Audit fixes: log redaction, approval secret, file modes, stale drafts."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from imessage_hub.config import HubConfig, PathsConfig, WatcherConfig, ensure_runtime_dirs
from imessage_hub.logging_setup import configure_logging, redact_secrets, scrub_log_files
from imessage_hub.server import create_app
from imessage_hub.services import HubService


def test_redact_and_scrub_existing_logs(tmp_path: Path):
    leaked = "GET https://example.test/v1?key=dummy-gemini-key token=abc Bearer sekret-token"
    assert "dummy-gemini-key" not in redact_secrets(leaked)
    assert "sekret-token" not in redact_secrets(leaked)
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    target = log_dir / "daemon.stderr.log"
    target.write_text(leaked + "\n", encoding="utf-8")
    assert scrub_log_files(log_dir) == 1
    cleaned = target.read_text(encoding="utf-8")
    assert "dummy-gemini-key" not in cleaned
    assert "sekret-token" not in cleaned
    assert (target.stat().st_mode & 0o777) == 0o600


def test_runtime_files_are_private(tmp_path: Path):
    cfg = HubConfig(
        paths=PathsConfig(data_dir=tmp_path / "data", vault_dir=tmp_path / "vault"),
        watcher=WatcherConfig(enabled=False),
    )
    ensure_runtime_dirs(cfg)
    configure_logging(cfg)
    HubService(cfg)
    assert (cfg.paths.hub_db_path.stat().st_mode & 0o777) == 0o600
    assert (cfg.paths.approval_secret_path.stat().st_mode & 0o777) == 0o600
    log_path = cfg.paths.log_dir / "hub.log"
    if log_path.exists():
        assert (log_path.stat().st_mode & 0o777) == 0o600


def test_dashboard_does_not_leak_csrf_and_cli_approve_needs_secret(tmp_path: Path):
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            chat_db_path=tmp_path / "missing.db",
        ),
        watcher=WatcherConfig(enabled=False),
    )
    app = create_app(cfg, enable_watcher=False)
    draft = app.state.hub_service.create_draft(recipient_handle="+15550101234", body="hi")
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "csrf-token" not in page.text
        assert app.state.csrf_token not in page.text
        stolen = client.post(f"/ui/api/drafts/{draft['id']}/approve", params={"via": "cli"})
        assert stolen.status_code == 403
        denied = client.post(f"/api/local/approve/{draft['id']}")
        assert denied.status_code == 403
        unlocked = client.post("/ui/unlock", json={"secret": app.state.approval_secret})
        assert unlocked.status_code == 200
        assert unlocked.json()["csrf_token"] == app.state.csrf_token


def test_stale_pending_drafts_expire(tmp_path: Path):
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            chat_db_path=tmp_path / "missing.db",
        ),
        watcher=WatcherConfig(enabled=False),
    )
    cfg.security.pending_draft_ttl_hours = 1
    svc = HubService(cfg)
    draft = svc.create_draft(recipient_handle="+15550101234", body="old")
    old = (datetime.now(timezone.utc) - timedelta(hours=3)).replace(microsecond=0).isoformat()
    with svc.db.connect() as conn:
        conn.execute("UPDATE drafts SET created_at = ? WHERE id = ?", (old, draft["id"]))
    assert svc.expire_stale_drafts() == 1
    assert svc.db.get_draft(draft["id"])["status"] == "expired"
