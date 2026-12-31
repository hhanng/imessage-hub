"""Command-line interface for imessage-hub (`setup`, `serve`, `mcp`, `backend`, `set-key`, etc.)."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import uvicorn

from imessage_hub.config import (
    DEFAULT_MODELS_BY_BACKEND,
    HubConfig,
    ensure_runtime_dirs,
    load_config,
    read_android_bridge_token,
    read_approval_secret,
    read_bearer_token,
    read_outbox_secret,
    save_android_bridge_token,
    save_api_key_to_env,
    update_extractor_in_config,
    update_transport_in_config,
)
from imessage_hub.mcp_server import build_mcp_server
from imessage_hub.security import format_bytes
from imessage_hub.server import create_app
from imessage_hub.services import HubService
from imessage_hub.vault import sync_markdown_vault
from imessage_hub.watcher import IMessageWatcher

LAUNCHAGENT_LABEL = "com.imessage-hub.daemon"


def _executable_path() -> str:
    candidate = Path(sys.argv[0]).resolve()
    if candidate.exists() and candidate.name == "imessage-hub":
        return str(candidate)
    venv_bin = Path.home() / ".imessage-hub" / "venv" / "bin" / "imessage-hub"
    if venv_bin.exists():
        return str(venv_bin)
    return "imessage-hub"


def _launchagent_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHAGENT_LABEL}.plist"


def _render_launchagent_plist(cfg_data_dir: Path) -> str:
    home = str(Path.home())
    exe = _executable_path()
    log_dir = cfg_data_dir / "logs"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{LAUNCHAGENT_LABEL}</string>

    <key>ProgramArguments</key>
    <array>
        <string>{exe}</string>
        <string>serve</string>
    </array>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:{home}/.local/bin</string>
        <key>IMESSAGE_HUB_DATA_DIR</key>
        <string>{cfg_data_dir}</string>
    </dict>

    <key>RunAtLoad</key>
    <true/>

    <key>KeepAlive</key>
    <true/>

    <key>ThrottleInterval</key>
    <integer>10</integer>

    <key>ProcessType</key>
    <string>Background</string>

    <key>StandardOutPath</key>
    <string>{log_dir}/daemon.stdout.log</string>

    <key>StandardErrorPath</key>
    <string>{log_dir}/daemon.stderr.log</string>
</dict>
</plist>
"""


def _restart_launchagent_if_loaded() -> bool:
    uid = os.getuid()
    proc = subprocess.run(
        ["launchctl", "kickstart", "-k", f"gui/{uid}/{LAUNCHAGENT_LABEL}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def build_client_snippets(cfg_port: int) -> dict[str, Any]:
    exe = _executable_path()
    stdio_entry = {
        "command": exe,
        "args": ["mcp"],
    }
    return {
        "recommended_stdio_entry": stdio_entry,
        "notes": (
            "Stdio mode (`imessage-hub mcp`) automatically proxies to the 24/7 local daemon at "
            f"http://127.0.0.1:{cfg_port} using ~/.imessage-hub/token (mode 0600)—so zero tokens "
            "need to be stored in client configs and only the single daemon needs Full Disk Access."
        ),
        "clients": {
            "antigravity": {
                "config_path": str(Path.home() / ".gemini" / "config" / "mcp_config.json"),
                "snippet": {"mcpServers": {"imessage-hub": stdio_entry}},
            },
            "claude_desktop": {
                "config_path": str(
                    Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
                ),
                "snippet": {"mcpServers": {"imessage-hub": stdio_entry}},
            },
            "claude_code": {
                "config_path": str(Path.home() / ".claude.json"),
                "cli_command": f'claude mcp add --scope user imessage-hub -- "{exe}" mcp',
                "snippet": {"mcpServers": {"imessage-hub": stdio_entry}},
            },
            "gemini_cli": {
                "config_path": str(Path.home() / ".gemini" / "settings.json"),
                "snippet": {"mcpServers": {"imessage-hub": stdio_entry}},
            },
            "cursor": {
                "config_path": str(Path.home() / ".cursor" / "mcp.json"),
                "snippet": {"mcpServers": {"imessage-hub": stdio_entry}},
            },
            "codex": {
                "config_path": str(Path.home() / ".codex" / "config.toml"),
                "cli_command": f'codex mcp add imessage-hub -- "{exe}" mcp',
                "toml_snippet": f'[mcp_servers.imessage-hub]\ncommand = "{exe}"\nargs = ["mcp"]\n',
            },
        },
    }


def _merge_codex_toml(path: Path, exe: str) -> None:
    """Safely add or update [mcp_servers.imessage-hub] in ~/.codex/config.toml."""
    import re

    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    block = f'[mcp_servers.imessage-hub]\ncommand = "{exe}"\nargs = ["mcp"]\n'
    section_re = re.compile(r"(?ms)^\[mcp_servers\.imessage-hub\]\n.*?(?=^\[|\Z)")
    if section_re.search(text):
        new_text = section_re.sub(block + "\n", text, count=1)
    else:
        sep = "\n" if text and not text.endswith("\n") else ""
        pad = "\n" if text.strip() else ""
        new_text = text + sep + pad + block
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(new_text, encoding="utf-8")
    tmp.replace(path)


def _merge_mcp_json(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raw = path.read_text(encoding="utf-8").strip()
        data = json.loads(raw) if raw else {}
    else:
        data = {}
    if not isinstance(data, dict):
        raise ValueError(f"Unexpected JSON root in {path}")
    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError(f"Unexpected mcpServers field in {path}")
    servers["imessage-hub"] = entry
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def configure_detected_clients(*, force_all: bool = False) -> list[dict[str, Any]]:
    """Safely register `imessage-hub` in detected AI clients without disturbing existing servers."""
    exe = _executable_path()
    entry = {"command": exe, "args": ["mcp"]}
    results: list[dict[str, Any]] = []

    candidates = [
        (
            "antigravity",
            Path.home() / ".gemini" / "config" / "mcp_config.json",
            Path("/Applications/Antigravity.app").exists()
            or Path("/Applications/Antigravity IDE.app").exists()
            or (Path.home() / ".gemini" / "config").exists(),
        ),
        (
            "claude_desktop",
            Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json",
            Path("/Applications/Claude.app").exists()
            or (Path.home() / "Library" / "Application Support" / "Claude").exists(),
        ),
        (
            "gemini_cli",
            Path.home() / ".gemini" / "settings.json",
            bool(shutil.which("gemini")) or (Path.home() / ".gemini" / "settings.json").exists(),
        ),
        (
            "cursor",
            Path.home() / ".cursor" / "mcp.json",
            Path("/Applications/Cursor.app").exists() or (Path.home() / ".cursor").exists(),
        ),
    ]

    for name, cfg_path, detected in candidates:
        if not (force_all or detected):
            results.append({"client": name, "configured": False, "reason": "not_detected"})
            continue
        try:
            _merge_mcp_json(cfg_path, entry)
            results.append({"client": name, "configured": True, "path": str(cfg_path)})
        except Exception as exc:
            results.append({"client": name, "configured": False, "error": str(exc)})

    # Claude Code via official CLI if installed
    claude_bin = shutil.which("claude")
    if claude_bin:
        proc = subprocess.run(
            [claude_bin, "mcp", "add", "--scope", "user", "--transport", "stdio", "imessage-hub", "--", exe, "mcp"],
            capture_output=True,
            text=True,
            check=False,
        )
        results.append(
            {
                "client": "claude_code",
                "configured": proc.returncode == 0,
                "path": str(Path.home() / ".claude.json"),
                "note": (proc.stdout or proc.stderr or "").strip(),
            }
        )
    else:
        results.append({"client": "claude_code", "configured": False, "reason": "not_detected"})

    # OpenAI Codex CLI via official CLI or TOML merge
    codex_bin = shutil.which("codex")
    codex_cfg = Path.home() / ".codex" / "config.toml"
    if codex_bin:
        proc = subprocess.run(
            [codex_bin, "mcp", "add", "imessage-hub", "--", exe, "mcp"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            results.append({"client": "codex", "configured": True, "path": str(codex_cfg)})
        else:
            try:
                _merge_codex_toml(codex_cfg, exe)
                results.append({"client": "codex", "configured": True, "path": str(codex_cfg)})
            except Exception as exc:
                results.append({"client": "codex", "configured": False, "error": str(exc)})
    elif force_all or codex_cfg.parent.exists():
        try:
            _merge_codex_toml(codex_cfg, exe)
            results.append({"client": "codex", "configured": True, "path": str(codex_cfg)})
        except Exception as exc:
            results.append({"client": "codex", "configured": False, "error": str(exc)})
    else:
        results.append({"client": "codex", "configured": False, "reason": "not_detected"})

    return results


def _verify_gemini_key(api_key: str, model: str) -> tuple[bool, str]:
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        r = httpx.post(
            url,
            headers={"x-goog-api-key": api_key},
            json={
                "contents": [{"role": "user", "parts": [{"text": "Reply with OK"}]}],
                "generationConfig": {"maxOutputTokens": 8},
            },
            timeout=15,
        )
        if r.status_code == 200:
            return True, f"Verified live against {model}"
        return False, f"HTTP {r.status_code}: {r.text[:220]}"
    except Exception as exc:
        return False, str(exc)


def _list_ollama_models() -> list[str]:
    ollama_bin = shutil.which("ollama")
    if not ollama_bin:
        return []
    try:
        proc = subprocess.run([ollama_bin, "list"], capture_output=True, text=True, timeout=5, check=False)
        if proc.returncode != 0:
            return []
        lines = [ln.strip() for ln in proc.stdout.splitlines()[1:] if ln.strip()]
        return [ln.split()[0] for ln in lines if ln.split()]
    except Exception:
        return []


def cmd_init(_args: argparse.Namespace) -> int:
    cfg = load_config()
    ensure_runtime_dirs(cfg)
    svc = HubService(cfg)
    vault_res = sync_markdown_vault(cfg, svc.db)
    print(
        json.dumps(
            {
                "initialized": True,
                "data_dir": str(cfg.paths.data_dir),
                "config_path": str(cfg.paths.config_path),
                "hub_db": str(cfg.paths.hub_db_path),
                "token_path": str(cfg.paths.token_path),
                "vault_synced": vault_res,
            },
            indent=2,
        )
    )
    return 0


def cmd_install_daemon(_args: argparse.Namespace) -> int:
    cfg = load_config()
    ensure_runtime_dirs(cfg)
    plist_path = _launchagent_plist_path()
    plist_path.parent.mkdir(parents=True, exist_ok=True)
    plist_path.write_text(_render_launchagent_plist(cfg.paths.data_dir), encoding="utf-8")

    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LAUNCHAGENT_LABEL}"], capture_output=True, check=False)
    boot = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)], capture_output=True, text=True, check=False)
    subprocess.run(["launchctl", "kickstart", "-k", f"gui/{uid}/{LAUNCHAGENT_LABEL}"], capture_output=True, check=False)

    print(
        json.dumps(
            {
                "installed": boot.returncode == 0,
                "label": LAUNCHAGENT_LABEL,
                "plist_path": str(plist_path),
                "web_inbox_url": f"{cfg.server.base_url}/",
                "logs_dir": str(cfg.paths.log_dir),
                "stderr": (boot.stderr or "").strip(),
            },
            indent=2,
        )
    )
    return 0 if boot.returncode == 0 else 1


def cmd_uninstall_daemon(_args: argparse.Namespace) -> int:
    uid = os.getuid()
    plist_path = _launchagent_plist_path()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LAUNCHAGENT_LABEL}"], capture_output=True, check=False)
    if plist_path.exists():
        plist_path.unlink()
    print(json.dumps({"uninstalled": True, "label": LAUNCHAGENT_LABEL}, indent=2))
    return 0


def cmd_configure_clients(args: argparse.Namespace) -> int:
    cfg = load_config()
    ensure_runtime_dirs(cfg)
    res = configure_detected_clients(force_all=args.all)
    print(json.dumps({"clients": res}, indent=2))
    return 0


def cmd_setup(_args: argparse.Namespace) -> int:
    """Interactive first-time setup wizard for macOS (iMessage) and Android users."""
    cfg = load_config()
    ensure_runtime_dirs(cfg)

    print("\n============================================================")
    print("  iMessage Hub — First-Time Setup (iOS/macOS & Android)")
    print("============================================================\n")
    print(f"Runtime state & secrets (0700): {cfg.paths.data_dir}")
    print(f"Markdown vault:                 {cfg.paths.vault_dir}\n")

    print("0) Choose your messaging phone platform:")
    print("   [1] Apple iMessage / SMS (macOS Messages.app)")
    print("   [2] Android — Google Messages for Web (Recommended: zero phone app, SMS + RCS + GIFs, scan QR once)")
    print("   [3] Android — Termux HTTP Bridge (24/7 local SMS over USB or Wi-Fi/Tailscale)")
    print("   [4] Android — Direct ADB (USB or Wireless Debugging)\n")
    default_plat = "1" if sys.platform == "darwin" else "2"
    plat_choice = input(f"Select [1-4] (default {default_plat}): ").strip() or default_plat
    if plat_choice == "2":
        update_transport_in_config(cfg, backend="android_web")
        print("  Configured transport: android_web (Google Messages for Web)")
        print("  Run `imessage-hub android-pair` next to scan the QR code once.\n")
    elif plat_choice == "3":
        bridge_url = input(
            f"Android bridge URL (default {cfg.transport.android_bridge_url}): "
        ).strip() or cfg.transport.android_bridge_url
        update_transport_in_config(cfg, backend="android_http", android_bridge_url=bridge_url)
        print(f"  Configured transport: android_http ({bridge_url})")
        print(f"  Bridge Bearer token saved at: {cfg.paths.android_bridge_token_path} (0600)")
        print("  Run `imessage-hub android-token` to view the token for `android_bridge/termux_bridge.py`.\n")
    elif plat_choice == "4":
        serial = input("Optional ADB device serial or ip:port (press Enter to auto-detect): ").strip()
        update_transport_in_config(cfg, backend="android_adb", adb_serial=serial)
        print(f"  Configured transport: android_adb (serial={serial or 'auto'})\n")
    else:
        update_transport_in_config(cfg, backend="imessage")
        print("  Configured transport: imessage (macOS Messages.app)\n")

    svc = HubService(cfg)
    sync_markdown_vault(cfg, svc.db)

    print("1) Choose your 24/7 background extraction backend:")
    print("   [1] Gemini API (Recommended — paid tier ~$0.05/mo, private, zero Mac RAM)")
    print("   [2] Local Ollama (100% offline & free on your MacBook)")
    print("   [3] Claude API / Claude CLI")
    print("   [4] Offline Heuristic only (no API key, zero RAM)\n")

    choice = input("Select [1-4] (default 1): ").strip() or "1"

    if choice == "1":
        model = input(f"Gemini model ID (default {DEFAULT_MODELS_BY_BACKEND['gemini']}): ").strip() or DEFAULT_MODELS_BY_BACKEND["gemini"]
        print("\nGet an API key at: https://aistudio.google.com/apikey")
        print("(Link billing for Paid Tier so Google does not train on your private messages.)")
        key = getpass.getpass("Paste GEMINI_API_KEY (hidden; press Enter to skip for now): ").strip()
        if key:
            env_path = save_api_key_to_env(cfg, "GEMINI_API_KEY", key)
            ok, detail = _verify_gemini_key(key, model)
            print(f"  Saved key to {env_path} (0600) — {'OK' if ok else 'Note'}: {detail}")
        update_extractor_in_config(cfg, backend="gemini", model=model)
    elif choice == "2":
        models = _list_ollama_models()
        if models:
            print(f"\nInstalled Ollama models: {', '.join(models)}")
            default_m = models[0]
        else:
            print("\nTip: Install Ollama (https://ollama.com) and run `ollama pull gemma3:4b`.")
            default_m = DEFAULT_MODELS_BY_BACKEND["ollama"]
        model = input(f"Ollama model name (default {default_m}): ").strip() or default_m
        update_extractor_in_config(cfg, backend="ollama", model=model)
    elif choice == "3":
        model = input(f"Claude model ID (default {DEFAULT_MODELS_BY_BACKEND['claude']}): ").strip() or DEFAULT_MODELS_BY_BACKEND["claude"]
        key = getpass.getpass("Paste ANTHROPIC_API_KEY (hidden; press Enter to use `claude` CLI fallback): ").strip()
        if key:
            env_path = save_api_key_to_env(cfg, "ANTHROPIC_API_KEY", key)
            print(f"  Saved key to {env_path} (0600)")
        update_extractor_in_config(cfg, backend="claude", model=model)
    else:
        update_extractor_in_config(cfg, backend="heuristic", model="heuristic")

    print(f"\nConfigured extractor: {cfg.extractor.backend} ({cfg.extractor.model})")

    # Step 2: AI Client MCP Auto-Configuration
    ans_clients = input("\n2) Auto-configure detected AI clients (Antigravity, Claude, Gemini CLI, Cursor, Codex)? [Y/n]: ").strip().lower()
    if ans_clients in {"", "y", "yes"}:
        client_results = configure_detected_clients()
        for r in client_results:
            if r.get("configured"):
                print(f"  [OK] {r['client']}: {r.get('path')}")
            else:
                print(f"  [--] {r['client']}: {r.get('reason') or r.get('error') or 'skipped'}")

    # Step 3: Optional 24/7 macOS LaunchAgent
    if sys.platform == "darwin":
        ans_daemon = input("\n3) Install & start the 24/7 background daemon (macOS LaunchAgent)? [Y/n]: ").strip().lower()
        if ans_daemon in {"", "y", "yes"}:
            cmd_install_daemon(argparse.Namespace())
        else:
            print(f"  Skipped. Start manually anytime with: {_executable_path()} serve")
    else:
        print(f"\n3) Background daemon: run `{_executable_path()} serve` (or add a systemd/Task Scheduler unit).")

    # Step 4: Transport readiness check (Full Disk Access for macOS iMessage, or Android bridge/ADB)
    perms = svc.imessage.check_permissions()
    transport_name = str(perms.get("transport") or "imessage")
    if transport_name == "imessage":
        print("\n4) macOS Full Disk Access check:")
        if perms["chat_db_readable"]:
            print("  [OK] ~/Library/Messages/chat.db is already readable!")
        else:
            print("  Action required (one-time) for 24/7 access:")
            print("  Open: System Settings -> Privacy & Security -> Full Disk Access -> click '+' -> press Cmd+Shift+G")
            print("  Add these exact two binaries:")
            print(f"    1. {perms['resolved_python_bin']}")
            if perms.get("imsg_path"):
                print(f"    2. {perms['imsg_path']}")
            else:
                print("    2. (install imsg first: brew install steipete/tap/imsg)")
            ans_open = input("\n  Open macOS Full Disk Access settings now? [Y/n]: ").strip().lower()
            if ans_open in {"", "y", "yes"}:
                subprocess.run(
                    ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"],
                    check=False,
                )
    else:
        print(f"\n4) Android transport check ({transport_name}):")
        if perms.get("transport_ready"):
            print(f"  [OK] Android transport connected ({perms.get('transport_message')})!")
        else:
            print(f"  [Action needed] {perms.get('transport_message')}")
            print("  See docs/android-setup.md for 2-minute ADB / Termux bridge setup.")

    print("\n============================================================")
    print(f"  Web Approval Inbox: {cfg.server.base_url}/")
    print(f"  Toggle backends:    {_executable_path()} backend gemini|ollama|claude|heuristic")
    print(f"  Diagnostics:        {_executable_path()} doctor")
    print("  Restart Antigravity / Claude / Cursor / Codex / Gemini CLI to load the MCP server.")
    print("============================================================\n")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from imessage_hub.logging_setup import configure_logging

    cfg = load_config()
    if args.port:
        cfg.server.port = args.port
    ensure_runtime_dirs(cfg)
    configure_logging(cfg)
    from imessage_hub.config import harden_runtime_permissions
    harden_runtime_permissions(cfg)
    app = create_app(cfg, enable_watcher=not args.no_watcher)
    print(f"[imessage-hub] Web Approval Inbox: {cfg.server.base_url}/", file=sys.stderr)
    print(f"[imessage-hub] Streamable HTTP MCP: {cfg.server.mcp_url}", file=sys.stderr)
    uvicorn.run(
        app,
        host=cfg.server.host,
        port=cfg.server.port,
        log_level="info",
    )
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    cfg = load_config()
    ensure_runtime_dirs(cfg)
    mcp = build_mcp_server(cfg, prefer_daemon=not args.direct)
    mcp.run(transport="stdio")
    return 0


def cmd_doctor(_args: argparse.Namespace) -> int:
    cfg = load_config()
    ensure_runtime_dirs(cfg)
    svc = HubService(cfg)
    status = svc.get_status()
    print(json.dumps(status, indent=2, default=str))
    for issue in status.get("issues") or []:
        print(f"Issue: {issue}", file=sys.stderr)
    ready = bool(
        status["permissions"].get("transport_ready", status["permissions"].get("chat_db_readable"))
    )
    return 0 if ready else 2


def cmd_drafts(args: argparse.Namespace) -> int:
    cfg = load_config()
    svc = HubService(cfg)
    drafts = svc.db.list_drafts(status=None if args.all else "pending")
    print(json.dumps(drafts, indent=2, default=str))
    return 0


def _approve_via_daemon(cfg: HubConfig, draft_id: int) -> dict[str, Any] | None:
    """Let the daemon send: it has Full Disk Access, the app that runs this command may not.

    Returns None only when the daemon is not running, so nothing can have been sent yet.
    """
    # Longer than the 60s that `imsg send` gets for an attachment.
    secret = read_approval_secret(cfg)
    with httpx.Client(base_url=cfg.server.base_url, trust_env=False, timeout=75) as client:
        try:
            resp = client.post(
                f"/api/local/approve/{draft_id}",
                headers={"X-Approval-Secret": secret},
            )
        except httpx.ConnectError:
            return None
    if resp.status_code == 504:
        raise httpx.ReadTimeout("imsg timed out inside the daemon")
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail") or resp.text
        except ValueError:
            detail = resp.text
        raise RuntimeError(str(detail))
    return resp.json()


def cmd_approve(args: argparse.Namespace) -> int:
    cfg = load_config()
    if not args.yes:
        svc = HubService(cfg)
        draft = svc.db.get_draft(args.draft_id)
        if not draft:
            print(f"Draft #{args.draft_id} not found.", file=sys.stderr)
            return 1
        print(f"Draft #{draft['id']} -> {draft['recipient_name'] or draft['recipient_handle']} ({draft['recipient_handle']})")
        if draft.get("attachment_path"):
            size_str = format_bytes(int(draft.get("attachment_bytes") or 0))
            print(f"Attachment: {draft['attachment_path']} ({draft.get('attachment_mime') or 'file'}, {size_str})")
        print(f"Message: {draft['body'] or '(no text — attachment only)'}\n")
        ans = input("Type 'send' to approve and send this iMessage: ").strip().lower()
        if ans != "send":
            print("Aborted.")
            return 1
    try:
        res = _approve_via_daemon(cfg, args.draft_id)
        if res is None:
            svc = HubService(cfg)
            res = svc.approve_and_send_trusted(args.draft_id, method="cli_approval", actor="user_cli")
    except (httpx.TimeoutException, subprocess.TimeoutExpired):
        print("Messages took too long. Check Messages before sending again.", file=sys.stderr)
        return 1
    except (RuntimeError, httpx.HTTPError) as exc:
        print(f"Send failed: {' '.join(str(exc).split())}", file=sys.stderr)
        return 1
    print(json.dumps(res, indent=2, default=str))
    return 0


def cmd_reject(args: argparse.Namespace) -> int:
    cfg = load_config()
    svc = HubService(cfg)
    res = svc.reject_draft(args.draft_id, actor="user_cli")
    print(json.dumps(res, indent=2, default=str))
    return 0


def cmd_triage_now(args: argparse.Namespace) -> int:
    cfg = load_config()
    svc = HubService(cfg)
    watcher = IMessageWatcher(svc)
    res = watcher.run_catchup_sync(force_last_n=args.last)
    print(json.dumps(res, indent=2, default=str))
    return 0 if res.get("ok") else 1


def cmd_sync_vault(_args: argparse.Namespace) -> int:
    cfg = load_config()
    svc = HubService(cfg)
    res = sync_markdown_vault(cfg, svc.db)
    print(json.dumps(res, indent=2, default=str))
    return 0


def cmd_print_configs(_args: argparse.Namespace) -> int:
    cfg = load_config()
    print(json.dumps(build_client_snippets(cfg.server.port), indent=2))
    return 0


def cmd_allowlist(args: argparse.Namespace) -> int:
    cfg = load_config()
    svc = HubService(cfg)
    if args.action == "list":
        allowed = [p for p in svc.db.list_contact_policies() if p.get("auto_send_allowed")]
        print(json.dumps(allowed, indent=2, default=str))
        return 0
    if not args.contact:
        print("Provide a contact name or handle.", file=sys.stderr)
        return 1
    resolved = svc.resolve_single_recipient(args.contact)
    handle = resolved["handle"] if resolved else args.contact
    name = resolved["name"] if resolved else args.contact
    allow = args.action == "add"
    pol = svc.db.upsert_contact_policy(handle, display_name=name, auto_send_allowed=allow)
    svc.db.log_audit(
        "allowlist_updated",
        f"{'Added' if allow else 'Removed'} {name} ({handle}) auto_send_allowed={allow}",
        actor="user_cli",
    )
    print(json.dumps(pol, indent=2, default=str))
    return 0


def cmd_outbox_secret(_args: argparse.Namespace) -> int:
    cfg = load_config()
    secret = read_outbox_secret(cfg)
    print(secret)
    return 0


def cmd_transport(args: argparse.Namespace) -> int:
    cfg = load_config()
    headless_opt = False if getattr(args, "headed", False) else (True if getattr(args, "headless", False) else None)
    updated = update_transport_in_config(
        cfg,
        backend=args.backend,
        adb_serial=args.adb_serial,
        android_bridge_url=args.bridge_url,
        adb_send_method=args.adb_send_method,
        google_messages_headless=headless_opt,
    )
    restarted = _restart_launchagent_if_loaded() if sys.platform == "darwin" else False
    svc = HubService(cfg)
    ready, detail = svc.imessage.is_ready()
    print(
        json.dumps(
            {
                "ok": True,
                "transport": updated.model_dump(),
                "active_backend": getattr(svc.imessage, "transport_name", updated.backend),
                "ready": ready,
                "detail": detail,
                "config_path": str(cfg.paths.config_path),
                "daemon_restarted": restarted,
            },
            indent=2,
        )
    )
    return 0


def cmd_android_pair(args: argparse.Namespace) -> int:
    from imessage_hub.android_web_transport import pair_google_messages_interactive

    cfg = load_config()
    ensure_runtime_dirs(cfg)
    print(
        "Opening Google Messages for Web...\n"
        "On your Android phone: open Google Messages -> Profile -> Device pairing -> QR code scanner\n"
        "Tip: toggle 'Remember this computer' so future runs stay signed in headlessly.",
        file=sys.stderr,
    )
    res = pair_google_messages_interactive(cfg, timeout_seconds=int(args.timeout))
    if res.get("ok") and not args.no_switch:
        update_transport_in_config(cfg, backend="android_web")
        res["transport_switched"] = "android_web"
        res["daemon_restarted"] = _restart_launchagent_if_loaded() if sys.platform == "darwin" else False
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


def cmd_android_token(args: argparse.Namespace) -> int:
    cfg = load_config()
    if args.set_token:
        raw = getpass.getpass("Paste Android bridge Bearer token (input hidden): ").strip()
        if not raw:
            print("Aborted: empty token.", file=sys.stderr)
            return 1
        path = save_android_bridge_token(cfg, raw)
        print(json.dumps({"ok": True, "saved_to": str(path), "permissions": "0600"}, indent=2))
        return 0
    print(read_android_bridge_token(cfg))
    return 0


def cmd_android_devices(args: argparse.Namespace) -> int:
    from imessage_hub.android_transport import list_adb_devices

    cfg = load_config()
    adb = shutil.which(cfg.transport.adb_bin) or shutil.which("adb")
    if not adb:
        print(json.dumps({"ok": False, "error": "adb not found in PATH", "devices": []}, indent=2))
        return 1
    devices = list_adb_devices(adb)
    forwarded = False
    forward_err = ""
    if args.forward:
        cmd = [adb]
        if cfg.transport.adb_serial:
            cmd.extend(["-s", cfg.transport.adb_serial])
        cmd.extend(["forward", f"tcp:{args.port}", f"tcp:{args.port}"])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
        forwarded = proc.returncode == 0
        if not forwarded:
            forward_err = (proc.stderr or proc.stdout or "").strip()
    print(
        json.dumps(
            {
                "ok": True,
                "adb_path": adb,
                "devices": devices,
                "forwarded": forwarded,
                "forward_port": args.port if args.forward else None,
                "forward_error": forward_err or None,
            },
            indent=2,
        )
    )
    return 0


def cmd_backend(args: argparse.Namespace) -> int:
    cfg = load_config()
    prev_backend = cfg.extractor.backend
    prev_model = cfg.extractor.model
    backend, model = update_extractor_in_config(cfg, backend=args.provider, model=args.model)

    if prev_backend == "ollama" and backend != "ollama":
        if ollama_bin := shutil.which("ollama"):
            subprocess.run([ollama_bin, "stop", prev_model], capture_output=True, timeout=8, check=False)

    restarted = _restart_launchagent_if_loaded()
    print(
        json.dumps(
            {
                "ok": True,
                "backend": backend,
                "model": model,
                "config_path": str(cfg.paths.config_path),
                "daemon_restarted": restarted,
            },
            indent=2,
        )
    )
    return 0


def cmd_set_key(args: argparse.Namespace) -> int:
    cfg = load_config()
    env_var = "GEMINI_API_KEY" if args.provider == "gemini" else "ANTHROPIC_API_KEY"
    secret = getpass.getpass(f"Paste your {env_var} (input hidden): ").strip()
    if not secret:
        print("Aborted: empty key.", file=sys.stderr)
        return 1

    env_path = save_api_key_to_env(cfg, env_var, secret)
    verified = False
    verify_detail = ""
    chosen_model = args.model or DEFAULT_MODELS_BY_BACKEND[args.provider]

    if args.provider == "gemini":
        verified, verify_detail = _verify_gemini_key(secret, chosen_model)

    backend, model = update_extractor_in_config(cfg, backend=args.provider, model=chosen_model)
    restarted = _restart_launchagent_if_loaded()
    print(
        json.dumps(
            {
                "saved_to": str(env_path),
                "permissions": "0600",
                "env_var": env_var,
                "backend": backend,
                "model": model,
                "verified": verified,
                "verify_detail": verify_detail,
                "daemon_restarted": restarted,
            },
            indent=2,
        )
    )
    return 0


def cmd_chat(args: argparse.Namespace) -> int:
    from imessage_hub.ai_bridge import interactive_chat_loop

    return interactive_chat_loop(
        provider=args.provider,
        model=args.model,
        base_url=args.base_url,
        all_tools=bool(args.all_tools),
        one_shot_prompt=args.prompt,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="imessage-hub",
        description="24/7 local macOS iMessage MCP server, memory hub, and prompt-injection-hardened approval gateway",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("setup", help="Interactive first-time setup wizard (API key or Ollama, AI clients, LaunchAgent, FDA)").set_defaults(func=cmd_setup)
    sub.add_parser("init", help="Non-interactive init of ~/.imessage-hub/, config.toml, and 0600 tokens").set_defaults(func=cmd_init)

    p_cfg = sub.add_parser("configure-clients", help="Register imessage-hub MCP in Antigravity, Claude Desktop, Claude Code, and Gemini CLI")
    p_cfg.add_argument("--all", action="store_true", help="Write configs even for clients not currently detected")
    p_cfg.set_defaults(func=cmd_configure_clients)

    sub.add_parser("install-daemon", help="Install and start the 24/7 macOS LaunchAgent (com.imessage-hub.daemon)").set_defaults(func=cmd_install_daemon)
    sub.add_parser("uninstall-daemon", help="Stop and remove the macOS LaunchAgent").set_defaults(func=cmd_uninstall_daemon)

    p_serve = sub.add_parser("serve", help="Run the 24/7 daemon (Web Approval Inbox + Streamable HTTP MCP + Watcher)")
    p_serve.add_argument("--port", type=int, default=None, help="Override loopback port (default 8765)")
    p_serve.add_argument("--no-watcher", action="store_true", help="Disable background iMessage watcher")
    p_serve.set_defaults(func=cmd_serve)

    p_mcp = sub.add_parser("mcp", help="Run Stdio MCP server (auto-proxies to local daemon if running)")
    p_mcp.add_argument("--direct", action="store_true", help="Bypass daemon proxy and query local SQLite directly")
    p_mcp.set_defaults(func=cmd_mcp)

    sub.add_parser("doctor", help="Check Full Disk Access, Contacts, imsg, remindctl, and queue status").set_defaults(func=cmd_doctor)

    p_drafts = sub.add_parser("drafts", help="List outbound drafts")
    p_drafts.add_argument("--all", action="store_true", help="Include sent/rejected drafts")
    p_drafts.set_defaults(func=cmd_drafts)

    p_approve = sub.add_parser("approve", help="Approve and send a pending draft from your own terminal")
    p_approve.add_argument("draft_id", type=int)
    p_approve.add_argument("--yes", action="store_true", help="Skip interactive confirmation prompt")
    p_approve.set_defaults(func=cmd_approve)

    p_reject = sub.add_parser("reject", help="Discard a pending draft")
    p_reject.add_argument("draft_id", type=int)
    p_reject.set_defaults(func=cmd_reject)

    p_triage = sub.add_parser("triage-now", help="Run a manual catch-up triage pass on new (or last N) messages")
    p_triage.add_argument("--last", type=int, default=None, help="Re-triage the last N message ROWIDs")
    p_triage.set_defaults(func=cmd_triage_now)

    sub.add_parser("sync-vault", help="Regenerate Markdown contact dossiers, events agenda, and daily digest").set_defaults(func=cmd_sync_vault)
    sub.add_parser("print-client-configs", help="Print MCP config snippets for Antigravity, Claude Desktop, Claude Code, and Gemini CLI").set_defaults(func=cmd_print_configs)

    p_allow = sub.add_parser("allowlist", help="Manage trusted contacts allowed for hands-free phone auto-send")
    p_allow.add_argument("action", choices=["list", "add", "remove"])
    p_allow.add_argument("contact", nargs="?", default=None, help="Contact name, phone, or email")
    p_allow.set_defaults(func=cmd_allowlist)

    sub.add_parser("outbox-secret", help="Print local HMAC-SHA256 secret for Google Apps Script (Gemini iOS/Android bridge)").set_defaults(func=cmd_outbox_secret)

    p_trans = sub.add_parser(
        "transport",
        help="Switch messaging transport between imessage, android_web (Google Messages QR), android_http (Termux bridge), android_adb, or auto",
    )
    p_trans.add_argument("backend", choices=["imessage", "android_web", "android_adb", "android_http", "auto"])
    p_trans.add_argument("--adb-serial", default=None, help="Optional ADB device serial or ip:port")
    p_trans.add_argument("--bridge-url", default=None, help="Android HTTP bridge URL (default http://127.0.0.1:8766)")
    p_trans.add_argument("--adb-send-method", choices=["auto", "isms", "termux_adb"], default=None)
    p_trans.add_argument("--headed", action="store_true", help="Keep Google Messages Chromium window visible")
    p_trans.add_argument("--headless", action="store_true", help="Run Google Messages Chromium headlessly (default)")
    p_trans.set_defaults(func=cmd_transport)

    p_apair = sub.add_parser(
        "android-pair",
        help="Pair your Android phone via Google Messages for Web QR code (no phone app/proxy required)",
    )
    p_apair.add_argument("--timeout", type=int, default=180, help="Seconds to wait for QR scan (default 180)")
    p_apair.add_argument("--no-switch", action="store_true", help="Do not automatically switch transport to android_web")
    p_apair.set_defaults(func=cmd_android_pair)

    p_atoken = sub.add_parser(
        "android-token",
        help="Print or save the 0600 Bearer token for the Android HTTP companion bridge",
    )
    p_atoken.add_argument("--set", dest="set_token", action="store_true", help="Prompt to save a custom token")
    p_atoken.set_defaults(func=cmd_android_token)

    p_adev = sub.add_parser(
        "android-devices",
        help="List connected ADB Android devices and optionally set up USB port forwarding",
    )
    p_adev.add_argument("--forward", action="store_true", help="Run `adb forward tcp:<port> tcp:<port>` for termux_bridge.py")
    p_adev.add_argument("--port", type=int, default=8766, help="Bridge port to forward (default 8766)")
    p_adev.set_defaults(func=cmd_android_devices)

    p_backend = sub.add_parser("backend", help="Quickly toggle background extractor between gemini, ollama, claude, or heuristic")
    p_backend.add_argument("provider", choices=["gemini", "ollama", "claude", "heuristic"])
    p_backend.add_argument("--model", default=None, help="Optional model ID override")
    p_backend.set_defaults(func=cmd_backend)

    p_key = sub.add_parser("set-key", help="Securely store GEMINI_API_KEY or ANTHROPIC_API_KEY in ~/.imessage-hub/.env (0600)")
    p_key.add_argument("provider", choices=["gemini", "claude"])
    p_key.add_argument("--model", default=None, help="Optional model ID (default: gemini-3.1-flash-lite for gemini)")
    p_key.set_defaults(func=cmd_set_key)

    p_chat = sub.add_parser(
        "chat",
        help="Chat with your iMessage Hub using local Ollama, LM Studio, or any OpenAI-compatible AI",
    )
    p_chat.add_argument("--provider", choices=["ollama", "lmstudio", "openai"], default="ollama")
    p_chat.add_argument("--model", default=None, help="Model ID (default: qwen3:8b for Ollama)")
    p_chat.add_argument("--base-url", default=None, help="Custom OpenAI-compatible base URL (e.g. OpenRouter, vLLM)")
    p_chat.add_argument("--all-tools", action="store_true", help="Expose all 40 tools instead of the core 18-tool set")
    p_chat.add_argument("-p", "--prompt", default=None, help="Run a single non-interactive prompt and exit")
    p_chat.set_defaults(func=cmd_chat)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
