"""Sensitive personal data classification & zero-secrets enforcement for Memory Service."""

from __future__ import annotations

import re

from app.memory.exceptions import MemorySensitiveRejectedError, MemoryValidationError
from app.storage.exceptions import SecretStorageRejectedError
from app.storage.secret_guard import assert_no_secrets

_SENSITIVE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("national_id_aadhaar", re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")),
    ("national_id_pan", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("ssn_like", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("payment_card_number", re.compile(r"\b(?:\d[ -]*?){13,19}\b")),
    (
        "financial_account",
        re.compile(
            r"\b(?:bank\s*account|ifsc|routing\s*number|cvv|pin\s*code|iban)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "medical_or_health",
        re.compile(
            r"\b(?:diagnosis|prescription|blood\s*group|medical\s*condition|medication|illness)\b",
            re.IGNORECASE,
        ),
    ),
)


def validate_memory_content_safety(
    *,
    content: str,
    entities: list[str] | None,
    sensitive_consent_acknowledged: bool,
    is_auto_capture: bool = False,
) -> None:
    """
    Block all secrets/credentials unconditionally and gate sensitive personal categories
    behind explicit user sensitive-content acknowledgment.
    """
    joined_entities = " ".join(entities or [])
    try:
        assert_no_secrets(content, joined_entities)
    except SecretStorageRejectedError as exc:
        raise MemoryValidationError(
            str(exc),
            code="SECRET_DETECTED",
        ) from exc

    combined = f"{content} {joined_entities}"
    for category_label, pattern in _SENSITIVE_PATTERNS:
        if pattern.search(combined):
            if is_auto_capture:
                raise MemorySensitiveRejectedError(
                    f"Automatic storage of sensitive content ({category_label}) is prohibited.",
                    code="SENSITIVE_AUTO_CAPTURE_BLOCKED",
                )
            if not sensitive_consent_acknowledged:
                raise MemorySensitiveRejectedError(
                    f"Sensitive personal data ({category_label}) requires explicit "
                    "sensitive_consent_acknowledged=true from the user.",
                    code="SENSITIVE_CONTENT_CONSENT_REQUIRED",
                )
