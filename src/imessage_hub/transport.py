"""Pluggable MessagingTransport protocol and factory (macOS iMessage + Android ADB/HTTP)."""

from __future__ import annotations

import sys
from typing import Any, Protocol, runtime_checkable

from imessage_hub.config import HubConfig
from imessage_hub.contacts import ContactsResolver


@runtime_checkable
class MessagingTransport(Protocol):
    """Unified messaging backend contract enforced across iOS/macOS iMessage and Android."""

    transport_name: str
    supports_live_watch: bool
    contacts: ContactsResolver

    def is_ready(self) -> tuple[bool, str]: ...

    def can_read_chat_db(self) -> tuple[bool, str]: ...

    def check_permissions(self) -> dict[str, Any]: ...

    def get_latest_rowid(self) -> int: ...

    def list_chats(self, limit: int = 25, query: str = "") -> list[dict[str, Any]]: ...

    def resolve_chat_id(self, chat_id: int | None = None, contact: str | None = None) -> int | None: ...

    def read_chat(
        self,
        *,
        chat_id: int | None = None,
        contact: str | None = None,
        limit: int = 30,
        include_reactions: bool = False,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]: ...

    def search_messages(
        self,
        *,
        query: str,
        contact: str | None = None,
        direction: str = "all",
        limit: int = 30,
        scan_window: int = 4000,
    ) -> list[dict[str, Any]]: ...

    def get_messages_since_rowid(self, since_rowid: int, limit: int = 100) -> list[dict[str, Any]]: ...

    def list_unread_messages(self, limit: int = 50) -> list[dict[str, Any]]: ...

    def get_sent_messages_for_voice(
        self,
        *,
        limit: int = 3000,
        contact: str | None = None,
    ) -> list[dict[str, Any]]: ...

    def fetch_contacts(self) -> list[tuple[str, str]]: ...

    def send_message_now(
        self,
        *,
        recipient_handle: str,
        body: str = "",
        attachment_path: str | None = None,
        chat_id: int | None = None,
        service: str = "auto",
    ) -> dict[str, Any]: ...


def resolve_transport_backend(cfg: HubConfig) -> str:
    """Resolve `auto` transport to a concrete backend based on OS and available setup."""
    backend = (cfg.transport.backend or "imessage").strip().lower()
    if backend != "auto":
        return backend
    if sys.platform == "darwin" and cfg.paths.chat_db_path.exists():
        return "imessage"
    # Prefer Google Messages for Web if already paired locally
    if cfg.paths.google_messages_profile_dir.exists() and any(cfg.paths.google_messages_profile_dir.iterdir()):
        return "android_web"
    # Next prefer Android HTTP companion if explicitly pointed to a non-default URL, else ADB
    bridge_url = (cfg.transport.android_bridge_url or "").strip()
    if bridge_url and bridge_url != "http://127.0.0.1:8766":
        return "android_http"
    return "android_adb"


def create_transport(cfg: HubConfig, contacts: ContactsResolver) -> MessagingTransport:
    """Instantiate the configured messaging transport (iMessage, Android Web, ADB, or HTTP)."""
    backend = resolve_transport_backend(cfg)
    if backend == "imessage":
        from imessage_hub.imessage_client import IMessageClient

        return IMessageClient(cfg, contacts)
    if backend == "android_web":
        from imessage_hub.android_web_transport import GoogleMessagesWebTransport

        return GoogleMessagesWebTransport(cfg, contacts)
    if backend == "android_adb":
        from imessage_hub.android_transport import AndroidAdbTransport

        return AndroidAdbTransport(cfg, contacts)
    if backend == "android_http":
        from imessage_hub.android_transport import AndroidHttpTransport

        return AndroidHttpTransport(cfg, contacts)
    raise ValueError(
        f"Unsupported transport backend {backend!r}. "
        "Expected one of: 'imessage', 'android_web', 'android_adb', 'android_http', 'auto'."
    )
