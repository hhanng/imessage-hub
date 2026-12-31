"""Universal AI chat bridge for iMessage Hub (Ollama, LM Studio, OpenAI-compatible APIs).

Allows any local or cloud model that supports OpenAI/Ollama tool calling to act as a
personal iMessage assistant while going strictly through the same safeguarded
DaemonAwareDispatcher / `/api/rpc` boundary as MCP clients.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import httpx

from imessage_hub.config import HubConfig, load_config, load_local_env
from imessage_hub.mcp_server import (
    MCP_SECURITY_INSTRUCTIONS,
    DaemonAwareDispatcher,
    build_mcp_server,
)

DEFAULT_OLLAMA_CHAT_URL = "http://127.0.0.1:11434/v1"
DEFAULT_OLLAMA_CHAT_MODEL = "qwen3:8b"
DEFAULT_OPENAI_CHAT_URL = "https://api.openai.com/v1"
DEFAULT_OPENAI_CHAT_MODEL = "gpt-4o-mini"

# Focused default subset so smaller local Ollama models handle tool schemas cleanly.
CORE_CHAT_TOOL_NAMES = {
    "imsg_status",
    "imsg_list_chats",
    "imsg_read_chat",
    "imsg_search_messages",
    "imsg_unread",
    "imsg_needs_reply",
    "imsg_secretary_briefing",
    "contacts_search",
    "voice_get_profile",
    "draft_create",
    "draft_reply",
    "draft_list",
    "draft_request_send",
    "send_now",
    "send_cancel",
    "gif_search",
    "gif_send",
    "gif_generate",
    "schedule_message",
    "followup_create",
    "memory_search",
}


def build_openai_tool_schemas(
    cfg: HubConfig,
    *,
    all_tools: bool = False,
) -> list[dict[str, Any]]:
    """Export iMessage Hub MCP tools as OpenAI/Ollama function-calling schemas."""
    mcp = build_mcp_server(cfg, prefer_daemon=False)
    raw_tools = asyncio.run(mcp.list_tools())
    schemas: list[dict[str, Any]] = []
    for tool in raw_tools:
        if not all_tools and tool.name not in CORE_CHAT_TOOL_NAMES:
            continue
        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": tool.input_schema or {"type": "object", "properties": {}},
                },
            }
        )
    return schemas


def resolve_chat_endpoint(
    *,
    provider: str = "ollama",
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
) -> tuple[str, str, str]:
    """Resolve (base_url, model, api_key) for Ollama, LM Studio, or OpenAI-compatible APIs."""
    prov = provider.lower().strip()
    if prov == "ollama":
        url = (base_url or os.environ.get("OLLAMA_OPENAI_BASE_URL") or DEFAULT_OLLAMA_CHAT_URL).rstrip("/")
        mdl = model or os.environ.get("OLLAMA_CHAT_MODEL") or DEFAULT_OLLAMA_CHAT_MODEL
        key = api_key or os.environ.get("OLLAMA_API_KEY") or "ollama"
        return url, mdl, key
    if prov == "lmstudio":
        url = (base_url or os.environ.get("LMSTUDIO_BASE_URL") or "http://127.0.0.1:1234/v1").rstrip("/")
        mdl = model or os.environ.get("LMSTUDIO_MODEL") or "local-model"
        key = api_key or "lm-studio"
        return url, mdl, key
    # Generic OpenAI-compatible (OpenAI, OpenRouter, Groq, Together, vLLM, etc.)
    url = (base_url or os.environ.get("OPENAI_BASE_URL") or DEFAULT_OPENAI_CHAT_URL).rstrip("/")
    mdl = model or os.environ.get("OPENAI_MODEL") or DEFAULT_OPENAI_CHAT_MODEL
    key = api_key or os.environ.get("OPENAI_API_KEY") or ""
    return url, mdl, key


def run_chat_turn(
    messages: list[dict[str, Any]],
    *,
    dispatcher: DaemonAwareDispatcher,
    tools: list[dict[str, Any]],
    base_url: str,
    model: str,
    api_key: str = "",
    max_tool_rounds: int = 8,
    timeout: float = 120.0,
    http_client: httpx.Client | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Execute one assistant turn with multi-step tool calling against an OpenAI-compatible endpoint."""
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    endpoint = f"{base_url.rstrip('/')}/chat/completions"
    tool_events: list[dict[str, Any]] = []

    def _post(client: httpx.Client) -> dict[str, Any]:
        resp = client.post(
            endpoint,
            headers=headers,
            json={
                "model": model,
                "messages": messages,
                "tools": tools,
                "tool_choice": "auto",
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        return resp.json()

    own_client = http_client is None
    client = http_client or httpx.Client(trust_env=False, timeout=timeout)
    try:
        for _ in range(max_tool_rounds):
            data = _post(client)
            choices = data.get("choices") or []
            if not choices:
                return "(No response from model.)", tool_events
            msg = choices[0].get("message") or {}
            tool_calls = msg.get("tool_calls") or []
            assistant_entry: dict[str, Any] = {
                "role": "assistant",
                "content": msg.get("content") or "",
            }
            if tool_calls:
                assistant_entry["tool_calls"] = tool_calls
            messages.append(assistant_entry)

            if not tool_calls:
                return str(msg.get("content") or "").strip(), tool_events

            for tc in tool_calls:
                fn = tc.get("function") or {}
                tool_name = str(fn.get("name") or "")
                raw_args = fn.get("arguments")
                if isinstance(raw_args, str):
                    try:
                        parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                    except json.JSONDecodeError:
                        parsed_args = {}
                elif isinstance(raw_args, dict):
                    parsed_args = raw_args
                else:
                    parsed_args = {}

                result = dispatcher.call(tool_name, parsed_args)
                tool_events.append({"tool": tool_name, "args": parsed_args, "ok": result.get("ok", True)})
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(tc.get("id") or f"call_{len(tool_events)}"),
                        "name": tool_name,
                        "content": json.dumps(result, ensure_ascii=False, default=str),
                    }
                )
        return "(Reached max tool-calling rounds for this turn.)", tool_events
    finally:
        if own_client:
            client.close()


def interactive_chat_loop(
    *,
    cfg: HubConfig | None = None,
    provider: str = "ollama",
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    all_tools: bool = False,
    one_shot_prompt: str | None = None,
) -> int:
    """Run an interactive terminal chat session (or single prompt) wired to iMessage Hub."""
    resolved_cfg = cfg or load_config()
    load_local_env(resolved_cfg)
    url, mdl, key = resolve_chat_endpoint(
        provider=provider,
        model=model,
        base_url=base_url,
        api_key=api_key,
    )
    dispatcher = DaemonAwareDispatcher(resolved_cfg, prefer_daemon=True)
    tools = build_openai_tool_schemas(resolved_cfg, all_tools=all_tools)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": MCP_SECURITY_INSTRUCTIONS},
    ]

    if one_shot_prompt:
        messages.append({"role": "user", "content": one_shot_prompt})
        reply, events = run_chat_turn(
            messages,
            dispatcher=dispatcher,
            tools=tools,
            base_url=url,
            model=mdl,
            api_key=key,
        )
        for ev in events:
            print(f"  [tool] {ev['tool']}")
        print(reply)
        return 0

    print(f"iMessage Hub AI Chat ({provider} · {mdl} · {len(tools)} tools)")
    print(f"Endpoint: {url}")
    print("Type your request (or 'exit' to quit).\n")

    while True:
        try:
            user_text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye.")
            return 0
        if not user_text:
            continue
        if user_text.lower() in {"exit", "quit", "/quit", "/exit"}:
            print("Bye.")
            return 0
        messages.append({"role": "user", "content": user_text})
        try:
            reply, events = run_chat_turn(
                messages,
                dispatcher=dispatcher,
                tools=tools,
                base_url=url,
                model=mdl,
                api_key=key,
            )
            for ev in events:
                print(f"  [tool] {ev['tool']}")
            print(f"\nai> {reply}\n")
        except httpx.ConnectError:
            print(
                f"\n[error] Could not connect to {url}. "
                "If using Ollama, make sure it is running (`ollama serve`) and the model is pulled.\n"
            )
            messages.pop()
        except httpx.HTTPStatusError as exc:
            print(f"\n[error] Model API returned {exc.response.status_code}: {exc.response.text[:300]}\n")
            messages.pop()
        except Exception as exc:
            print(f"\n[error] {exc}\n")
            messages.pop()
