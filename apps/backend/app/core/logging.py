"""Structured logging with mandatory secret redaction (SEC-07)."""

from __future__ import annotations

import logging
import re

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"AIza[0-9A-Za-z\-_]{12,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"AQ\.[0-9A-Za-z\-_]{12,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"(Bearer\s+)[0-9A-Za-z\-_\.=]+", re.IGNORECASE), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"sk-[0-9A-Za-z]{12,}"), "[REDACTED_KEY]"),
)


def redact_secrets(text: str) -> str:
    """Scrub known credential and bearer token patterns from log text."""
    sanitized = text
    for pattern, replacement in _SECRET_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


class SecretRedactingFilter(logging.Filter):
    """Logging filter that strips potential credentials from all emitted records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(arg) if isinstance(arg, str) else arg for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def configure_logging(level_name: str = "info") -> None:
    """Configure root logging with secret redaction enabled."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    if not root_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
        root_logger.addHandler(handler)

    for existing_handler in root_logger.handlers:
        if not any(isinstance(f, SecretRedactingFilter) for f in existing_handler.filters):
            existing_handler.addFilter(SecretRedactingFilter())
