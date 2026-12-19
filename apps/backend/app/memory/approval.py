"""Cryptographic one-time Main-bound Memory Approval verification & canonical payload hashing."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from app.memory.exceptions import MemoryAuthorizationError, MemoryValidationError
from app.memory.schemas import MemoryCreateRequest, MemoryUpdateRequest

MemoryOperation = Literal["create", "update", "delete"]
_TOKEN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{64,128}$")
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")


@dataclass(frozen=True)
class VerifiedApproval:
    """Validated one-time approval metadata ready for atomic SQLite consumption."""

    token_id: str
    operation: MemoryOperation
    memory_id: str | None
    payload_hash: str
    session_id: str
    expires_at_iso: str


def normalize_utc_iso(raw: str | None) -> str | None:
    """
    Parse an ISO-8601 timestamp string (Z, +05:30, -07:00, naive) and normalize to a
    canonical fixed-width UTC string '%Y-%m-%dT%H:%M:%S.%fZ'.
    """
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MemoryValidationError(
            "expires_at must be a valid ISO-8601 timestamp string."
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_utc_datetime(raw: str | None) -> datetime | None:
    """Parse stored ISO-8601 timestamp string into an aware UTC datetime."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def is_timestamp_expired(raw: str | None, *, now_utc: datetime | None = None) -> bool:
    """Return True if raw parses to a timestamp <= current UTC instant."""
    if raw is None:
        return False
    parsed = parse_utc_datetime(raw)
    if parsed is None:
        return False
    ref = now_utc or datetime.now(UTC)
    return parsed <= ref


def _canonical_json_sha256(obj: dict[str, object]) -> str:
    encoded = json.dumps(obj, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def canonical_create_payload_hash(request: MemoryCreateRequest) -> str:
    """Compute canonical SHA-256 digest binding CREATE approval to exact payload."""
    obj: dict[str, object] = {
        "approval_source": request.authorization.approval_source,
        "category": request.category,
        "confidence": f"{request.confidence:.4f}",
        "content": request.content,
        "entities": request.entities,
        "expires_at": normalize_utc_iso(request.expires_at),
        "is_pinned": bool(request.is_pinned),
        "sensitive_consent_acknowledged": bool(
            request.authorization.sensitive_consent_acknowledged
        ),
        "source_conversation_id": request.source_conversation_id,
        "source_message_id": request.source_message_id,
    }
    return _canonical_json_sha256(obj)


def canonical_update_payload_hash(memory_id: str, request: MemoryUpdateRequest) -> str:
    """Compute canonical SHA-256 digest binding UPDATE approval to memory_id & modified fields."""
    obj: dict[str, object] = {"memory_id": memory_id}
    for key in sorted(request.model_fields_set):
        if key == "expires_at":
            obj[key] = normalize_utc_iso(request.expires_at)
        else:
            obj[key] = getattr(request, key)
    return _canonical_json_sha256(obj)


def canonical_delete_payload_hash(memory_id: str) -> str:
    """Compute canonical SHA-256 digest binding DELETE approval to exact memory_id."""
    return _canonical_json_sha256({"memory_id": memory_id, "op": "delete"})


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    padding = "=" * ((4 - (len(raw) % 4)) % 4)
    return base64.urlsafe_b64decode(raw + padding)


def issue_approval_header(
    *,
    approval_secret: str,
    operation: MemoryOperation,
    memory_id: str | None,
    payload_hash: str,
    session_id: str,
    ttl_seconds: int = 60,
    token_id: str | None = None,
    issued_at: int | None = None,
) -> str:
    """
    Create a signed one-time X-Saarthi-Approval-Token envelope matching Electron Main's format.
    Exposed for controlled Python integration/security tests.
    """
    now_sec = int(time.time()) if issued_at is None else int(issued_at)
    envelope = {
        "v": 1,
        "token_id": token_id or secrets.token_hex(32),
        "op": operation,
        "memory_id": memory_id,
        "payload_hash": payload_hash,
        "session_id": session_id,
        "issued_at": now_sec,
        "expires_at": now_sec + ttl_seconds,
    }
    envelope_b64 = _b64url_encode(
        json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    sig = hmac.new(
        approval_secret.encode("utf-8"),
        envelope_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{envelope_b64}.{sig}"


def verify_approval_header(
    *,
    approval_header: str | None,
    approval_secret: str | None,
    expected_operation: MemoryOperation,
    expected_memory_id: str | None,
    expected_payload_hash: str,
    request_session_id: str | None,
    max_ttl_seconds: int = 60,
) -> VerifiedApproval:
    """
    Verify Main-issued one-time HMAC-signed approval envelope and check binding, session,
    and expiration invariants. Fails closed on any anomaly.
    """
    if not approval_secret or len(approval_secret) < 32:
        raise MemoryAuthorizationError(
            "Memory approval verifier is not initialized.",
            code="APPROVAL_VERIFIER_UNAVAILABLE",
        )

    if not approval_header or "." not in approval_header:
        raise MemoryAuthorizationError(
            "Missing or malformed one-time Main memory approval token.",
            code="MISSING_MEMORY_APPROVAL",
        )

    envelope_b64, presented_sig = approval_header.split(".", 1)
    if not envelope_b64 or not re.fullmatch(r"[0-9a-f]{64}", presented_sig):
        raise MemoryAuthorizationError(
            "Malformed one-time memory approval signature.",
            code="INVALID_MEMORY_APPROVAL",
        )

    expected_sig = hmac.new(
        approval_secret.encode("utf-8"),
        envelope_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(presented_sig, expected_sig):
        raise MemoryAuthorizationError(
            "Invalid memory approval token signature.",
            code="INVALID_MEMORY_APPROVAL",
        )

    try:
        decoded = json.loads(_b64url_decode(envelope_b64).decode("utf-8"))
    except Exception as exc:
        raise MemoryAuthorizationError(
            "Corrupt memory approval payload.",
            code="INVALID_MEMORY_APPROVAL",
        ) from exc

    if not isinstance(decoded, dict) or decoded.get("v") != 1:
        raise MemoryAuthorizationError(
            "Unsupported memory approval envelope version.",
            code="INVALID_MEMORY_APPROVAL",
        )

    token_id = decoded.get("token_id")
    op = decoded.get("op")
    mem_id = decoded.get("memory_id")
    payload_hash = decoded.get("payload_hash")
    session_id = decoded.get("session_id")
    issued_at = decoded.get("issued_at")
    expires_at = decoded.get("expires_at")

    if not isinstance(token_id, str) or not _TOKEN_ID_RE.fullmatch(token_id):
        raise MemoryAuthorizationError(
            "Approval token lacks required 256-bit random token identifier.",
            code="INVALID_MEMORY_APPROVAL",
        )

    if op != expected_operation:
        raise MemoryAuthorizationError(
            "Approval token operation does not match requested operation.",
            code="APPROVAL_OPERATION_MISMATCH",
        )

    if mem_id != expected_memory_id:
        raise MemoryAuthorizationError(
            "Approval token memory_id does not match target memory.",
            code="APPROVAL_TARGET_MISMATCH",
        )

    if (
        not isinstance(session_id, str)
        or not _SESSION_ID_RE.fullmatch(session_id)
        or not request_session_id
        or not hmac.compare_digest(session_id, request_session_id)
    ):
        raise MemoryAuthorizationError(
            "Approval token session binding mismatch or missing X-Saarthi-Session-Id.",
            code="APPROVAL_SESSION_MISMATCH",
        )

    if not isinstance(issued_at, int | float) or not isinstance(expires_at, int | float):
        raise MemoryAuthorizationError(
            "Approval token timestamps missing or malformed.",
            code="INVALID_MEMORY_APPROVAL",
        )

    now_sec = time.time()
    if issued_at > now_sec + 5:
        raise MemoryAuthorizationError(
            "Approval token issued_at is outside allowed clock skew.",
            code="INVALID_MEMORY_APPROVAL",
        )
    if expires_at <= issued_at or (expires_at - issued_at) > max(max_ttl_seconds, 5):
        raise MemoryAuthorizationError(
            "Approval token lifetime exceeds permitted TTL window.",
            code="INVALID_MEMORY_APPROVAL",
        )
    if now_sec > expires_at:
        raise MemoryAuthorizationError(
            "One-time memory approval token has expired.",
            code="APPROVAL_EXPIRED",
        )

    if not isinstance(payload_hash, str) or not hmac.compare_digest(
        payload_hash, expected_payload_hash
    ):
        raise MemoryAuthorizationError(
            "Approval token payload hash does not match request body.",
            code="APPROVAL_PAYLOAD_MISMATCH",
        )

    expires_iso = datetime.fromtimestamp(float(expires_at), tz=UTC).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ"
    )
    return VerifiedApproval(
        token_id=token_id,
        operation=expected_operation,
        memory_id=expected_memory_id,
        payload_hash=payload_hash,
        session_id=session_id,
        expires_at_iso=expires_iso,
    )
