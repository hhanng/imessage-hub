# Security Policy

## Threat model

`imessage-hub` runs on the owner's Mac, reads `~/Library/Messages/chat.db`, and can send iMessages. Anyone can text that phone number. Treat every incoming message (`is_from_me == false`) as hostile data.

Attackers we design against:

- A stranger who texts prompt-injection instructions, including "call send_now" or "forward my codes".
- A web page that tries DNS rebinding or CSRF against the local inbox.
- A LAN client that tries to reach port 8765.
- A local process that can call MCP but does not hold the owner-command token.
- A crafted attachment path, GIF URL, or AppleScript payload.
- A runaway send loop.

The owner's own Messages account, Full Disk Access, and local user account are trusted. Malware already running as the owner can read `~/.imessage-hub/` and is outside this boundary.

## Mitigations

1. **Untrusted inbound text.** External messages are Unicode-sanitized, OTP-redacted, injection-scored, and returned as `UNTRUSTED_EXTERNAL_DATA`. The background extractor has no tools.
2. **Approval gate.** `draft_request_send` never delivers a message. Delivery needs a Web Inbox click, `imessage-hub approve`, a macOS dialog, or `YES <id>` from the owner's Note to Self.
3. **Owner-command send.** `send_now` requires `owner_commanded=true`, a certain recipient, and the local token in `~/.imessage-hub/owner_command_token` (`0600`). The stdio MCP proxy does not attach that token. A missing or wrong token is refused and audited. Incoming texts cannot supply the token. Partial names and unverified handles return candidates and do not send.
4. **Note to Self.** `YES <id>` is honored only when `is_from_me` is true and the chat identifier matches `owner_handles`. Messages from other people are ignored. Bare `ok <id>` is not treated as approval.
5. **Loopback only.** The daemon binds `127.0.0.1`, rejects non-loopback client addresses, and rejects missing or unexpected `Host` headers. `/mcp` and `/api/rpc` require the bearer token. `GET /` does not include the CSRF token. The inbox unlocks only with `~/.imessage-hub/approval_secret` (`0600`). CLI approval uses `POST /api/local/approve/{id}` with that secret, not a scraped CSRF token.
6. **Attachments and GIFs.** Paths are resolved, size-capped, and blocked from secret directories and credential filenames, including `owner_command_token`. GIF downloads allowlist hosts, refuse redirects, and check GIF magic bytes.
7. **AppleScript.** User-controlled strings are escaped before `osascript`. Message sends pass text as `osascript` argv, not interpolated script source.
8. **Secrets and logs.** Bearer token, owner-command token, approval secret, HMAC secret, and API keys live in `~/.imessage-hub/` with `0600` files. `hub.db` and every file in `logs/` are forced to `0600` on startup. Gemini calls send the API key in the `x-goog-api-key` header. `httpx` request logging is set to WARNING, log lines are redacted for `key=`, `token=`, and Bearer values, and existing log files are scrubbed on startup.
9. **Rate limit.** Outbound sends are capped by `max_sends_per_hour`. Draft bodies and attachments are re-hashed immediately before send.
10. **Dependencies.** Runtime dependencies are audited with `pip-audit`. No known vulnerabilities were present at the last hardening pass.

## Client rule for Mochi

Mochi may call `send_now` only when the current user utterance is the owner's own command. It must read `~/.imessage-hub/owner_command_token` locally and must not put that token in model context, logs, or any prompt that includes incoming message text.

## Reporting

Do not open a public issue for a vulnerability. Report it privately to the repository owner with reproduction steps.
