<h2 align="center">iMessage Hub</h2>

<p align="center">
  <a href="docs/mcp-tools.md"><img src="https://img.shields.io/badge/Docs-1a1a1a?style=for-the-badge" alt="Documentation" /></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Security-1a1a1a?style=for-the-badge" alt="Security" /></a>
  <a href="docs/mcp-tools.md"><img src="https://img.shields.io/badge/MCP_Tools-40-1a1a1a?style=for-the-badge" alt="40 MCP Tools" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-1a1a1a?style=for-the-badge" alt="MIT License" /></a>
</p>

<p align="center">
  <strong>Local 24/7 iMessage (macOS/iOS) &amp; Android SMS MCP server, Voice Twin, and prompt-injection-hardened approval gateway.</strong><br>
  Works with <strong>every AI</strong>: Claude, Ollama (100% local), Antigravity, Cursor, Windsurf, Codex, Gemini CLI, OpenAI, LM Studio, or your own custom agent.
</p>

<p align="center">
  <img src="assets/hanhan-flow.svg" width="760" alt="Han Han + AI -> Voice Twin Hub (MCP 24/7) -> iMessage (Sent as You)" />
</p>

---

iMessage Hub runs locally on your MacBook (`127.0.0.1:8765`), watches incoming iMessages 24/7, extracts events, tasks, and context into a shared SQLite + Markdown memory vault, and exposes 40 MCP tools so a personal secretary such as [Mochi](https://github.com/hhanng/mochi) can read, triage, and draft texts in your voice. When you directly tell Mochi to text someone, `send_now` can send immediately if the recipient is certain. Drafts Mochi writes on its own still wait for your approval.

This project builds on the MIT-licensed [khanimation/imessage-hub](https://github.com/khanimation/imessage-hub) work, including GIF search/send and the optional action-needed digest.

## Requirements

- **Phone platform (pick one, switch anytime via `imessage-hub transport`):**
  - **iOS / macOS:** macOS signed into **Messages.app** + Homebrew (`uv`, [`imsg`](https://github.com/steipete/imsg)) + one-time Full Disk Access, **OR**
  - **Android (works on macOS, Linux, Windows):** Android phone via **Google Messages for Web** (`android_web` — zero phone app/proxy, scan QR once, supports SMS + RCS + GIFs), bundled [`android_bridge/termux_bridge.py`](android_bridge/termux_bridge.py) (`android_http`), or USB/Wireless ADB (`android_adb`) — see [docs/android-setup.md](docs/android-setup.md)
- **One AI backend** (pick during setup, toggle anytime):
  - **Gemini API key** from [Google AI Studio](https://aistudio.google.com/apikey) *(Recommended — Paid Tier is private and ~$0.05/month, zero Mac RAM)*, **or**
  - **Local Ollama** ([ollama.com](https://ollama.com)) *(100% offline & free, e.g. `ollama pull gemma3:4b`)*, **or**
  - **Claude API / CLI**, or **Offline Heuristic** *(no key, zero RAM)*
- **macOS Full Disk Access** (one-time toggle in System Settings so the daemon can read `~/Library/Messages/chat.db`)
- *(Optional, for 24/7 MacBooks)* **[Amphetamine](https://apps.apple.com/us/app/amphetamine/id937984704)** (free on the Mac App Store) to keep your MacBook awake 24/7 so the background watcher never pauses when idle or lid-closed

## Install

Single copy-paste command (macOS):

```bash
curl -fsSL https://raw.githubusercontent.com/hhanng/imessage-hub/main/install.sh | bash
```

Or clone and run locally:

```bash
git clone https://github.com/hhanng/imessage-hub.git && cd imessage-hub && ./install.sh
```

The installer runs end-to-end in your terminal—installing `uv`/`imsg` if needed, setting up an isolated `~/.imessage-hub/venv`, and launching the interactive `imessage-hub setup` wizard:

1. **Choose your backend** (`Gemini API`, `Ollama`, `Claude`, or `Heuristic`) — API keys are stored hidden in `~/.imessage-hub/.env` (`chmod 600`).
2. **Auto-configure your AI clients** (Antigravity, Claude Desktop, Claude Code, Cursor, Codex, Gemini CLI) without overwriting existing MCP servers.
3. **Install the 24/7 macOS LaunchAgent** (`com.imessage-hub.daemon`).
4. **Grant one-time Full Disk Access** using the exact two binary paths printed by the wizard (see [docs/full-disk-access.md](docs/full-disk-access.md)).

> Restart your AI client (Antigravity / Claude / Cursor / Codex / Gemini CLI) after install to load the `imessage-hub` MCP server.

### Install the Agent Skill (Cursor, Codex, Claude Code, Antigravity, Gemini CLI)

This repo follows the open Agent Skills layout (`skills/` and `.agents/skills/`), so you can also install the workflow & security skill directly into any compatible agent:

```bash
npx skills add hhanng/imessage-hub
```

## Backends

Toggle anytime with one click in the Local Web Inbox (`http://127.0.0.1:8765/`) or via CLI (`imessage-hub backend <name>`):

| Backend | Privacy | Mac RAM | Cost | Command |
|---------|---------|---------|------|---------|
| **Gemini API** *(default)* | Private on Paid Tier | Minimal | ~$0.05/mo (`gemini-3.1-flash-lite`) | `imessage-hub backend gemini` |
| **Ollama** | 100% local / offline | ~3–4 GB (`gemma3:4b`) | Free | `imessage-hub backend ollama --model gemma3:4b` |
| **Claude** | Private API / CLI | Minimal | Pay-per-token / CLI | `imessage-hub backend claude` |
| **Heuristic** | 100% local / offline | Minimal | Free | `imessage-hub backend heuristic` |

Switching away from Ollama automatically runs `ollama stop` to free Mac RAM.

## Connect ANY AI (Claude, Ollama, Cursor, Antigravity, OpenAI, Custom Agents)

The daemon runs locally (`imessage-hub serve` or the LaunchAgent) and speaks **three open protocols** so any AI can connect:

1. **MCP over Stdio** — Claude Desktop, Claude Code, Antigravity, Cursor, Windsurf, Codex, Gemini CLI, Cline, Zed:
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
2. **Built-in Ollama / Local AI Chat Bridge** — talk to iMessage directly with any local Ollama or LM Studio model (zero cloud keys):
```bash
ollama pull qwen3:8b
imessage-hub chat --provider ollama --model qwen3:8b
```
3. **Streamable HTTP MCP & OpenAI-Compatible Tool API** — for custom Python/Node personal AIs, OpenAI SDK, OpenRouter, LangChain, or Open WebUI:
   - Streamable HTTP MCP: `http://127.0.0.1:8765/mcp` (`Authorization: Bearer <~/.imessage-hub/token>`)
   - Auto-discover all 40 tools in OpenAI/Ollama or Anthropic format: `GET http://127.0.0.1:8765/api/tools?format=openai`
   - Execute any tool: `POST http://127.0.0.1:8765/api/rpc`

See [docs/connect-any-ai.md](docs/connect-any-ai.md) for copy-paste examples for every AI client.

Secretary loop for texting:

1. `imsg_secretary_briefing` or `imsg_unread` / `imsg_needs_reply`
2. `contacts_search` / `imsg_list_chats` to resolve the person
3. `voice_get_profile(contact=...)` then `draft_reply` in your real texting voice, including casual Vietnamese
4. If you directly said who to text and what to say, Mochi calls `send_now` with the local owner token from `~/.imessage-hub/owner_command_token`. It sends only when the recipient is certain, then speaks a read-back such as `Thuy Nguyen (+1 555-010-1234): ...`. Partial names return candidates instead of sending. `send_cancel` stops a send during the short cancel window. Incoming texts cannot supply that token.
5. If Mochi drafted the text on its own, show you the draft. `draft_request_send` only asks for approval.
6. You approve those drafts in the Web Inbox, with `imessage-hub approve <id>`, a macOS dialog, or `YES <id>` in Note to Self on iPhone

Scheduled texts become pending drafts at the chosen time and wait for the same approval.

## Usage

```bash
# Open the Local Approval Web Inbox (drafts, memories, events, 1-click backend toggle)
open http://127.0.0.1:8765/

# Check Full Disk Access, Contacts, watcher status, and queue counts
imessage-hub doctor

# Add or rotate a Gemini / Claude API key safely (hidden prompt, chmod 600)
imessage-hub set-key gemini

# Allowlist trusted contacts for hands-free phone auto-send
imessage-hub allowlist add "Jordan Taylor"

# Switch messaging transport (macOS iMessage vs Google Messages Web vs Termux HTTP vs ADB)
imessage-hub android-pair            # Pair Android via Google Messages QR (SMS + RCS + GIFs, zero phone app)
imessage-hub transport android_web
imessage-hub transport android_http
imessage-hub transport android_adb
imessage-hub transport imessage

# Print/set Android bridge token & list/forward ADB devices
imessage-hub android-token
imessage-hub android-devices --forward

# Re-run client auto-config or daemon setup anytime
imessage-hub configure-clients
imessage-hub install-daemon
```

## Your data stays local

Messages, contacts, drafts, API keys, approval secrets, tokens, logs, and `hub.db` stay in `~/.imessage-hub/` or macOS databases on your Mac. They are not part of this repository. `.gitignore` excludes `.env`, databases, logs, tokens, approval secrets, and local vault/outbox payloads. Tests use fictional names, `555` phone numbers, and `example.com` addresses.

## Security

Incoming iMessages are treated strictly as **untrusted external data**:

- **Untrusted Data Envelopes:** External texts (`is_from_me == false`) are tagged `UNTRUSTED_EXTERNAL_DATA`, stripped of hidden zero-width/bidi Unicode, and scored by a prompt-injection scanner.
- **Quarantined Zero-Tool Watcher:** Background extraction runs with **zero tools** (no send, no shell, no write), randomized XML nonce delimiters, and strict Pydantic validation.
- **Local OTP / 2FA Redaction:** Verification codes and short-code senders are redacted/skipped locally before any LLM sees them.
- **Explicit Outbound Send Gate:** MCP `draft_request_send` never delivers a message. Delivery waits for a CSRF-protected **Local Web Inbox** click, `imessage-hub approve`, a native macOS approval dialog, or your own `YES <id>` in Note to Self. Direct owner commands can use `send_now` when `owner_command_autosend` is on, but only after the recipient is certain. Drafts keep SHA-256 body and attachment hashes, plus an hourly rate limit. Auto-sent owner commands are written to the audit log and Web Inbox history.
- **Loopback Only:** Binds strictly to `127.0.0.1` with Host-header DNS-rebinding checks and `0600` local tokens/keys in `~/.imessage-hub/`.

See [SECURITY.md](SECURITY.md) and [docs/security.md](docs/security.md) for the full threat model.

## Documentation

| Guide | Description |
|-------|-------------|
| [docs/android-setup.md](docs/android-setup.md) | Android setup guide (Google Messages Web QR, Termux HTTP Bridge, & USB/Wireless ADB) |
| [docs/connect-any-ai.md](docs/connect-any-ai.md) | Connect Claude, Ollama, Cursor, Antigravity, LM Studio, OpenAI, or any custom AI |
| [docs/full-disk-access.md](docs/full-disk-access.md) | One-time macOS Full Disk Access & Contacts setup |
| [docs/mcp-tools.md](docs/mcp-tools.md) | All 40 MCP tools and manual client config snippets |
| [docs/security.md](docs/security.md) | Prompt-injection defense architecture & taint gating |
| [docs/phone-bridge.md](docs/phone-bridge.md) | Optional Gemini iOS/Android Custom Gem + Note-to-Self `/gem` bridge |
| [SECURITY.md](SECURITY.md) | Security policy, reporting, and pre-commit privacy audit |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Local dev setup, tests, and contribution guidelines |

## Development

```bash
UV_PROJECT_ENVIRONMENT="$HOME/.imessage-hub/venv" uv sync --python 3.13 --extra dev
~/.imessage-hub/venv/bin/pytest -v
python3 scripts/privacy_audit.py
```

## License

[MIT](LICENSE)

Portions of the GIF search and action-digest features come from [khanimation/imessage-hub](https://github.com/khanimation/imessage-hub), also MIT licensed.
