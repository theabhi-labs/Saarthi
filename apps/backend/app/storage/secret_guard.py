"""Pre-storage credential, API key, token, and private key exclusion guard (NFR-012)."""

from __future__ import annotations

import re

from app.storage.exceptions import SecretStorageRejectedError

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b")),
    ("google_token", re.compile(r"\bAQ\.[0-9A-Za-z\-_]{20,}\b")),
    ("openai_or_anthropic_key", re.compile(r"\bsk-[0-9A-Za-z\-_]{20,}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[0-9A-Za-z]{20,}\b")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{16,}\b", re.IGNORECASE)),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("private_key_block", re.compile(r"-----BEGIN\s+[A-Z ]*PRIVATE KEY-----")),
    (
        "explicit_credential_assignment",
        re.compile(
            r"\b(?:password|passwd|pwd|api[_-]?key|secret[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|otp)\s*[:=]\s*['\"]?[^\s'\"]{4,}",
            re.IGNORECASE,
        ),
    ),
)


def contains_secret_pattern(text: str) -> str | None:
    """Return matching secret category identifier if sensitive credentials appear, else None."""
    if not text:
        return None
    for name, pattern in _SECRET_PATTERNS:
        if pattern.search(text):
            return name
    return None


def assert_no_secrets(*texts: str | None) -> None:
    """Reject persistence when any candidate field matches a credential or secret pattern."""
    for value in texts:
        if value is None:
            continue
        matched = contains_secret_pattern(value)
        if matched is not None:
            raise SecretStorageRejectedError(
                f"Rejected SQLite persistence: detected sensitive credential pattern ({matched})."
            )
