"""macOS Apple Contacts resolver with handle normalization and local alias overrides."""

from __future__ import annotations

import re
import sqlite3
import time
import unicodedata
from pathlib import Path
from typing import Callable

from imessage_hub.db import HubDB

_NON_DIGIT_RE = re.compile(r"\D+")


def normalize_handle(handle: str) -> str:
    """Normalize phone numbers to last 10 digits (or full digits if short) and emails to lowercase."""
    h = (handle or "").strip().replace("\u00a0", " ").replace("\u200b", "")
    if not h:
        return ""
    if "@" in h:
        return h.lower()
    digits = _NON_DIGIT_RE.sub("", h)
    if len(digits) >= 10:
        return digits[-10:]
    return digits or h.lower()


def fold_name(name: str) -> str:
    """Lowercase without accents, so "chu" finds "Chú"."""
    decomposed = unicodedata.normalize("NFD", name.lower().replace("đ", "d"))
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())


class ContactsResolver:
    """Resolves raw phone/email handles to display names via Apple Contacts, Android, and local policies."""

    def __init__(
        self,
        db: HubDB | None = None,
        cache_ttl_seconds: int = 300,
        external_provider: Callable[[], list[tuple[str, str]]] | None = None,
        use_apple_contacts: bool = True,
    ) -> None:
        self.db = db
        self.cache_ttl_seconds = cache_ttl_seconds
        self._external_provider = external_provider
        self._use_apple_contacts = use_apple_contacts
        self._cache: dict[str, str] = {}
        self._book: dict[tuple[str, str], str] = {}
        self._last_loaded: float = 0.0
        self._addressbook_accessible: bool = False

    def set_external_provider(
        self,
        provider: Callable[[], list[tuple[str, str]]] | None,
        *,
        exclusive: bool = False,
    ) -> None:
        """Attach an external contacts provider (e.g., Android ADB or HTTP bridge) and reset cache."""
        self._external_provider = provider
        if exclusive:
            self._use_apple_contacts = False
        self._last_loaded = 0.0

    def _discover_addressbook_dbs(self) -> list[Path]:
        base = Path.home() / "Library" / "Application Support" / "AddressBook"
        if not base.exists():
            return []
        candidates: list[Path] = []
        root_db = base / "AddressBook-v22.abcddb"
        if root_db.exists():
            candidates.append(root_db)
        sources_dir = base / "Sources"
        if sources_dir.exists():
            try:
                for p in sources_dir.glob("*/AddressBook-v22.abcddb"):
                    candidates.append(p)
            except PermissionError:
                pass
        return candidates

    def refresh(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and self._cache and (now - self._last_loaded) < self.cache_ttl_seconds:
            return

        mapping: dict[str, str] = {}
        book: dict[tuple[str, str], str] = {}
        accessible = False

        for db_path in (self._discover_addressbook_dbs() if self._use_apple_contacts else []):
            try:
                conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
                accessible = True
                try:
                    # Phone numbers
                    for row in conn.execute(
                        """
                        SELECT r.ZFIRSTNAME, r.ZLASTNAME, r.ZORGANIZATION, r.ZNICKNAME, p.ZFULLNUMBER
                        FROM ZABCDRECORD r
                        JOIN ZABCDPHONENUMBER p ON p.ZOWNER = r.Z_PK
                        WHERE p.ZFULLNUMBER IS NOT NULL
                        """
                    ):
                        name = self._format_name(*row[:4])
                        norm = normalize_handle(str(row[4]))
                        if name and norm:
                            mapping.setdefault(norm, name)
                            book.setdefault((name, norm), str(row[4]).strip())

                    # Email addresses
                    for row in conn.execute(
                        """
                        SELECT r.ZFIRSTNAME, r.ZLASTNAME, r.ZORGANIZATION, r.ZNICKNAME, e.ZADDRESSNORMALIZED
                        FROM ZABCDRECORD r
                        JOIN ZABCDEMAILADDRESS e ON e.ZOWNER = r.Z_PK
                        WHERE e.ZADDRESSNORMALIZED IS NOT NULL
                        """
                    ):
                        name = self._format_name(*row[:4])
                        norm = normalize_handle(str(row[4]))
                        if name and norm:
                            mapping.setdefault(norm, name)
                            book.setdefault((name, norm), str(row[4]).strip())
                finally:
                    conn.close()
            except Exception:
                continue

        # Merge contacts from external transport (e.g. Android ADB or Termux/HTTP bridge)
        if self._external_provider is not None:
            try:
                ext_pairs = self._external_provider() or []
                if ext_pairs:
                    accessible = True
                for raw_name, raw_handle in ext_pairs:
                    name = (raw_name or "").strip()
                    handle = (raw_handle or "").strip()
                    norm = normalize_handle(handle)
                    if name and norm:
                        mapping.setdefault(norm, name)
                        book.setdefault((name, norm), handle)
            except Exception:
                pass

        # Local contact_policies overrides always win
        if self.db is not None:
            for policy in self.db.list_contact_policies():
                norm = normalize_handle(policy["handle"])
                preferred = (policy.get("alias") or policy.get("display_name") or "").strip()
                if norm and preferred:
                    mapping[norm] = preferred

        self._cache = mapping
        self._book = book
        self._addressbook_accessible = accessible
        self._last_loaded = now

    @staticmethod
    def _format_name(
        first: str | None,
        last: str | None,
        org: str | None,
        nickname: str | None,
    ) -> str:
        full = " ".join(part.strip() for part in (first or "", last or "") if part and part.strip())
        if full:
            return full
        if nickname and nickname.strip():
            return nickname.strip()
        if org and org.strip():
            return org.strip()
        return ""

    @property
    def addressbook_accessible(self) -> bool:
        self.refresh()
        return self._addressbook_accessible

    def resolve(self, handle: str | None) -> str:
        """Return display name if known, else the original handle."""
        if not handle:
            return "Unknown"
        self.refresh()
        norm = normalize_handle(handle)
        return self._cache.get(norm, handle)

    def find_handles_by_name(self, query: str) -> list[tuple[str, str]]:
        """Find (normalized_handle, display_name) pairs matching a contact name query."""
        q = query.strip().lower()
        if not q:
            return []
        self.refresh()
        return [(h, name) for h, name in self._cache.items() if q in name.lower()]

    def search(self, query: str, limit: int = 10) -> list[dict[str, object]]:
        """Contacts whose name has every word of the query, with handles as saved (country code kept)."""
        want = fold_name(query)
        if not want:
            return []
        self.refresh()
        found: dict[str, list[str]] = {}
        for (name, _norm), raw in self._book.items():
            if set(want.split()) <= set(fold_name(name).split()):
                found.setdefault(name, []).append(raw)
        exact = {n: h for n, h in found.items() if fold_name(n) == want}
        return [{"name": n, "handles": h} for n, h in (exact or found).items()][:limit]

    def list_saved_contacts(self) -> list[dict[str, object]]:
        """All saved contacts with every raw handle, for strict auto-send matching."""
        self.refresh()
        grouped: dict[str, list[str]] = {}
        for (name, _norm), raw in self._book.items():
            grouped.setdefault(name, [])
            if raw not in grouped[name]:
                grouped[name].append(raw)
        if self.db is not None:
            for policy in self.db.list_contact_policies():
                name = (policy.get("display_name") or "").strip()
                handle = str(policy.get("handle") or "").strip()
                alias = (policy.get("alias") or "").strip()
                if name and handle:
                    grouped.setdefault(name, [])
                    if handle not in grouped[name]:
                        grouped[name].append(handle)
        return [
            {"name": name, "handles": handles, "alias": ""}
            for name, handles in grouped.items()
        ]
