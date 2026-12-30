"""Personal texting & social media voice profiler ("Voice Twin") for iMessage Hub.

Scans the user's sent iMessages (`is_from_me = 1`) and optional social media exports
(Instagram/Facebook JSON with Meta UTF-8 mojibake repair, X/Twitter tweets.js,
Threads/Discord/CSV/TXT/MD/JSONL, or pasted text) to build a compact, LLM-ready
texting voice fingerprint + per-contact register examples.
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

from imessage_hub.config import HubConfig
from imessage_hub.imessage_client import IMessageClient, extract_message_text

VIET_DIACRITIC_RE = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ"
    r"ÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ]"
)
VIET_NO_DIACRITIC_WORDS = {
    "tao", "may", "ko", "khong", "k", "dc", "duoc", "nha", "nhe", "nhaa",
    "ua", "oi", "troi", "vcl", "vl", "dm", "vkl", "oke", "okie", "okela",
    "di", "ve", "roi", "r", "chua", "biet", "lam", "gi", "sao", "vay",
    "thoi", "thi", "cung", "nhung", "ma", "la", "cua", "cho", "voi",
    "anh", "em", "chi", "ba", "me", "ban", "minh", "tui", "nguoi",
}
EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F6FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA70-\U0001FAFF"
    "\u2600-\u27BF"
    "]+"
)
URL_RE = re.compile(r"https?://\S+")
SENSITIVE_PATTERNS = [
    re.compile(r"\b\d{4}[\s\-]?\d{4}[\s\-]?\d{4}[\s\-]?\d{4}\b"),
    re.compile(r"\b(otp|code|verification|mã|password|pass|pin|ssn)\b.*\b\d{4,8}\b", re.I),
    re.compile(r"\b(sk-|ghp_|AIza)[A-Za-z0-9_\-]{12,}\b"),
]
STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "you", "your", "have", "from",
    "are", "was", "were", "will", "just", "about", "what", "when", "where",
    "they", "them", "their", "there", "been", "not", "but", "all", "can",
    "one", "out", "get", "got", "how", "who", "its", "it's", "i'm", "im",
    "to", "of", "in", "on", "at", "is", "it", "be", "as", "or", "if", "so",
    "me", "my", "we", "he", "she", "do", "no", "up", "by", "an", "a", "i",
}


@dataclass
class VoiceSample:
    text: str
    source: str
    timestamp: float = 0.0
    recipient: str = ""


def is_sensitive(text: str) -> bool:
    return any(pat.search(text) for pat in SENSITIVE_PATTERNS)


def clean_sample_text(text: str) -> str:
    t = text.replace("\ufffc", "").replace("\ufffd", "").strip()
    if not t:
        return ""
    if re.match(r'^(Liked|Loved|Disliked|Laughed at|Emphasized|Questioned) [“"].+[”"]$', t):
        return ""
    if is_sensitive(t):
        return ""
    return t


def _fix_meta_mojibake(text: str) -> str:
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def _extract_texts_from_json(data: Any) -> list[str]:
    texts: list[str] = []
    if isinstance(data, list):
        for item in data:
            texts.extend(_extract_texts_from_json(item))
    elif isinstance(data, dict):
        if "tweet" in data and isinstance(data["tweet"], dict):
            ft = data["tweet"].get("full_text") or data["tweet"].get("text")
            if isinstance(ft, str) and not ft.startswith("RT @"):
                texts.append(ft)
                return texts
        for key in ("full_text", "text", "content", "caption", "title", "message", "value"):
            val = data.get(key)
            if isinstance(val, str) and len(val.strip()) > 1:
                texts.append(_fix_meta_mojibake(val))
        for key in ("messages", "posts", "comments", "media", "data", "items", "entries"):
            val = data.get(key)
            if isinstance(val, (list, dict)):
                texts.extend(_extract_texts_from_json(val))
    return texts


def load_social_samples(
    social_dir: Path,
    extra_paths: list[str | Path] | None = None,
) -> list[VoiceSample]:
    targets: list[Path] = []
    if social_dir.exists():
        for p in sorted(social_dir.rglob("*")):
            if p.is_file() and not p.name.startswith("."):
                targets.append(p)

    for raw in extra_paths or []:
        p = Path(raw).expanduser()
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and not child.name.startswith("."):
                    targets.append(child)
        elif p.is_file():
            targets.append(p)

    seen: set[Path] = set()
    unique_targets: list[Path] = []
    for p in targets:
        rp = p.resolve()
        if rp not in seen:
            seen.add(rp)
            unique_targets.append(rp)

    samples: list[VoiceSample] = []
    for path in unique_targets:
        suffix = path.suffix.lower()
        source = f"social:{path.stem}"
        try:
            if suffix in {".txt", ".md"}:
                for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    cleaned = clean_sample_text(line)
                    if cleaned and not cleaned.startswith("#"):
                        samples.append(VoiceSample(text=cleaned, source=source))
            elif suffix == ".jsonl":
                for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if not line.strip():
                        continue
                    for txt in _extract_texts_from_json(json.loads(line)):
                        cleaned = clean_sample_text(txt)
                        if cleaned:
                            samples.append(VoiceSample(text=cleaned, source=source))
            elif suffix in {".json", ".js"}:
                raw_text = path.read_text(encoding="utf-8", errors="ignore").strip()
                if suffix == ".js" and "=" in raw_text[:120]:
                    raw_text = raw_text.split("=", 1)[1].strip().rstrip(";")
                for txt in _extract_texts_from_json(json.loads(raw_text)):
                    cleaned = clean_sample_text(txt)
                    if cleaned:
                        samples.append(VoiceSample(text=cleaned, source=source))
            elif suffix == ".csv":
                with path.open("r", encoding="utf-8", errors="ignore") as f:
                    for row in csv.DictReader(f):
                        for key in ("text", "content", "message", "caption", "body", "tweet"):
                            if key in row and row[key]:
                                cleaned = clean_sample_text(row[key])
                                if cleaned:
                                    samples.append(VoiceSample(text=cleaned, source=source))
                                break
        except Exception:
            continue

    return samples


def classify_language(text: str) -> str:
    stripped = URL_RE.sub("", text).strip()
    if not stripped:
        return "other"
    has_viet_diacritic = bool(VIET_DIACRITIC_RE.search(stripped))
    words = re.findall(r"[A-Za-zÀ-ỹ']+", stripped.lower())
    if not words:
        return "other"
    viet_hits = sum(
        1 for w in words if w in VIET_NO_DIACRITIC_WORDS or VIET_DIACRITIC_RE.search(w)
    )
    eng_hits = sum(
        1 for w in words if re.fullmatch(r"[a-z']+", w) and w not in VIET_NO_DIACRITIC_WORDS
    )
    if has_viet_diacritic or viet_hits >= max(1, len(words) * 0.25):
        if eng_hits >= max(2, len(words) * 0.35):
            return "vietglish"
        return "vietnamese"
    return "english"


def _select_representative_examples(texts: list[str], max_examples: int = 30) -> list[str]:
    seen: set[str] = set()
    short_b: list[str] = []
    med_b: list[str] = []
    long_b: list[str] = []
    for t in reversed(texts):
        if URL_RE.fullmatch(t.strip()):
            continue
        norm = t.lower().strip()
        if norm in seen or len(norm) < 2:
            continue
        seen.add(norm)
        wc = len(t.split())
        if 2 <= wc <= 6 and len(short_b) < 12:
            short_b.append(t)
        elif 7 <= wc <= 18 and len(med_b) < 12:
            med_b.append(t)
        elif 19 <= wc <= 45 and len(long_b) < 6:
            long_b.append(t)
        if len(short_b) + len(med_b) + len(long_b) >= max_examples:
            break
    return (short_b + med_b + long_b)[:max_examples]


def analyze_samples(samples: list[VoiceSample]) -> dict[str, Any]:
    if not samples:
        raise ValueError("No text samples available to analyze.")

    texts = [s.text for s in samples]
    source_counts = Counter(s.source for s in samples)
    lang_counts = Counter(classify_language(t) for t in texts)
    word_counts = [len(t.split()) for t in texts]
    char_counts = [len(t) for t in texts]

    alpha_starts = [t for t in texts if t and t[0].isalpha()]
    lowercase_start_pct = (
        round(100 * sum(1 for t in alpha_starts if t[0].islower()) / len(alpha_starts), 1)
        if alpha_starts
        else 0.0
    )
    all_caps_pct = round(
        100 * sum(1 for t in texts if len(t) >= 4 and t.isupper()) / len(texts), 1
    )
    ends_period_pct = round(
        100 * sum(1 for t in texts if t.endswith(".") and not t.endswith("..")) / len(texts), 1
    )
    uses_ellipsis_pct = round(100 * sum(1 for t in texts if "..." in t) / len(texts), 1)
    uses_exclamation_pct = round(100 * sum(1 for t in texts if "!" in t) / len(texts), 1)
    uses_question_pct = round(100 * sum(1 for t in texts if "?" in t) / len(texts), 1)
    multi_punct_pct = round(
        100 * sum(1 for t in texts if re.search(r"[?!]{2,}", t)) / len(texts), 1
    )

    emoji_counter: Counter[str] = Counter()
    msgs_with_emoji = 0
    for t in texts:
        found = EMOJI_RE.findall(t)
        if found:
            msgs_with_emoji += 1
            for chunk in found:
                for ch in chunk:
                    emoji_counter[ch] += 1
    emoji_rate_pct = round(100 * msgs_with_emoji / len(texts), 1)

    word_counter: Counter[str] = Counter()
    bigram_counter: Counter[str] = Counter()
    for t in texts:
        clean_t = URL_RE.sub("", t).lower()
        tokens = re.findall(r"[a-zà-ỹ0-9']+", clean_t)
        for tok in tokens:
            if len(tok) >= 2 and tok not in STOPWORDS and not tok.isdigit():
                word_counter[tok] += 1
        for a, b in zip(tokens, tokens[1:]):
            if (a not in STOPWORDS or b not in STOPWORDS) and not a.isdigit() and not b.isdigit():
                bigram_counter[f"{a} {b}"] += 1

    imsg_timed = [s for s in samples if s.source == "imessage" and s.timestamp > 0]
    imsg_timed.sort(key=lambda s: (s.recipient, s.timestamp))
    burst_sizes: list[int] = []
    if imsg_timed:
        cur = 1
        for prev, curr in zip(imsg_timed, imsg_timed[1:]):
            if curr.recipient == prev.recipient and 0 <= (curr.timestamp - prev.timestamp) <= 25:
                cur += 1
            else:
                burst_sizes.append(cur)
                cur = 1
        burst_sizes.append(cur)
    multi_burst_pct = (
        round(100 * sum(1 for b in burst_sizes if b >= 2) / len(burst_sizes), 1)
        if burst_sizes
        else 0.0
    )
    avg_burst_size = round(sum(burst_sizes) / len(burst_sizes), 2) if burst_sizes else 1.0

    total = len(texts)
    return {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "total_samples": total,
        "sources": dict(source_counts),
        "language_mix_pct": {
            lang: round(100 * cnt / total, 1) for lang, cnt in lang_counts.most_common()
        },
        "length": {
            "avg_words": round(sum(word_counts) / total, 1),
            "median_words": median(word_counts),
            "avg_chars": round(sum(char_counts) / total, 1),
            "short_msg_pct": round(100 * sum(1 for w in word_counts if w <= 5) / total, 1),
            "long_msg_pct": round(100 * sum(1 for w in word_counts if w >= 20) / total, 1),
        },
        "burst_texting": {
            "multi_message_burst_pct": multi_burst_pct,
            "avg_messages_per_burst": avg_burst_size,
        },
        "formatting": {
            "lowercase_start_pct": lowercase_start_pct,
            "all_caps_pct": all_caps_pct,
            "ends_with_period_pct": ends_period_pct,
            "uses_ellipsis_pct": uses_ellipsis_pct,
            "uses_exclamation_pct": uses_exclamation_pct,
            "uses_question_pct": uses_question_pct,
            "multi_punctuation_pct": multi_punct_pct,
        },
        "emojis": {
            "messages_with_emoji_pct": emoji_rate_pct,
            "top_emojis": [e for e, _ in emoji_counter.most_common(12)],
        },
        "vocabulary": {
            "top_words": [w for w, _ in word_counter.most_common(35)],
            "top_phrases": [p for p, c in bigram_counter.most_common(25) if c >= 2],
        },
        "sample_messages": _select_representative_examples(texts, max_examples=30),
    }


def render_voice_guide(profile: dict[str, Any]) -> str:
    lang = profile["language_mix_pct"]
    length = profile["length"]
    fmt = profile["formatting"]
    burst = profile["burst_texting"]
    emojis = profile["emojis"]
    vocab = profile["vocabulary"]

    lines = [
        "# Personal Voice Twin Profile",
        "",
        f"- **Generated:** {profile['generated_at']}",
        f"- **Samples analyzed:** {profile['total_samples']} ({', '.join(f'{k}: {v}' for k, v in profile['sources'].items())})",
        "",
        "## Core Texting Fingerprint",
        "- **Language mix:** " + ", ".join(f"{k} {v}%" for k, v in lang.items()),
        f"- **Length:** avg {length['avg_words']} words (median {length['median_words']}); {length['short_msg_pct']}% short (<=5 words), {length['long_msg_pct']}% long (20+ words).",
        f"- **Burst texting:** {burst['multi_message_burst_pct']}% of replies are split into multiple rapid texts (avg {burst['avg_messages_per_burst']} msgs/burst).",
        f"- **Capitalization:** starts lowercase {fmt['lowercase_start_pct']}%; ALL CAPS {fmt['all_caps_pct']}%.",
        f"- **Punctuation:** ends with period {fmt['ends_with_period_pct']}%; ellipsis `...` {fmt['uses_ellipsis_pct']}%; `!` {fmt['uses_exclamation_pct']}%; `?` {fmt['uses_question_pct']}%; repeated `??/!!` {fmt['multi_punctuation_pct']}%.",
        f"- **Emojis:** used in {emojis['messages_with_emoji_pct']}% of messages. Top: {' '.join(emojis['top_emojis']) or '(rarely used)'}",
        f"- **Signature words:** {', '.join(vocab['top_words'][:25])}",
        f"- **Common phrases:** {', '.join(vocab['top_phrases'][:15])}",
        "",
        "## Real Examples of How I Text",
    ]
    for ex in profile.get("sample_messages", []):
        lines.append(f"- {ex}")
    lines.append("")
    return "\n".join(lines)


class VoiceTwinService:
    """Builds, persists, and queries the user's texting voice profile."""

    def __init__(self, cfg: HubConfig, imessage: IMessageClient) -> None:
        self.cfg = cfg
        self.imessage = imessage

    def _fetch_sent_imessages(
        self,
        *,
        limit: int = 3000,
        contact: str | None = None,
    ) -> list[VoiceSample]:
        conn = self.imessage._connect_ro()
        try:
            clauses = ["m.is_from_me = 1", "COALESCE(m.associated_message_type, 0) = 0"]
            params: list[Any] = []
            if contact:
                like = f"%{contact.strip()}%"
                clauses.append("(h.id LIKE ? OR c.chat_identifier LIKE ? OR c.display_name LIKE ?)")
                params.extend([like, like, like])
            sql = f"""
            SELECT
                m.text,
                m.attributedBody,
                m.date,
                COALESCE(c.chat_identifier, h.id, '') AS recipient
            FROM message m
            LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
            LEFT JOIN chat c ON c.ROWID = cmj.chat_id
            LEFT JOIN handle h ON h.ROWID = m.handle_id
            WHERE {' AND '.join(clauses)}
            ORDER BY m.date DESC
            LIMIT ?
            """
            rows = conn.execute(sql, [*params, limit * 2]).fetchall()
        finally:
            conn.close()

        samples: list[VoiceSample] = []
        for r in rows:
            raw_text = extract_message_text(r["text"], r["attributedBody"])
            cleaned = clean_sample_text(raw_text)
            if not cleaned:
                continue
            raw_ts = float(r["date"] or 0)
            sec = raw_ts / 1_000_000_000.0 if abs(raw_ts) > 1e12 else raw_ts
            unix_ts = sec + 978307200.0 if raw_ts else 0.0
            samples.append(
                VoiceSample(
                    text=cleaned,
                    source="imessage",
                    timestamp=unix_ts,
                    recipient=str(r["recipient"] or ""),
                )
            )
            if len(samples) >= limit:
                break
        samples.reverse()
        return samples

    def build_profile(
        self,
        *,
        max_imessages: int = 3000,
        social_paths: list[str] | None = None,
        include_imessage: bool = True,
    ) -> dict[str, Any]:
        samples: list[VoiceSample] = []
        warnings: list[str] = []

        if include_imessage:
            try:
                samples.extend(self._fetch_sent_imessages(limit=max_imessages))
            except Exception as exc:
                warnings.append(f"iMessage chat.db unavailable: {exc}")

        self.cfg.paths.social_dir.mkdir(parents=True, exist_ok=True)
        samples.extend(load_social_samples(self.cfg.paths.social_dir, extra_paths=social_paths))

        if not samples:
            return {
                "ok": False,
                "error": (
                    "No messages found to build voice profile. Grant Full Disk Access for chat.db "
                    f"or drop social exports into {self.cfg.paths.social_dir}."
                ),
                "warnings": warnings,
            }

        profile = analyze_samples(samples)
        if warnings:
            profile["warnings"] = warnings

        guide = render_voice_guide(profile)
        self.cfg.paths.data_dir.mkdir(parents=True, exist_ok=True)
        self.cfg.paths.vault_dir.mkdir(parents=True, exist_ok=True)
        self.cfg.paths.voice_profile_path.write_text(
            json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self.cfg.paths.voice_guide_path.write_text(guide, encoding="utf-8")

        return {
            "ok": True,
            "profile_path": str(self.cfg.paths.voice_profile_path),
            "guide_path": str(self.cfg.paths.voice_guide_path),
            "total_samples": profile["total_samples"],
            "sources": profile["sources"],
            "warnings": warnings,
            "profile": profile,
            "voice_guide": guide,
        }

    def load_profile(self) -> dict[str, Any] | None:
        p = self.cfg.paths.voice_profile_path
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    def get_profile(self, *, contact: str | None = None) -> dict[str, Any]:
        saved = self.load_profile()
        guide = render_voice_guide(saved) if saved else None

        contact_examples: list[str] = []
        if contact:
            query = contact.strip()
            # Try resolving display name via ContactsResolver to phone/email if possible
            try:
                resolved_handles = self.imessage.contacts.search(query)
                if resolved_handles:
                    handles = resolved_handles[0].get("handles") or []
                    if handles:
                        query = str(handles[0])
            except Exception:
                pass
            try:
                sent = self._fetch_sent_imessages(limit=25, contact=query)
                contact_examples = [s.text for s in sent][-20:]
            except Exception:
                pass

        if not saved and not contact_examples:
            return {
                "ok": False,
                "status": "not_built",
                "message": (
                    "Voice profile not built yet. Call voice_build_profile() after granting Full Disk Access, "
                    "or call voice_ingest_social() with social media posts/exports."
                ),
                "social_dir": str(self.cfg.paths.social_dir),
            }

        return {
            "ok": True,
            "status": "ready",
            "profile": saved,
            "voice_guide": guide,
            "contact": contact,
            "contact_specific_sent_examples": contact_examples,
            "social_dir": str(self.cfg.paths.social_dir),
        }

    def ingest_social(
        self,
        *,
        text: str | None = None,
        file_path: str | None = None,
        source_name: str = "social",
        rebuild_profile: bool = True,
    ) -> dict[str, Any]:
        self.cfg.paths.social_dir.mkdir(parents=True, exist_ok=True)
        saved_path: str | None = None
        if text and text.strip():
            safe = re.sub(r"[^a-zA-Z0-9_\-]+", "_", source_name).strip("_") or "social"
            out_path = self.cfg.paths.social_dir / f"{safe}.txt"
            with out_path.open("a", encoding="utf-8") as f:
                f.write(text.strip() + "\n")
            saved_path = str(out_path)

        extra = [file_path] if file_path else None
        if rebuild_profile:
            res = self.build_profile(social_paths=extra, include_imessage=True)
            res["saved_text_path"] = saved_path
            return res
        return {"ok": True, "saved_text_path": saved_path}
