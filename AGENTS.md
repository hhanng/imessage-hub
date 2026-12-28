# Agent Guidelines (`imessage-hub`)

Instructions for coding agents (Antigravity, Claude Code, Gemini CLI) working in this repository:

- **Security boundaries are non-negotiable:**
  - Never expose a direct `send_imessage` MCP tool that skips the draft queue and approval gate in `src/imessage_hub/services.py`.
  - Keep the server strictly loopback (`127.0.0.1`) with Bearer auth on `/mcp` & `/api/rpc` and CSRF + Origin checks on `/ui/api/*`.
  - Keep `src/imessage_hub/llm_extractor.py` strictly tool-less (structured JSON extraction only).
- **No personal data in repo:** Never commit real phone numbers, emails, `/Users/<name>` paths, API keys, or files in `vault/` or `outbox/`.
- **Verification before finishing:** Always run `pytest -v` and `python3 scripts/privacy_audit.py`.
