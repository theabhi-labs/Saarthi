"""Layered pre-storage credential, API key, token, private key, and prose secret exclusion."""

from __future__ import annotations

import re

from app.storage.exceptions import SecretStorageRejectedError

# Layer 1: High-confidence provider token/key signatures
_TOKEN_SIGNATURE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b")),
    ("google_token", re.compile(r"\bAQ\.[0-9A-Za-z\-_]{20,}\b")),
    ("openai_or_anthropic_key", re.compile(r"\bsk-(?:proj-|ant-)?[0-9A-Za-z\-_]{16,}\b")),
    ("stripe_secret_key", re.compile(r"\b(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{12,}\b")),
    ("stripe_webhook_secret", re.compile(r"\bwhsec_[0-9A-Za-z]{16,}\b")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[0-9A-Za-z]{20,}|github_pat_[0-9A-Za-z_]{20,})\b"),
    ),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{16,}\b", re.IGNORECASE)),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    ("private_key_block", re.compile(r"-----BEGIN\s+[A-Z ]*PRIVATE KEY-----")),
)

# Layer 2: Explicit key=value / key:value credential assignments
_ASSIGNMENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "explicit_credential_assignment",
        re.compile(
            r"\b(?:password|passwd|pwd|passphrase|pin(?:[_\s-]*code)?|"
            r"api[_-]?key|api[_-]?token|secret[_-]?key|secret[_-]?token|"
            r"stripe[_-]?secret|github[_-]?token|bearer[_-]?token|access[_-]?token|"
            r"refresh[_-]?token|client[_-]?secret|private[_-]?key|auth[_-]?token|otp)"
            r"\s*[:=]\s*['\"]?[^\s'\"]{4,}",
            re.IGNORECASE,
        ),
    ),
)

# Layer 2b: Explicit credential storage requests (even before a secret value is provided)
_CREDENTIAL_INTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "credential_storage_intent",
        re.compile(
            r"\b(?:save|store|remember|keep|note|record|log|write)\s+"
            r"(?:my|the|this|that|our|mera|meri|apna|apni)\s+"
            r"(?:password|passwd|pwd|passphrase|api[_\s-]?key|api[_\s-]?token|"
            r"secret[_\s-]?(?:key|token|value|code)|access[_\s-]?token|"
            r"refresh[_\s-]?token|bearer[_\s-]?token|auth[_\s-]?token|"
            r"github[_\s-]?token|stripe[_\s-]?secret|private[_\s-]?key|otp|"
            r"one[- ]time[- ]password|(?:atm|upi|login|bank|phone|sim|card)\s+pin)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "hinglish_credential_storage_intent",
        re.compile(
            r"\b(?:mera|meri|apna|apni)\s+"
            r"(?:password|passwd|pwd|passphrase|api[_\s-]?key|"
            r"secret[_\s-]?(?:key|token)|otp|(?:atm|upi|login|bank|phone)\s+pin|pin)"
            r"(?:\s+[A-Za-z0-9_-]{1,20}){0,3}\s+yaad\s+rakh(?:na|lo|le|lena)?\b",
            re.IGNORECASE,
        ),
    ),
)

# Layer 3: Natural-language prose, PIN disclosure, and action-verb secret statements
_PROSE_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "prose_credential_phrase",
        re.compile(
            r"\b(?:my|the|use|set|keep|remember|mera|meri)?\s*"
            r"(?:password|passwd|pwd|passphrase|one[- ]time[- ]password|otp|api\s*key|"
            r"bearer\s*token|access\s*token|refresh\s*token|secret\s*key|secret\s*token|"
            r"stripe\s*secret|github\s*token|auth\s*token|atm\s*pin|login\s*pin|upi\s*pin)"
            r"(?:\s+(?:for|of|to|on|ka|ki)\s+[A-Za-z0-9_-]{1,20}){0,2}"
            r"\s+(?:is|hai|=|:)\s*['\"]?([^\s'\",;]{4,})",
            re.IGNORECASE,
        ),
    ),
    (
        "prose_pin_disclosure",
        re.compile(
            r"\b(?:my|the|use|set|keep|remember|mera|meri)\s+"
            r"(?:(?:atm|login|upi|bank|phone|device|sim|card|wifi)\s+)?pin"
            r"(?:\s+(?:for|of|to|on|ka|ki)\s+[A-Za-z0-9_-]{1,20}){0,2}"
            r"\s+(?:is|hai|to|=|:)\s*['\"]?(\d{4,8})\b",
            re.IGNORECASE,
        ),
    ),
    (
        "action_credential_phrase",
        re.compile(
            r"\b(?:save|store|remember|keep|note|record|log|write|yaad\s+rakhna)\s+"
            r"(?:(?:my|the|this|that|mera|meri)\s+)?"
            r"(?:secret\s*token|secret\s*key|secret\s*code|secret\s*value|api\s*key|"
            r"access\s*token|refresh\s*token|bearer\s*token|auth\s*token|github\s*token|"
            r"stripe\s*secret|password|passwd|pwd|passphrase|otp|one[- ]time[- ]password|"
            r"atm\s*pin|upi\s*pin|login\s*pin)\s+"
            r"(?:(?:is|as)\s+|=|:)?['\"]?([^\s'\",;]{4,})",
            re.IGNORECASE,
        ),
    ),
    (
        "hinglish_credential_phrase",
        re.compile(
            r"\b(?:mera|meri|use|set)\s+"
            r"(?:password|passwd|passphrase|otp|api\s*key|pin|secret\s*token|token)\s+"
            r"['\"]?([^\s'\",;]{4,})\s+hai\b",
            re.IGNORECASE,
        ),
    ),
)

# Common non-secret words that may follow credential nouns in policy/descriptive prose
_PROSE_NON_SECRET_WORDS: frozenset[str] = frozenset(
    {
        "very",
        "too",
        "not",
        "hard",
        "easy",
        "weak",
        "strong",
        "long",
        "short",
        "old",
        "new",
        "same",
        "different",
        "forgotten",
        "forgot",
        "changed",
        "updated",
        "reset",
        "expired",
        "required",
        "missing",
        "invalid",
        "stored",
        "saved",
        "encrypted",
        "hidden",
        "safe",
        "policy",
        "rule",
        "rules",
        "guidelines",
        "format",
        "length",
        "rotation",
        "expiry",
        "notes",
        "settings",
        "manager",
        "handling",
    }
)


def contains_secret_pattern(text: str) -> str | None:
    """
    Return matching secret category identifier if credentials/secrets appear, else None.
    Uses layered checks (token signatures -> key/value -> contextual prose/PIN/action).
    Never logs or echoes matched secret values.
    """
    if not text:
        return None

    for name, pattern in _TOKEN_SIGNATURE_PATTERNS:
        if pattern.search(text):
            return name

    for name, pattern in _ASSIGNMENT_PATTERNS:
        if pattern.search(text):
            return name

    for name, pattern in _CREDENTIAL_INTENT_PATTERNS:
        if pattern.search(text):
            return name

    for name, pattern in _PROSE_SECRET_PATTERNS:
        for match in pattern.finditer(text):
            candidate = match.group(1).strip().lower().rstrip(".!?")
            if candidate and candidate not in _PROSE_NON_SECRET_WORDS:
                return name

    return None


def assert_no_secrets(*texts: str | None) -> None:
    """Reject persistence when any candidate field matches a secret pattern."""
    for value in texts:
        if value is None:
            continue
        matched = contains_secret_pattern(value)
        if matched is not None:
            raise SecretStorageRejectedError(
                f"Rejected SQLite persistence: detected sensitive credential pattern ({matched})."
            )
