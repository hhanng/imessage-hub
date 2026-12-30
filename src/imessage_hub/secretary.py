"""Secretary helpers: unread triage, thread summaries, and casual Vietnamese reply cues.

These functions never send messages. They only classify and summarize text that
HubService already loaded from chat.db.
"""

from __future__ import annotations

import re
from typing import Any

_QUESTION_RE = re.compile(
    r"\?|"
    r"\b(can you|could you|are you|do you|will you|let me know|lmk|thoughts|"
    r"what time|where are|confirm|you free|free tonight)\b|"
    r"\b(không|khong|ko|khum|hông|hong|được không|duoc khong|dc khong|dc ko|"
    r"rảnh không|ranh khong|đi không|di khong|nhớ|nho|alo|ê|ê+|ơi)\b",
    re.IGNORECASE,
)
_URGENT_RE = re.compile(
    r"\b(urgent|asap|emergency|911|right now|call me|locked out|hospital|stuck|"
    r"gấp|gap|khẩn|khan|cấp cứu|cap cuu|gọi liền|goi lien|ngay đi|ngay di)\b",
    re.IGNORECASE,
)
_CASUAL_VIET_HINTS = (
    "Match casual Vietnamese texting when the thread is Vietnamese or Vietglish: "
    "short lines, lowercase is fine, particles like nha/nhe/á/đi/luôn, "
    "and pronouns that match this contact (mày/tao, anh/em, bạn/tui). "
    "Do not switch to formal written Vietnamese unless this contact already texts that way."
)


def looks_like_needs_reply(text: str) -> bool:
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    return bool(_QUESTION_RE.search(cleaned) or _URGENT_RE.search(cleaned))


def urgency_for_text(text: str) -> str:
    if _URGENT_RE.search(text or ""):
        return "urgent"
    if looks_like_needs_reply(text):
        return "high"
    return "normal"


def summarize_messages(messages: list[dict[str, Any]], *, display_name: str = "") -> dict[str, Any]:
    """Build a compact extractive summary from already-sanitized thread messages."""
    if not messages:
        return {
            "summary": f"No recent messages{f' with {display_name}' if display_name else ''}.",
            "needs_reply": False,
            "open_questions": [],
            "last_from_me": None,
            "message_count": 0,
            "style_hint": _CASUAL_VIET_HINTS,
        }

    inbound = [m for m in messages if not m.get("is_from_me")]
    outbound = [m for m in messages if m.get("is_from_me")]
    last = messages[-1]
    last_from_me = bool(last.get("is_from_me"))
    open_questions: list[str] = []
    for msg in inbound[-8:]:
        text = str(msg.get("text") or "").strip()
        if looks_like_needs_reply(text):
            open_questions.append(text[:180])

    needs_reply = (not last_from_me) and (
        looks_like_needs_reply(str(last.get("text") or "")) or bool(open_questions)
    )
    bullets: list[str] = []
    for msg in messages[-8:]:
        who = "You" if msg.get("is_from_me") else (msg.get("sender_name") or display_name or "Them")
        text = str(msg.get("text") or "").strip() or "(attachment)"
        bullets.append(f"{who}: {text[:160]}")

    last_preview = str(last.get("text") or "").strip()[:160]
    if needs_reply:
        headline = (
            f"{display_name or 'This chat'} is waiting on a reply. Last message: {last_preview}"
        )
    elif last_from_me:
        headline = f"You sent the last message{f' to {display_name}' if display_name else ''}."
    else:
        headline = f"Latest from {display_name or 'them'}: {last_preview}"

    return {
        "summary": headline,
        "bullets": bullets,
        "needs_reply": needs_reply,
        "open_questions": open_questions[-5:],
        "last_from_me": last_from_me,
        "inbound_count": len(inbound),
        "outbound_count": len(outbound),
        "message_count": len(messages),
        "style_hint": _CASUAL_VIET_HINTS,
    }
