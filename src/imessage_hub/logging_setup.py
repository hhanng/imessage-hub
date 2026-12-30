"""Rotating file logs for the 24/7 daemon."""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler

from imessage_hub.config import HubConfig


def configure_logging(cfg: HubConfig, *, level: int = logging.INFO) -> None:
    """Write daemon logs to ~/.imessage-hub/logs/hub.log without duplicating handlers."""
    cfg.paths.log_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg.paths.log_dir, 0o700)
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
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root.addHandler(handler)
    logging.getLogger("imessage_hub.watcher").setLevel(level)
    if log_path.exists():
        os.chmod(log_path, 0o600)
