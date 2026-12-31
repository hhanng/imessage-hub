# MCP Tools & Client Setup

`imessage-hub` exposes 40 tools over both **Stdio** (`imessage-hub mcp`) and **Streamable HTTP** (`http://127.0.0.1:8765/mcp`, Bearer-authenticated).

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

- **Mochi / any MCP client:** use the snippet above, or Streamable HTTP at `http://127.0.0.1:8765/mcp` with the local Bearer token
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
npx skills add hhanng/imessage-hub
```
Works out of the box with **Cursor**, **Codex**, **Claude Code**, **Antigravity**, and **Gemini CLI**.

## Tool Reference (40 Tools)

### Reading & Triage
- `imsg_status` — Daemon health, Full Disk Access readiness, watcher state, taint status, queue counts, and human-readable permission issues.
- `imsg_list_chats` — List chats with resolved Apple Contact names (`include_previews=False` default keeps sessions clean/untainted).
- `imsg_read_chat` — Read thread history wrapped in `UNTRUSTED_EXTERNAL_DATA` with prompt-injection flags and `attributedBody` decoding.
- `imsg_search_messages` — Full-text search across messages by keyword, contact, or direction (`all`, `from_me`, `from_others`).
- `imsg_unread` — List unread incoming iMessages/SMS across chats.
- `imsg_new_messages` — Read messages newer than a ROWID cursor; `mark_seen=True` advances the secretary cursor.
- `imsg_summarize_thread` — Summarize a chat: last speaker, open questions, whether a reply is needed.
- `imsg_needs_reply` — List chats whose latest incoming text looks like it needs a reply, including casual Vietnamese.
- `imsg_get_triage_inbox` — Inspect messages triaged by the 24/7 watcher (summaries, urgency, needs-reply flags, injection alerts).
- `imsg_secretary_briefing` — One-shot briefing of unread texts, needs-reply chats, pending drafts, due follow-ups, and scheduled messages.

### Shared Memory & Contacts
- `contacts_search` — Search Apple Contacts by name (accent-insensitive) and return saved phones and emails.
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
- `draft_create` — Queue an outbound draft with text and/or a local photo, video, or file via `attachment_path` (never sends directly).
- `draft_reply` — Resolve a contact, load the owner's voice profile, and queue a reply draft. Empty `body` returns thread + voice guidance. Never sends.
- `draft_list` — List pending, sent, rejected, or failed drafts.
- `draft_update_or_discard` — Edit a pending draft's body and/or `attachment_path` (pass `attachment_path=""` to remove an attachment), or discard it.
- `draft_request_send` — Ask the owner to approve a pending draft. This never sends by itself.
- `send_now` — Direct owner-command send. Requires a certain recipient, `owner_commanded=True`, and the local `owner_token` from `~/.imessage-hub/owner_command_token`. Otherwise returns candidates or refuses. Supports a cancel window.
- `send_cancel` — Cancel a pending owner-command send during the cancel window.
- `gif_search` — Search animated GIFs (Tenor with no key, or KLIPY/GIPHY if configured).
- `gif_send` — Download a verified GIF and queue a draft. `owner_commanded=True` uses the same certainty rules as `send_now`.
- `gif_generate` — Generate a custom animated GIF locally (zero API keys): animated text/reaction/meme GIFs, image-to-GIF animations, or short video-to-GIF clips via `ffmpeg`. Optionally queues a draft or sends with `owner_commanded=True`.
- `imsg_action_summary` — List messages that need a reply or action.

### Schedule & Follow-ups
- `schedule_message` — Save a text for later. At `send_at` the hub creates a pending draft and asks for approval. Never auto-sends.
- `schedule_list` — List scheduled messages.
- `schedule_cancel` — Cancel a scheduled message and discard its pending draft if one exists.
- `followup_create` — Create a follow-up reminder for the owner. Never texts the other person.
- `followup_list` — List follow-up reminders.
- `followup_update` — Mark a follow-up done, cancelled, reopened, or edit its note/due time.

### Voice Twin
- `voice_get_profile` — Load the owner's texting fingerprint plus recent sent examples for one contact.
- `voice_build_profile` — Rebuild the voice profile from sent iMessages and social exports.
- `voice_ingest_social` — Ingest social posts/exports and rebuild the voice profile.

### Vault & Security
- `vault_sync` — Regenerate Markdown dossiers, upcoming agenda, and daily digest.
- `security_audit_log` — Inspect the append-only security audit trail.

## Approval rule

`draft_request_send` never delivers a message. The owner must approve in the Web Inbox (`http://127.0.0.1:8765/`), run `imessage-hub approve <id>`, click the macOS dialog (`send_approval_mode = "mac_dialog"`), or text `YES <id>` in Note to Self.

`send_now` is only for a direct owner command. It auto-sends only when the recipient is certain: an exact phone/email that already has chat history or is saved on the contact, an exact full contact name with one clear handle, or an exact group name. Partial names, nicknames, multiple matches, and never-seen unsaved handles return candidates and do not send.
