"""`imessage-hub approve` sends through the daemon, because only the daemon has Full Disk Access."""

from __future__ import annotations

import argparse
import json
import subprocess
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from imessage_hub import cli
from imessage_hub.config import HubConfig, PathsConfig, WatcherConfig
from imessage_hub.server import create_app
from imessage_hub.services import HubService


@pytest.fixture
def hub(tmp_path: Path, monkeypatch):
    cfg = HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            outbox_dir=tmp_path / "outbox",
            chat_db_path=tmp_path / "missing_chat.db",
        ),
        watcher=WatcherConfig(enabled=False, desktop_notifications=False),
    )
    app = create_app(cfg, enable_watcher=False)
    local = HubService(cfg)
    local.imessage.send_message_now = MagicMock(return_value={"sent": True})
    daemon_send = MagicMock(return_value={"sent": True})
    monkeypatch.setattr("imessage_hub.imessage_client.IMessageClient.send_message_now", daemon_send)
    monkeypatch.setattr(cli, "load_config", lambda: cfg)
    monkeypatch.setattr(cli, "HubService", lambda _cfg: local)
    monkeypatch.setattr(cli.httpx, "Client", lambda **_kw: nullcontext(TestClient(app)))
    draft = local.create_draft(recipient_handle="+15550000199", body="hi")
    return local, daemon_send, draft["id"]


def _approve(draft_id: int) -> int:
    return cli.cmd_approve(argparse.Namespace(draft_id=draft_id, yes=True))


def test_daemon_sends_once_and_audit_says_cli(hub, capsys):
    local, daemon_send, draft_id = hub
    assert _approve(draft_id) == 0
    assert json.loads(capsys.readouterr().out)["sent"] is True
    daemon_send.assert_called_once()
    local.imessage.send_message_now.assert_not_called()
    assert local.db.get_draft(draft_id)["approval_method"] == "cli_approval"

    # A second approval does not send again.
    assert _approve(draft_id) == 0
    assert json.loads(capsys.readouterr().out)["sent"] is False
    daemon_send.assert_called_once()


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("imsg send failed (rc=1):\n\nauthorization denied"),
        subprocess.TimeoutExpired("imsg", 60),
        httpx.ReadTimeout("slow"),
    ],
)
def test_failed_daemon_send_is_reported_and_never_retried_locally(hub, capsys, monkeypatch, error):
    local, daemon_send, draft_id = hub
    if isinstance(error, httpx.ReadTimeout):
        monkeypatch.setattr(TestClient, "post", MagicMock(side_effect=error))
        expected = "Check Messages before sending again"
    else:
        daemon_send.side_effect = error
        timed_out = isinstance(error, subprocess.TimeoutExpired)
        expected = "Check Messages before sending again" if timed_out else "authorization denied"
    assert _approve(draft_id) == 1
    err = capsys.readouterr().err.strip()
    assert expected in err and "\n" not in err
    local.imessage.send_message_now.assert_not_called()


def test_sends_locally_when_daemon_is_not_running(hub, monkeypatch):
    local, daemon_send, draft_id = hub
    monkeypatch.setattr(TestClient, "post", MagicMock(side_effect=httpx.ConnectError("refused")))
    assert _approve(draft_id) == 0
    local.imessage.send_message_now.assert_called_once()
    daemon_send.assert_not_called()
