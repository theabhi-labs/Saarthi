"""Sensitive personal data classification, Luhn check & zero-secrets enforcement."""

from __future__ import annotations

import re
from typing import Literal

from app.memory.exceptions import MemorySensitiveRejectedError, MemoryValidationError
from app.storage.exceptions import SecretStorageRejectedError
from app.storage.secret_guard import assert_no_secrets

SensitivityLevel = Literal["normal", "sensitive_consented"]

_AADHAAR_RE = re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")
_AADHAAR_CONTEXT_RE = re.compile(
    r"\b(?:aadhaar|aadhar|uidai|e-?aadhaar|vid)\b",
    re.IGNORECASE,
)
_AADHAAR_GROUPED_RE = re.compile(r"\b[2-9]\d{3}[\s-]\d{4}[\s-]\d{4}\b")
_AADHAAR_UNSPACED_RE = re.compile(r"\b[2-9]\d{11}\b")
_NON_SENSITIVE_NUMERIC_PREFIX_RE = re.compile(
    r"\b(?:order|tracking|shipment|shipping|awb|waybill|invoice|receipt|"
    r"booking|ticket|parcel|courier|package|reference|ref|txn|transaction|"
    r"case|customer|delivery|po|docket)\s*"
    r"(?:id|no|num|number|code|#)?\s*(?:is|hai|:|=|#)?\s*$",
    re.IGNORECASE,
)
_PAN_RE = re.compile(r"\b[A-Za-z]{5}\d{4}[A-Za-z]\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD_CANDIDATE_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_FINANCIAL_TERMS_RE = re.compile(
    r"\b(?:bank\s*account|ifsc|routing\s*number|cvv|(?:atm|upi|bank|card|debit|credit)\s+pin\s*code|iban)\b",
    re.IGNORECASE,
)
_MEDICAL_TERMS_RE = re.compile(
    r"\b(?:diagnosis|prescription|blood\s*group|medical\s*condition|medication|illness)\b",
    re.IGNORECASE,
)


def is_valid_luhn(digits: str) -> bool:
    """Return True when 13-19 numeric digits pass the Luhn payment-card checksum."""
    if not digits.isdigit() or not (13 <= len(digits) <= 19) or len(set(digits)) <= 1:
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _detect_aadhaar(text: str) -> bool:
    """
    Detect plausible Aadhaar identifiers while avoiding false positives on unspaced
    12-digit order/tracking/reference IDs unless explicit Aadhaar context is present.
    """
    if _AADHAAR_CONTEXT_RE.search(text) and _AADHAAR_RE.search(text):
        return True
    if _AADHAAR_GROUPED_RE.search(text):
        return True
    for match in _AADHAAR_UNSPACED_RE.finditer(text):
        prefix = text[max(0, match.start() - 48) : match.start()]
        if not _NON_SENSITIVE_NUMERIC_PREFIX_RE.search(prefix):
            return True
    return False


def _detect_sensitive_category(text: str) -> str | None:
    if _detect_aadhaar(text):
        return "national_id_aadhaar"
    if _PAN_RE.search(text):
        return "national_id_pan"
    if _SSN_RE.search(text):
        return "national_id_ssn"
    for match in _CARD_CANDIDATE_RE.finditer(text):
        digits = re.sub(r"[^0-9]", "", match.group(0))
        if is_valid_luhn(digits):
            return "payment_card_number"
    if _FINANCIAL_TERMS_RE.search(text):
        return "financial_account"
    if _MEDICAL_TERMS_RE.search(text):
        return "medical_or_health"
    return None


def validate_memory_content_safety(
    *,
    content: str,
    entities: list[str] | None,
    sensitive_consent_acknowledged: bool,
    is_auto_capture: bool = False,
) -> SensitivityLevel:
    """
    Block all secrets/credentials unconditionally and gate genuinely sensitive personal data
    behind explicit user consent, returning 'sensitive_consented' when consented.
    Never logs rejected user input.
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
    detected = _detect_sensitive_category(combined)
    if detected is not None:
        if is_auto_capture:
            raise MemorySensitiveRejectedError(
                f"Automatic storage of sensitive content ({detected}) is prohibited.",
                code="SENSITIVE_AUTO_CAPTURE_BLOCKED",
            )
        if not sensitive_consent_acknowledged:
            raise MemorySensitiveRejectedError(
                f"Sensitive personal data ({detected}) requires explicit "
                "sensitive_consent_acknowledged=true from the user.",
                code="SENSITIVE_CONTENT_CONSENT_REQUIRED",
            )
        return "sensitive_consented"

    return "normal"
