# Connect iMessage Hub to Any AI

`imessage-hub` runs as a local macOS daemon (`127.0.0.1:8765`) and speaks **three standard interfaces** so it works with every AI assistant—cloud or 100% local:

| Your AI | Connection Method |
|---|---|
| **Claude Desktop / Claude Code** | MCP Stdio (`imessage-hub mcp`) |
| **Antigravity / Cursor / Windsurf / Cline / Zed / Codex / Gemini CLI** | MCP Stdio (`imessage-hub mcp`) |
| **Ollama (100% Local)** | Built-in `imessage-hub chat` OR `GET /api/tools` + `POST /api/rpc` |
| **LM Studio / Open WebUI / AnythingLLM** | `imessage-hub chat --provider lmstudio` OR Streamable HTTP `/mcp` |
| **OpenAI / OpenRouter / LangChain / Custom Personal AI** | `GET /api/tools?format=openai` + `POST /api/rpc` |

---

## 1. Install Once (macOS)

```bash
curl -fsSL https://raw.githubusercontent.com/hhanng/imessage-hub/main/install.sh | bash
```

Then grant one-time **Full Disk Access** (see [docs/full-disk-access.md](full-disk-access.md)) and verify:

```bash
imessage-hub doctor
```

---

## 2. Claude Desktop, Claude Code, Antigravity, Cursor, Windsurf, Codex, Gemini CLI

Auto-configure detected clients in one command:

```bash
imessage-hub configure-clients
```

Or paste this into your client's MCP config file:

```json
{
  "mcpServers": {
    "imessage-hub": {
      "command": "/Users/<your-username>/.imessage-hub/venv/bin/imessage-hub",
      "args": ["mcp"]
    }
  }
}
```

- **Claude Desktop:** `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Claude Code:** `claude mcp add --scope user imessage-hub -- ~/.imessage-hub/venv/bin/imessage-hub mcp`
- **Antigravity:** `~/.gemini/config/mcp_config.json`
- **Cursor:** `~/.cursor/mcp.json`
- **Gemini CLI:** `~/.gemini/settings.json`
- **OpenAI Codex CLI:** `codex mcp add imessage-hub -- ~/.imessage-hub/venv/bin/imessage-hub mcp`

---

## 3. Ollama (100% Local, Free, Offline)

### Option A — Instant Terminal Chat (Built-In)

Pull any tool-capable Ollama model (such as `qwen3:8b` or `llama3.1:8b`) and start chatting:

```bash
ollama pull qwen3:8b
imessage-hub chat --provider ollama --model qwen3:8b
```

Single prompt mode:

```bash
imessage-hub chat --model qwen3:8b -p "Check my unread texts and draft a reply to Jordan in my style"
```

### Option B — Connect Your Own Ollama / Python / OpenAI-Compatible Agent

`imessage-hub` exposes `GET /api/tools` (OpenAI/Ollama or Anthropic tool schemas + security prompt) and `POST /api/rpc` on `127.0.0.1:8765` with Bearer auth from `~/.imessage-hub/token`:

```python
from pathlib import Path
import json
import httpx

TOKEN = Path.home().joinpath(".imessage-hub/token").read_text().strip()
HEADERS = {"Authorization": f"Bearer {TOKEN}"}

# 1. Auto-discover all iMessage Hub tools in OpenAI/Ollama format
meta = httpx.get("http://127.0.0.1:8765/api/tools?format=openai", headers=HEADERS).json()
tools = meta["tools"]
system_prompt = meta["system_prompt"]

# 2. Send to Ollama (http://127.0.0.1:11434/v1/chat/completions) or OpenAI / LM Studio / OpenRouter
resp = httpx.post(
    "http://127.0.0.1:11434/v1/chat/completions",
    json={
        "model": "qwen3:8b",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "Who is waiting for a reply from me?"},
        ],
        "tools": tools,
    },
    timeout=120.0,
).json()

# 3. Execute any requested tool call safely via /api/rpc
for tc in resp["choices"][0]["message"].get("tool_calls", []):
    fn = tc["function"]
    result = httpx.post(
        "http://127.0.0.1:8765/api/rpc",
        headers=HEADERS,
        json={"action": fn["name"], "params": json.loads(fn["arguments"] or "{}")},
    ).json()
    print(fn["name"], "->", result)
```

---

## 4. LM Studio & Any OpenAI-Compatible Provider

```bash
# LM Studio local server
imessage-hub chat --provider lmstudio --model local-model

# OpenAI / OpenRouter / Groq / vLLM
OPENAI_API_KEY="sk-..." imessage-hub chat --provider openai --model gpt-4o-mini
OPENAI_API_KEY="sk-or-..." imessage-hub chat --provider openai --base-url https://openrouter.ai/api/v1 --model anthropic/claude-3.5-sonnet
```

---

## 5. Streamable HTTP MCP (Web Agents & Custom Frameworks)

- **Endpoint:** `http://127.0.0.1:8765/mcp`
- **Header:** `Authorization: Bearer <contents of ~/.imessage-hub/token>`

All interfaces enforce the exact same security boundaries: loopback-only binding, `UNTRUSTED_EXTERNAL_DATA` tagging on incoming texts, Voice Twin matching, and approval-gated outbound drafts.
