"""Strict recipient certainty checks for owner-commanded auto-send.

Auto-send is allowed only when the target is unambiguous: one person or one
named group, with a verified handle that is either already in chat history or
saved on that contact. Partial names, nicknames, and multi-handle guesses
return candidates instead of sending.
"""

from __future__ import annotations

from typing import Any

from imessage_hub.contacts import fold_name, normalize_handle


def looks_like_handle(query: str) -> bool:
    q = (query or "").strip()
    return "@" in q or sum(ch.isdigit() for ch in q) >= 7


def format_handle(handle: str) -> str:
    raw = (handle or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if raw.startswith("+") and len(digits) == 11 and digits.startswith("1"):
        return f"+1 {digits[1:4]}-{digits[4:7]}-{digits[7:]}"
    if len(digits) == 10 and "@" not in raw:
        return f"+1 {digits[0:3]}-{digits[3:6]}-{digits[6:]}"
    return raw


def read_back(name: str, handle: str, body: str) -> str:
    preview = (body or "").strip() or "(attachment)"
    return f"{name} ({format_handle(handle)}): {preview}"


def _candidate(name: str, handle: str, *, reason: str, chat_id: int | None = None, is_group: bool = False) -> dict[str, Any]:
    return {
        "name": name,
        "handle": handle,
        "display_handle": format_handle(handle),
        "chat_id": chat_id,
        "is_group": is_group,
        "reason": reason,
    }


def resolve_certain_recipient(
    query: str,
    *,
    chats: list[dict[str, Any]],
    saved_contacts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return a certain recipient or candidates the client must confirm."""
    q = (query or "").strip()
    if not q:
        return {"certain": False, "reason": "empty_query", "candidates": []}

    groups = [c for c in chats if c.get("is_group")]
    exact_groups = [
        c for c in groups if fold_name(str(c.get("display_name") or "")) == fold_name(q) and str(c.get("display_name") or "").strip()
    ]
    if exact_groups:
        if len(exact_groups) == 1:
            g = exact_groups[0]
            handle = str(g.get("chat_identifier") or "")
            name = str(g.get("display_name") or handle)
            return {
                "certain": True,
                "is_group": True,
                "name": name,
                "handle": handle,
                "chat_id": g.get("chat_id"),
                "service": str(g.get("service") or "auto").lower(),
                "candidates": [],
            }
        return {
            "certain": False,
            "reason": "multiple_groups",
            "candidates": [
                _candidate(
                    str(g.get("display_name") or g.get("chat_identifier") or ""),
                    str(g.get("chat_identifier") or ""),
                    reason="multiple_groups",
                    chat_id=g.get("chat_id"),
                    is_group=True,
                )
                for g in exact_groups
            ],
        }

    partial_groups = [
        c
        for c in groups
        if fold_name(q) and fold_name(q) in fold_name(str(c.get("display_name") or ""))
    ]
    if partial_groups and not looks_like_handle(q):
        return {
            "certain": False,
            "reason": "partial_group_name",
            "candidates": [
                _candidate(
                    str(g.get("display_name") or ""),
                    str(g.get("chat_identifier") or ""),
                    reason="partial_group_name",
                    chat_id=g.get("chat_id"),
                    is_group=True,
                )
                for g in partial_groups
            ],
        }

    one_to_one = [c for c in chats if not c.get("is_group")]

    def chat_for_handle(handle: str) -> dict[str, Any] | None:
        target = normalize_handle(handle)
        if not target:
            return None
        matches = [
            c
            for c in one_to_one
            if normalize_handle(str(c.get("chat_identifier") or "")) == target
            or any(normalize_handle(str(p.get("handle") or "")) == target for p in (c.get("participants") or []))
        ]
        return matches[0] if len(matches) == 1 else None

    def saved_for_handle(handle: str) -> dict[str, Any] | None:
        target = normalize_handle(handle)
        hits = []
        for contact in saved_contacts:
            for raw in contact.get("handles") or []:
                if normalize_handle(str(raw)) == target:
                    hits.append(contact)
                    break
        return hits[0] if len(hits) == 1 else None

    if looks_like_handle(q):
        chat = chat_for_handle(q)
        saved = saved_for_handle(q)
        if chat and int(chat.get("message_count") or 0) > 0:
            handle = str(chat.get("chat_identifier") or q)
            name = str(chat.get("display_name") or (saved or {}).get("name") or handle)
            return {
                "certain": True,
                "is_group": False,
                "name": name,
                "handle": handle,
                "chat_id": chat.get("chat_id"),
                "service": str(chat.get("service") or "auto").lower(),
                "candidates": [],
            }
        if saved:
            handles = [str(h) for h in (saved.get("handles") or [])]
            chosen = next((h for h in handles if normalize_handle(h) == normalize_handle(q)), q)
            chat = chat_for_handle(chosen)
            return {
                "certain": True,
                "is_group": False,
                "name": str(saved.get("name") or chosen),
                "handle": chosen,
                "chat_id": chat.get("chat_id") if chat else None,
                "service": str((chat or {}).get("service") or "auto").lower(),
                "candidates": [],
            }
        return {
            "certain": False,
            "reason": "unverified_handle",
            "candidates": [
                _candidate(q, q, reason="never_messaged_and_not_saved"),
            ],
        }

    exact_contacts = [c for c in saved_contacts if fold_name(str(c.get("name") or "")) == fold_name(q)]
    partial_contacts = [
        c
        for c in saved_contacts
        if c not in exact_contacts
        and fold_name(q)
        and (
            fold_name(q) in fold_name(str(c.get("name") or "")).split()
            or fold_name(q) in fold_name(str(c.get("name") or ""))
            or fold_name(q) == fold_name(str(c.get("alias") or ""))
        )
    ]
    exact_chats = [
        c
        for c in one_to_one
        if fold_name(str(c.get("display_name") or "")) == fold_name(q) and int(c.get("message_count") or 0) > 0
    ]

    if len(exact_contacts) > 1:
        candidates = []
        for contact in exact_contacts:
            for handle in contact.get("handles") or [""]:
                candidates.append(_candidate(str(contact.get("name") or ""), str(handle), reason="multiple_contacts"))
        return {"certain": False, "reason": "multiple_contacts", "candidates": candidates}

    if len(exact_contacts) == 1:
        contact = exact_contacts[0]
        handles = [str(h) for h in (contact.get("handles") or []) if str(h).strip()]
        recent = []
        for handle in handles:
            chat = chat_for_handle(handle)
            if chat and int(chat.get("message_count") or 0) > 0:
                recent.append((handle, chat))
        if len(handles) == 1:
            handle = handles[0]
            chat = chat_for_handle(handle)
            return {
                "certain": True,
                "is_group": False,
                "name": str(contact.get("name") or handle),
                "handle": handle,
                "chat_id": chat.get("chat_id") if chat else None,
                "service": str((chat or {}).get("service") or "auto").lower(),
                "candidates": [],
            }
        if len(recent) == 1:
            handle, chat = recent[0]
            return {
                "certain": True,
                "is_group": False,
                "name": str(contact.get("name") or handle),
                "handle": str(chat.get("chat_identifier") or handle),
                "chat_id": chat.get("chat_id"),
                "service": str(chat.get("service") or "auto").lower(),
                "candidates": [],
            }
        return {
            "certain": False,
            "reason": "multiple_handles",
            "candidates": [
                _candidate(str(contact.get("name") or ""), handle, reason="multiple_handles")
                for handle in handles
            ],
        }

    if len(exact_chats) == 1 and not saved_contacts:
        chat = exact_chats[0]
        handle = str(chat.get("chat_identifier") or "")
        return {
            "certain": True,
            "is_group": False,
            "name": str(chat.get("display_name") or handle),
            "handle": handle,
            "chat_id": chat.get("chat_id"),
            "service": str(chat.get("service") or "auto").lower(),
            "candidates": [],
        }

    candidates = []
    for contact in partial_contacts or exact_contacts:
        for handle in contact.get("handles") or [""]:
            candidates.append(
                _candidate(str(contact.get("name") or ""), str(handle), reason="partial_or_nickname")
            )
    if not candidates:
        for chat in one_to_one:
            name = str(chat.get("display_name") or "")
            if fold_name(q) and fold_name(q) in fold_name(name):
                candidates.append(
                    _candidate(
                        name,
                        str(chat.get("chat_identifier") or ""),
                        reason="partial_chat_name",
                        chat_id=chat.get("chat_id"),
                    )
                )
    return {
        "certain": False,
        "reason": "partial_or_nickname" if candidates else "no_match",
        "candidates": candidates,
    }
