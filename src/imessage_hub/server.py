"""Unified 24/7 Local Daemon: Streamable HTTP MCP (`/mcp`) + Approval Web Inbox (`/`) + Watcher."""

from __future__ import annotations

import asyncio
import hmac
import secrets
import shutil
import subprocess
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel

from imessage_hub.config import (
    HubConfig,
    ensure_runtime_dirs,
    harden_runtime_permissions,
    load_config,
    load_local_env,
    read_approval_secret,
    read_bearer_token,
    update_extractor_in_config,
)
from imessage_hub.logging_setup import configure_logging
from imessage_hub.integrations import build_google_calendar_url
from imessage_hub.mcp_server import MCP_SECURITY_INSTRUCTIONS, build_mcp_server, execute_rpc_action
from imessage_hub.security import validate_attachment_path
from imessage_hub.services import HubService
from imessage_hub.vault import sync_markdown_vault
from imessage_hub.watcher import IMessageWatcher
from imessage_hub.web_ui import render_dashboard_html


class RpcRequest(BaseModel):
    action: str
    params: dict[str, Any] = {}


class EditDraftBody(BaseModel):
    body: str


class SyncStagedBody(BaseModel):
    destination: str | None = None


class ReviewMemoryBody(BaseModel):
    action: str
    edited_content: str | None = None


class AddMemoryBody(BaseModel):
    content: str
    title: str = ""
    contact_handle: str = ""
    category: str = "fact"


class SwitchExtractorBody(BaseModel):
    backend: Literal["heuristic", "ollama", "gemini", "claude"]
    model: str | None = None


class VoiceIngestBody(BaseModel):
    text: str
    source_name: str = "social"


def _unload_ollama_model_best_effort(model_name: str) -> None:
    ollama_bin = shutil.which("ollama")
    if not ollama_bin or not model_name:
        return
    try:
        subprocess.run([ollama_bin, "stop", model_name], capture_output=True, timeout=8, check=False)
    except Exception:
        pass


def create_app(cfg: HubConfig | None = None, *, enable_watcher: bool = True) -> FastAPI:
    resolved_cfg = cfg or load_config()
    ensure_runtime_dirs(resolved_cfg)
    bearer_token = read_bearer_token(resolved_cfg)
    approval_secret = read_approval_secret(resolved_cfg)
    csrf_token = secrets.token_urlsafe(32)

    service = HubService(resolved_cfg)
    service.expire_stale_drafts()
    harden_runtime_permissions(resolved_cfg)
    configure_logging(resolved_cfg)
    watcher = IMessageWatcher(service)
    mcp_server = build_mcp_server(resolved_cfg, direct_service=service, prefer_daemon=False)
    mcp_asgi = mcp_server.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        host=resolved_cfg.server.host,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        async with mcp_server.session_manager.run():
            if enable_watcher and resolved_cfg.watcher.enabled:
                watcher.start()
            try:
                yield
            finally:
                await watcher.stop()

    app = FastAPI(title="iMessage Hub Local Daemon", version="0.3.0", lifespan=lifespan)

    allowed_hosts = {
        f"127.0.0.1:{resolved_cfg.server.port}",
        f"localhost:{resolved_cfg.server.port}",
        "127.0.0.1",
        "localhost",
        "[::1]",
        f"[::1]:{resolved_cfg.server.port}",
        "testserver",  # FastAPI TestClient
    }
    allowed_origins = {
        f"http://127.0.0.1:{resolved_cfg.server.port}",
        f"http://localhost:{resolved_cfg.server.port}",
        "http://testserver",
    }

    @app.middleware("http")
    async def security_boundary_middleware(request: Request, call_next):
        # 1. Block DNS rebinding via Host header check
        host = (request.headers.get("host") or "").lower()
        if host not in allowed_hosts:
            return JSONResponse({"error": "Forbidden host"}, status_code=403)
        client_host = (request.client.host if request.client else "") or ""
        if client_host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
            return JSONResponse({"error": "Loopback clients only"}, status_code=403)

        path = request.url.path

        # 2. Require Bearer token on /mcp, /api/rpc, and /api/tools
        if path.startswith("/mcp") or path in {"/api/rpc", "/api/tools"}:
            auth = request.headers.get("authorization") or ""
            expected = f"Bearer {bearer_token}"
            if not hmac.compare_digest(auth, expected):
                return JSONResponse(
                    {"error": "Unauthorized: valid local Bearer token required."},
                    status_code=401,
                )

        # 3. Protect Web Inbox endpoints. CSRF is issued only after unlock with the approval secret.
        if path.startswith("/ui/api/"):
            supplied_csrf = request.headers.get("x-csrf-token") or ""
            supplied_secret = request.headers.get("x-approval-secret") or ""
            csrf_ok = bool(supplied_csrf) and hmac.compare_digest(supplied_csrf, csrf_token)
            secret_ok = bool(supplied_secret) and hmac.compare_digest(supplied_secret, approval_secret)
            if not (csrf_ok or secret_ok):
                return JSONResponse({"error": "Unlock the inbox or present the local approval secret"}, status_code=403)
            if request.method in {"POST", "PUT", "DELETE", "PATCH"}:
                origin = request.headers.get("origin")
                if origin and origin not in allowed_origins:
                    return JSONResponse({"error": "Cross-origin request blocked"}, status_code=403)

        return await call_next(request)

    # ------------------------------------------------------------------
    # Health & Authenticated RPC (used by thin Stdio MCP proxy & CLI)
    # ------------------------------------------------------------------
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        status = await asyncio.to_thread(service.get_status)
        perms = status.get("permissions", {})
        transport_ready = bool(perms.get("transport_ready", perms.get("chat_db_readable")))
        return {
            "ok": True,
            "service": "imessage-hub",
            "version": "0.3.0",
            "transport": perms.get("transport", "imessage"),
            "transport_ready": transport_ready,
            "chat_db_readable": bool(perms.get("chat_db_readable")),
        }

    @app.get("/api/tools")
    async def api_tools(format: Literal["openai", "anthropic", "raw"] = "openai") -> dict[str, Any]:
        """Return all hub tools in OpenAI/Ollama, Anthropic, or raw MCP format for any AI client."""
        raw_tools = await mcp_server.list_tools()
        formatted: list[dict[str, Any]] = []
        for tool in raw_tools:
            schema = tool.input_schema or {"type": "object", "properties": {}}
            desc = tool.description or ""
            if format == "openai":
                formatted.append(
                    {
                        "type": "function",
                        "function": {
                            "name": tool.name,
                            "description": desc,
                            "parameters": schema,
                        },
                    }
                )
            elif format == "anthropic":
                formatted.append(
                    {
                        "name": tool.name,
                        "description": desc,
                        "input_schema": schema,
                    }
                )
            else:
                formatted.append(
                    {
                        "name": tool.name,
                        "description": desc,
                        "input_schema": schema,
                    }
                )
        return {
            "ok": True,
            "format": format,
            "count": len(formatted),
            "system_prompt": MCP_SECURITY_INSTRUCTIONS,
            "rpc_endpoint": f"{resolved_cfg.server.base_url}/api/rpc",
            "tools": formatted,
        }

    @app.post("/api/rpc")
    async def api_rpc(req: RpcRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(execute_rpc_action, service, req.action, req.params)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # Local Approval Web Inbox (Trusted human click surface)
    # ------------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    async def dashboard() -> HTMLResponse:
        html_doc = render_dashboard_html(port=resolved_cfg.server.port)
        return HTMLResponse(
            content=html_doc,
            headers={
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": (
                    "default-src 'self' 'unsafe-inline'; "
                    "img-src 'self' blob: data:; "
                    "media-src 'self' blob:; "
                    "frame-ancestors 'none';"
                ),
            },
        )

    @app.post("/ui/unlock")
    async def ui_unlock(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        supplied = str((payload or {}).get("secret") or "")
        if not supplied or not hmac.compare_digest(supplied, approval_secret):
            return JSONResponse({"error": "Invalid approval secret"}, status_code=403)
        return JSONResponse({"ok": True, "csrf_token": csrf_token})

    @app.post("/api/local/approve/{draft_id}")
    async def local_approve(draft_id: int, request: Request) -> dict[str, Any]:
        supplied = request.headers.get("x-approval-secret") or ""
        if not supplied or not hmac.compare_digest(supplied, approval_secret):
            raise HTTPException(status_code=403, detail="Local approval secret required")
        try:
            return await asyncio.to_thread(
                service.approve_and_send_trusted,
                draft_id,
                method="cli_approval",
                actor="user_cli",
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(
                status_code=504, detail="Messages took too long. Check Messages before sending again."
            ) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/ui/api/status")
    async def ui_status() -> dict[str, Any]:
        load_local_env(resolved_cfg, override=True)
        return await asyncio.to_thread(service.get_status)

    @app.post("/ui/api/extractor")
    async def ui_switch_extractor(req: SwitchExtractorBody) -> dict[str, Any]:
        prev_backend = resolved_cfg.extractor.backend
        prev_model = resolved_cfg.extractor.model
        backend, model = update_extractor_in_config(
            resolved_cfg,
            backend=req.backend,
            model=req.model,
        )
        load_local_env(resolved_cfg, override=True)
        if prev_backend == "ollama" and backend != "ollama":
            await asyncio.to_thread(_unload_ollama_model_best_effort, prev_model)
        service.db.log_audit(
            "extractor_switched",
            f"Switched background extractor to {backend} ({model})",
            actor="user_web_ui",
        )
        return {"ok": True, "backend": backend, "model": model}

    @app.get("/ui/api/drafts")
    async def ui_drafts() -> dict[str, Any]:
        return {"drafts": service.db.list_drafts(limit=60)}

    @app.post("/ui/api/drafts/{draft_id}/edit")
    async def ui_edit_draft(draft_id: int, req: EditDraftBody) -> dict[str, Any]:
        try:
            return service.update_draft(draft_id, body=req.body)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/ui/api/drafts/{draft_id}/attachment")
    async def ui_draft_attachment(draft_id: int) -> FileResponse:
        draft = service.db.get_draft(draft_id)
        if not draft or not (draft.get("attachment_path") or "").strip():
            raise HTTPException(status_code=404, detail=f"No attachment on draft #{draft_id}")
        try:
            validated = validate_attachment_path(draft["attachment_path"])
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if validated.sha256 != (draft.get("attachment_sha256") or ""):
            raise HTTPException(status_code=409, detail="Attachment changed on disk since draft was created")
        return FileResponse(
            path=str(validated.path),
            media_type=validated.mime_type,
            filename=validated.filename,
        )

    @app.post("/ui/api/drafts/{draft_id}/approve")
    async def ui_approve_draft(draft_id: int, via: Literal["web", "cli"] = "web") -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                service.approve_and_send_trusted,
                draft_id,
                method="cli_approval" if via == "cli" else "web_inbox_click",
                actor="user_cli" if via == "cli" else "user_web_ui",
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except subprocess.TimeoutExpired as exc:
            # Not a plain failure: the message may have gone out.
            raise HTTPException(
                status_code=504, detail="Messages took too long. Check Messages before sending again."
            ) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/ui/api/drafts/{draft_id}/reject")
    async def ui_reject_draft(draft_id: int) -> dict[str, Any]:
        try:
            return service.reject_draft(draft_id, actor="user_web_ui")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/ui/api/staged")
    async def ui_staged() -> dict[str, Any]:
        items = service.db.list_staged_items(limit=80)
        for item in items:
            if item.get("kind") == "calendar_event":
                item["google_calendar_url"] = build_google_calendar_url(item)
        return {"items": items}

    @app.post("/ui/api/staged/{item_id}/sync")
    async def ui_sync_staged(item_id: int, req: SyncStagedBody) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                service.execute_staged_sync,
                item_id,
                destination_override=req.destination,
                via_trusted_ui=True,
                actor="user_web_ui",
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/ui/api/staged/{item_id}/dismiss")
    async def ui_dismiss_staged(item_id: int) -> dict[str, Any]:
        updated = service.db.update_staged_item(item_id, status="dismissed")
        if not updated:
            raise HTTPException(status_code=404, detail=f"Staged item #{item_id} not found")
        sync_markdown_vault(resolved_cfg, service.db)
        return updated

    @app.get("/ui/api/memories")
    async def ui_memories() -> dict[str, Any]:
        return {"memories": service.db.search_memories(limit=100)}

    @app.post("/ui/api/memories/add")
    async def ui_add_memory(req: AddMemoryBody) -> dict[str, Any]:
        return await asyncio.to_thread(
            service.save_memory,
            content=req.content,
            title=req.title,
            contact_handle=req.contact_handle,
            category=req.category,
            provenance="user_direct",
        )

    @app.post("/ui/api/memories/{memory_id}/review")
    async def ui_review_memory(memory_id: int, req: ReviewMemoryBody) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                service.review_memory,
                memory_id,
                action=req.action,
                edited_content=req.edited_content,
                actor="user_web_ui",
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/ui/api/triage")
    async def ui_triage() -> dict[str, Any]:
        return {"events": service.db.list_triage_events(limit=60)}

    @app.post("/ui/api/triage-now")
    async def ui_triage_now() -> dict[str, Any]:
        return await asyncio.to_thread(watcher.run_catchup_sync)

    @app.post("/ui/api/vault-sync")
    async def ui_vault_sync() -> dict[str, Any]:
        return await asyncio.to_thread(sync_markdown_vault, resolved_cfg, service.db)

    @app.get("/ui/api/audit")
    async def ui_audit() -> dict[str, Any]:
        return {"logs": service.db.list_audit_logs(limit=80)}

    @app.get("/ui/api/voice")
    async def ui_voice() -> dict[str, Any]:
        return await asyncio.to_thread(service.voice.get_profile)

    @app.post("/ui/api/voice/rebuild")
    async def ui_voice_rebuild() -> dict[str, Any]:
        return await asyncio.to_thread(service.voice.build_profile)

    @app.post("/ui/api/voice/ingest")
    async def ui_voice_ingest(req: VoiceIngestBody) -> dict[str, Any]:
        return await asyncio.to_thread(
            service.voice.ingest_social,
            text=req.text,
            source_name=req.source_name,
            rebuild_profile=True,
        )

    # Mount Streamable HTTP MCP app under /mcp
    app.mount("/mcp", mcp_asgi)

    # Expose internals for unit/integration testing
    app.state.hub_service = service
    app.state.csrf_token = csrf_token
    app.state.bearer_token = bearer_token
    app.state.approval_secret = approval_secret
    return app
