# Contributing to iMessage Hub

Thanks for contributing!

## Local Setup

```bash
UV_PROJECT_ENVIRONMENT="$HOME/.imessage-hub/venv" uv sync --python 3.13 --extra dev
~/.imessage-hub/venv/bin/pytest -v
```

## Guidelines

- **Keep tests 100% synthetic:** Use only fictional names (e.g., `Jordan Taylor`, `Sarah Chen`), FCC fictional `555` phone numbers (`+1555010xxxx`), and `example.com` emails. Never use real personal contacts or message history in tests or docs.
- **Preserve security invariants:** Do not add MCP tools that bypass `draft_create` + `draft_request_send`, do not bind the server to `0.0.0.0`, and do not pass tools to the background extractor.
- **Run both checks before committing:**
  ```bash
  ~/.imessage-hub/venv/bin/pytest -v
  python3 scripts/privacy_audit.py
  ```
