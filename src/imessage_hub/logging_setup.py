"""Rotating file logs, secret redaction, and startup log scrubbing."""

from __future__ import annotations

import logging
import os
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from imessage_hub.config import HubConfig

_REDACT_PATTERNS = (
    re.compile(r"(?i)(key=)[^&\s\"']+"),
    re.compile(r"(?i)(token=)[^&\s\"']+"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"(?i)(x-goog-api-key[\"']?\s*[:=]\s*[\"']?)[^\"'\s]+"),
)


def redact_secrets(text: str) -> str:
    redacted = text
    for pattern in _REDACT_PATTERNS:
        if pattern.groups:
            redacted = pattern.sub(r"\1[REDACTED]", redacted)
        else:
            redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        record.msg = redact_secrets(message)
        record.args = ()
        return True


def scrub_log_files(log_dir: Path) -> int:
    """Redact secrets already written to daemon log files."""
    if not log_dir.exists():
        return 0
    scrubbed = 0
    for path in sorted(log_dir.iterdir()):
        if not path.is_file():
            continue
        try:
            original = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        cleaned = redact_secrets(original)
        if cleaned != original:
            path.write_text(cleaned, encoding="utf-8")
            scrubbed += 1
        os.chmod(path, 0o600)
    return scrubbed


def configure_logging(cfg: HubConfig, *, level: int = logging.INFO) -> None:
    """Write daemon logs to ~/.imessage-hub/logs/hub.log without duplicating handlers."""
    cfg.paths.log_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg.paths.log_dir, 0o700)
    scrub_log_files(cfg.paths.log_dir)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    log_path = cfg.paths.log_dir / "hub.log"
    root = logging.getLogger("imessage_hub")
    root.setLevel(level)
    already = any(
        isinstance(h, RotatingFileHandler) and getattr(h, "baseFilename", "") == str(log_path)
        for h in root.handlers
    )
    if already:
        return
    handler = RotatingFileHandler(
        log_path,
        maxBytes=2_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())
    root.addHandler(handler)
    logging.getLogger("imessage_hub.watcher").setLevel(level)
    if log_path.exists():
        os.chmod(log_path, 0o600)
