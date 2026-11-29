"""Structured (JSON Lines) activity logging.

Each log record is one JSON object per line, e.g.::

    {"timestamp": "...", "level": "INFO", "event": "install.start", "tool": "ngspice"}

This makes logs readable by people (``python main.py logs``) and by scripts.
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

LOGGER_NAME = "toolmate"


class JsonFormatter(logging.Formatter):
    """Format a record as a single JSON line, including structured fields."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="seconds"),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        payload.update(getattr(record, "fields", {}))
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def shutdown_logging() -> None:
    """Close and remove all handlers (needed on Windows before deleting log files)."""
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


def setup_logging(log_file: Path, verbose: bool = False) -> logging.Logger:
    """Configure and return the application logger."""
    shutdown_logging()
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    try:
        log_file = Path(log_file)
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(log_file, maxBytes=512_000, backupCount=3, encoding="utf-8")
        file_handler.setFormatter(JsonFormatter())
        file_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
        logger.addHandler(file_handler)
    except OSError as exc:  # unwritable location: keep working, but say so
        print(f"warning: cannot write log file {log_file}: {exc}", file=sys.stderr)
        logger.addHandler(logging.NullHandler())
    if verbose:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        logger.addHandler(console)
    return logger


def log_event(logger: logging.Logger, event: str, level: int = logging.INFO, **fields: Any) -> None:
    """Write a structured event with arbitrary key/value fields."""
    logger.log(level, event, extra={"fields": fields})


def read_log_entries(log_file: Path, limit: int = 20) -> list[dict[str, Any]]:
    """Return the last ``limit`` parsed entries; malformed lines are kept as raw text."""
    path = Path(log_file)
    if not path.exists():
        return []
    entries: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                parsed = None
            # Valid JSON that is not an object (e.g. '[1]' or '42') cannot be shown as a record.
            entries.append(parsed if isinstance(parsed, dict) else {"event": "unparsed-line", "raw": line})
    return entries[-limit:] if limit > 0 else entries
