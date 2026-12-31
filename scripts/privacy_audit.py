#!/usr/bin/env python3
"""Pre-publish privacy and secret scanner for imessage-hub.

Run before committing or pushing to GitHub:
    python3 scripts/privacy_audit.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CHECKS: list[tuple[str, re.Pattern[str]]] = [
    ("hardcoded_macos_user_path", re.compile(r"/Users/(?!<your-username>)[A-Za-z0-9._-]+")),
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_-]{20,}")),
    ("anthropic_api_key", re.compile(r"sk-ant-[0-9A-Za-z_-]{15,}")),
    ("openai_api_key", re.compile(r"sk-(?:proj-)?[0-9A-Za-z]{20,}")),
    ("private_key_header", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("non_synthetic_phone", re.compile(r"\+1(?!555\d{7}\b)\d{10}\b")),
    ("non_555_international_phone", re.compile(r"\+(?!1\s*555)[2-9]\d[\d\s().-]{7,}\d")),
    (
        "non_synthetic_email",
        re.compile(r"[A-Za-z0-9._%+-]+@(?!example\.com\b|evil\.com\b|evil\.example\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    ),
]

FORBIDDEN_FILENAMES = {
    ".env",
    "token",
    "outbox_secret",
    "approval_secret",
    "owner_command_token",
    "android_bridge_token",
    "android_web_state.json",
    ".DS_Store",
}
FORBIDDEN_SUFFIXES = {".db", ".db-wal", ".db-shm", ".pem", ".key"}
BINARY_MEDIA_SUFFIXES = {".mp4", ".gif", ".png", ".jpg", ".jpeg", ".webp", ".ico"}


def main() -> int:
    findings: list[str] = []
    scanned = 0

    for path in sorted(ROOT.rglob("*")):
        if path.is_dir():
            continue
        if any(part in {".git", "__pycache__", ".pytest_cache", ".venv"} for part in path.parts):
            continue

        scanned += 1
        rel = path.relative_to(ROOT)

        if rel.parts[0] in {"vault", "outbox"} and path.name != ".gitkeep":
            findings.append(f"personal_data_file: {rel}")
            continue
        if path.name in FORBIDDEN_FILENAMES or path.suffix in FORBIDDEN_SUFFIXES:
            findings.append(f"secret_or_runtime_file: {rel}")
            continue

        # Skip scanning this audit script's own regex patterns and binary media assets
        if rel == Path("scripts/privacy_audit.py") or path.suffix.lower() in BINARY_MEDIA_SUFFIXES:
            continue

        text = path.read_text(encoding="utf-8", errors="ignore")
        for label, pattern in CHECKS:
            for match in pattern.finditer(text):
                line_no = text.count("\n", 0, match.start()) + 1
                findings.append(f"{label}: {rel}:{line_no} -> {match.group(0)!r}")

    print(f"Scanned {scanned} files in {ROOT}")
    if findings:
        print("FAIL — potential sensitive data found:")
        for item in findings:
            print(f"  - {item}")
        return 1

    print("PASS — zero personal paths, real phones/emails, secrets, or personal data files found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
