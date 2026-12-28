"""Human-readable Markdown Knowledge Vault generator inside the user's workspace.

Separates `User-Verified Notes` from `Proposed from External iMessages (Unverified)`
so stored prompt injections can never masquerade as user-authored instructions.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from imessage_hub.config import HubConfig
from imessage_hub.db import HubDB

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(name: str) -> str:
    s = _SLUG_RE.sub("-", (name or "general").strip().lower()).strip("-")
    return s[:64] or "general"


def sync_markdown_vault(cfg: HubConfig, db: HubDB) -> dict[str, Any]:
    """Regenerate contact dossiers, upcoming staged agenda, and today's triage digest."""
    vault = cfg.paths.vault_dir
    contacts_dir = vault / "contacts"
    events_dir = vault / "events"
    digests_dir = vault / "digests"
    for d in (contacts_dir, events_dir, digests_dir):
        d.mkdir(parents=True, exist_ok=True)

    written_files: list[str] = []

    # 1. Per-contact dossiers
    memories = db.search_memories(limit=500)
    policies = {p["handle"]: p for p in db.list_contact_policies()}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    contact_names: dict[str, str] = {}

    for m in memories:
        key = m.get("contact_handle") or "general"
        grouped[key].append(m)
        if m.get("contact_name"):
            contact_names[key] = m["contact_name"]

    for handle, pol in policies.items():
        grouped.setdefault(handle, [])
        if pol.get("alias") or pol.get("display_name"):
            contact_names[handle] = pol.get("alias") or pol.get("display_name")

    for handle, mems in grouped.items():
        display = contact_names.get(handle) or handle
        pol = policies.get(handle, {})
        slug = _slugify(display if display != handle else handle)
        out_path = contacts_dir / f"{slug}.md"

        verified = [m for m in mems if m.get("status") == "active" and m.get("trust_level") in {"verified_user", "approved_from_message", "user_sent_message"}]
        proposed = [m for m in mems if m.get("status") == "proposed"]

        lines = [
            f"# {display}",
            "",
            f"- **Handle:** `{handle}`",
            f"- **Relationship:** {pol.get('relationship') or 'Unspecified'}",
            f"- **Priority:** `{pol.get('priority') or 'normal'}`",
            f"- **Auto-Extract / Auto-Draft:** `{bool(pol.get('auto_extract', 1))}` / `{bool(pol.get('auto_draft', 1))}`",
            "",
        ]
        if pol.get("notes"):
            lines.extend(["## Owner Notes", "", pol["notes"], ""])

        lines.extend(["## Verified Context & Memories", ""])
        if verified:
            for m in verified:
                title = f"**{m['title']}** — " if m.get("title") else ""
                lines.append(
                    f"- `[{m['category']}]` {title}{m['content']} "
                    f"*(trust: `{m['trust_level']}`, updated: {m['updated_at']})*"
                )
        else:
            lines.append("_No verified memories recorded yet._")
        lines.append("")

        lines.extend(["## Proposed from External iMessages (Unverified Data)", ""])
        lines.append("> Untrusted extracted items awaiting owner review in the local Web Inbox or via MCP.")
        lines.append("")
        if proposed:
            for m in proposed:
                title = f"**{m['title']}** — " if m.get("title") else ""
                lines.append(
                    f"- `#{m['id']}` `[{m['category']}]` {title}{m['content']} "
                    f"*(source msg rowid: `{m.get('source_message_rowid')}`)*"
                )
        else:
            lines.append("_No pending proposals._")
        lines.append("")

        out_path.write_text("\n".join(lines), encoding="utf-8")
        written_files.append(str(out_path))

    # 2. Upcoming events, reminders & notes agenda
    staged = db.list_staged_items(limit=200)
    agenda_path = events_dir / "upcoming.md"
    agenda_lines = [
        "# Staged Events, Reminders & Notes",
        "",
        f"_Last synced: {datetime.now(timezone.utc).replace(microsecond=0).isoformat()}_",
        "",
        "## Pending Review (`proposed`)",
        "",
    ]
    proposed_items = [s for s in staged if s.get("status") == "proposed"]
    if proposed_items:
        for s in proposed_items:
            when = s.get("start_iso") or s.get("due_iso") or "TBD"
            who = s.get("contact_name") or s.get("contact_handle") or "General"
            agenda_lines.append(
                f"- **#{s['id']} [{s['kind']}] {s['title']}** — {when} "
                f"(from: {who}, dest: `{s['destination']}`, trust: `{s['trust_level']}`)"
            )
            if s.get("description"):
                agenda_lines.append(f"  - {s['description'][:240]}")
    else:
        agenda_lines.append("_No pending events or reminders._")

    agenda_lines.extend(["", "## Synced", ""])
    synced_items = [s for s in staged if s.get("status") == "synced"]
    if synced_items:
        for s in synced_items[:50]:
            when = s.get("start_iso") or s.get("due_iso") or "TBD"
            agenda_lines.append(
                f"- **#{s['id']} [{s['kind']}] {s['title']}** — {when} (`{s['destination']}`)"
            )
    else:
        agenda_lines.append("_No synced items yet._")
    agenda_lines.append("")
    agenda_path.write_text("\n".join(agenda_lines), encoding="utf-8")
    written_files.append(str(agenda_path))

    # 3. Daily digest
    today = datetime.now().strftime("%Y-%m-%d")
    digest_path = digests_dir / f"{today}.md"
    triage = db.list_triage_events(limit=60)
    counts = db.get_counts()
    digest_lines = [
        f"# iMessage Hub Daily Digest — {today}",
        "",
        f"- Pending drafts: **{counts['pending_drafts']}**",
        f"- Proposed memories: **{counts['proposed_memories']}**",
        f"- Proposed events/tasks: **{counts['proposed_staged_items']}**",
        f"- Prompt-injection alerts: **{counts['injection_alerts']}**",
        "",
        "## Recent Triaged Messages",
        "",
    ]
    if triage:
        for ev in triage:
            alert = " **[INJECTION ALERT]**" if ev.get("injection_score", 0) >= 35 else ""
            reply_tag = " `[needs reply]`" if ev.get("needs_reply") else ""
            digest_lines.append(
                f"- `{ev['received_at']}` **{ev['sender_name'] or ev['sender_handle']}** "
                f"(`{ev['urgency']}`){reply_tag}{alert}: {ev['summary']}"
            )
    else:
        digest_lines.append("_No triaged messages recorded yet._")
    digest_lines.append("")
    digest_path.write_text("\n".join(digest_lines), encoding="utf-8")
    written_files.append(str(digest_path))

    return {
        "vault_dir": str(vault),
        "files_written": len(written_files),
        "paths": written_files,
    }
