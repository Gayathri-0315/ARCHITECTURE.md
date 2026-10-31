"""Logging setup with secret redaction.

Every record passes through ``RedactingFormatter`` which removes anything that
looks like an Anthropic key and any exact secret value registered at setup.
Console output goes to stderr; a rotating file lives in the log directory.
"""

from __future__ import annotations

import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Iterable

REDACTED = "[REDACTED]"
# Anthropic keys start with sk-ant-. The second pattern catches "api_key=<long token>"
# style leaks regardless of vendor (\x22 and \x27 are the two quote characters).
_KEY_PATTERN = re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}")
_LABELLED_PATTERN = re.compile(
    r"(?i)(api[_-]?key|authorization|bearer)([\x22\x27\s:=]+)([A-Za-z0-9_\-\.]{16,})"
)
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """Return ``text`` with key-like patterns and the given secret values removed."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    text = _KEY_PATTERN.sub(REDACTED, text)
    text = _LABELLED_PATTERN.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
    return text


class RedactingFormatter(logging.Formatter):
    def __init__(self, fmt: str = LOG_FORMAT, secrets: Iterable[str] = ()) -> None:
        super().__init__(fmt)
        self._secrets = tuple(s for s in secrets if s)

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record), self._secrets)


def setup_logging(level: str, log_dir: Path, secrets: Iterable[str] = ()) -> logging.Logger:
    """Configure the root logger. Safe to call again; existing handlers are replaced."""
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level)

    formatter = RedactingFormatter(secrets=secrets)

    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(formatter)
    root.addHandler(console)

    file_handler = RotatingFileHandler(
        log_dir / "app.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    # Third-party chatter stays at WARNING unless debugging.
    for noisy in ("httpx", "httpcore", "urllib3", "numba"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return root
