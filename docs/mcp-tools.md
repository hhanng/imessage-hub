# MCP Tools & Client Setup

`imessage-hub` exposes 19 tools over both **Stdio** (`imessage-hub mcp`) and **Streamable HTTP** (`http://127.0.0.1:8765/mcp`, Bearer-authenticated).

## Auto-Configure Clients

```bash
imessage-hub configure-clients
```

## Manual Client Config Snippet

All clients use the same zero-secret stdio proxy (automatically reads `~/.imessage-hub/token` and proxies to the 24/7 daemon):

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

- **Antigravity:** `~/.gemini/config/mcp_config.json`
- **Claude Desktop:** `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Claude Code:** `~/.claude.json` (or `claude mcp add --scope user imessage-hub -- ~/.imessage-hub/venv/bin/imessage-hub mcp`)
- **Cursor:** `~/.cursor/mcp.json` (or `.cursor/mcp.json` per workspace)
- **Gemini CLI:** `~/.gemini/settings.json`
- **OpenAI Codex CLI:** `~/.codex/config.toml` (or run `codex mcp add imessage-hub -- ~/.imessage-hub/venv/bin/imessage-hub mcp`):
  ```toml
  [mcp_servers.imessage-hub]
  command = "/Users/<your-username>/.imessage-hub/venv/bin/imessage-hub"
  args = ["mcp"]
  ```

## Install the Agent Skill

```bash
npx skills add khanimation/imessage-hub
```
Works out of the box with **Cursor**, **Codex**, **Claude Code**, **Antigravity**, and **Gemini CLI**.

## Tool Reference (19 Tools)

### Reading & Triage
- `imsg_status` — Daemon health, Full Disk Access readiness, watcher state, taint status, and queue counts.
- `imsg_list_chats` — List chats with resolved Apple Contact names (`include_previews=False` default keeps sessions clean/untainted).
- `imsg_read_chat` — Read thread history wrapped in `UNTRUSTED_EXTERNAL_DATA` with prompt-injection flags and `attributedBody` decoding.
- `imsg_search_messages` — Full-text search across messages by keyword, contact, or direction (`all`, `from_me`, `from_others`).
- `imsg_get_triage_inbox` — Inspect messages triaged by the 24/7 watcher (summaries, urgency, needs-reply flags, injection alerts).

### Shared Memory & Contacts
- `memory_search` — Full-text FTS5 search across retained memories and contact dossiers.
- `memory_save` — Store a fact/preference/commitment (`user_direct` saves active; `imessage_external` stages as `proposed`).
- `memory_review_proposed` — List, approve, or archive memories proposed from incoming texts.
- `contact_profile` — Read or update a contact's dossier, alias, relationship, priority, and `auto_send_allowed` allowlist flag.

### Events, Reminders & Notes Staging
- `staged_list` — List proposed or synced calendar events, reminders, and notes.
- `staged_create` — Stage a new event, reminder, or note.
- `staged_sync` — Push a staged item to `apple_calendar`, `apple_reminders` (`remindctl`), `apple_notes`, or generate a `google_calendar` handoff payload + link.
- `staged_mark_synced` — Mark a staged item synced after pushing via an external calendar plugin.

### Drafts & Safeguarded Sending
- `draft_create` — Queue an outbound draft with text and/or a local photo, video, or file via `attachment_path` (never sends directly; validates path against restricted secret locations and computes SHA-256 hashes of both body and attachment).
- `draft_list` — List pending, sent, rejected, or failed drafts.
- `draft_update_or_discard` — Edit a pending draft's body and/or `attachment_path` (pass `attachment_path=""` to remove an attachment), or discard it.
- `draft_request_send` — Request delivery through the active send gate (`session_aware`, `mac_dialog`, or `web_only`).

### Vault & Security
- `vault_sync` — Regenerate Markdown dossiers, upcoming agenda, and daily digest.
- `security_audit_log` — Inspect the append-only security audit trail.
