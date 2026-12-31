from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from imessage_hub.ai_bridge import build_openai_tool_schemas, resolve_chat_endpoint, run_chat_turn
from imessage_hub.config import HubConfig, PathsConfig, read_bearer_token
from imessage_hub.server import create_app


def _make_cfg(tmp_path: Path) -> HubConfig:
    return HubConfig(
        paths=PathsConfig(
            data_dir=tmp_path / "data",
            vault_dir=tmp_path / "vault",
            outbox_dir=tmp_path / "outbox",
            chat_db_path=tmp_path / "missing-chat.db",
        )
    )


def test_api_tools_requires_bearer_and_returns_openai_and_anthropic_formats(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    app = create_app(cfg, enable_watcher=False)
    token = read_bearer_token(cfg)

    with TestClient(app) as client:
        unauth = client.get("/api/tools")
        assert unauth.status_code == 401

        resp = client.get("/api/tools", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["format"] == "openai"
        assert body["count"] >= 35
        assert "UNTRUSTED_EXTERNAL_DATA" in body["system_prompt"]
        first = body["tools"][0]
        assert first["type"] == "function"
        assert "name" in first["function"]
        assert "parameters" in first["function"]
        tool_names = {t["function"]["name"] for t in body["tools"]}
        assert "draft_create" in tool_names
        assert "send_imessage" not in tool_names

        anth = client.get("/api/tools?format=anthropic", headers={"Authorization": f"Bearer {token}"})
        assert anth.status_code == 200
        anth_body = anth.json()
        assert anth_body["format"] == "anthropic"
        assert "input_schema" in anth_body["tools"][0]


def test_resolve_chat_endpoint_defaults() -> None:
    url, model, key = resolve_chat_endpoint(provider="ollama")
    assert url == "http://127.0.0.1:11434/v1"
    assert model == "qwen3:8b"
    assert key == "ollama"

    url2, model2, _ = resolve_chat_endpoint(provider="lmstudio", model="qwen2.5")
    assert url2 == "http://127.0.0.1:1234/v1"
    assert model2 == "qwen2.5"


def test_build_openai_tool_schemas_core_vs_all(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    core = build_openai_tool_schemas(cfg, all_tools=False)
    full = build_openai_tool_schemas(cfg, all_tools=True)
    assert 15 <= len(core) < len(full)
    assert len(full) >= 35


def test_run_chat_turn_executes_tool_call_and_returns_final_reply() -> None:
    class FakeDispatcher:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        def call(self, action: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            self.calls.append((action, params or {}))
            return {"ok": True, "counts": {"pending_drafts": 0}}

    turn = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        turn["n"] += 1
        if turn["n"] == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "imsg_status",
                                            "arguments": json.dumps({}),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Daemon is healthy with 0 pending drafts.",
                        }
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    dispatcher = FakeDispatcher()
    messages = [{"role": "user", "content": "Check my iMessage status"}]

    with httpx.Client(transport=transport) as client:
        reply, events = run_chat_turn(
            messages,
            dispatcher=dispatcher,  # type: ignore[arg-type]
            tools=[{"type": "function", "function": {"name": "imsg_status", "parameters": {"type": "object"}}}],
            base_url="http://127.0.0.1:11434/v1",
            model="qwen3:8b",
            http_client=client,
        )

    assert "0 pending drafts" in reply
    assert dispatcher.calls == [("imsg_status", {})]
    assert len(events) == 1
    assert events[0]["tool"] == "imsg_status"
