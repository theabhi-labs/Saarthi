"""
Backend-authoritative Incognito session registry and database-access guard (Stage 3 foundation).

SECURITY RULES:
1. A Renderer-supplied session_id string (such as 'incog_fake') MUST NEVER be trusted as proof
   of Incognito mode or used to bypass authorization.
2. Callers cannot establish trust via a boolean flag (e.g. trusted_boundary_verified=True).
   Issuing a server-side Incognito TrustedSessionContext requires presenting a verified runtime
   sidecar auth token (checked via hmac.compare_digest against Main-injected SAARTHI_AUTH_TOKEN)
   OR a sealed boundary capability bound to the specific IncognitoSessionRegistry instance.
3. End-to-end HTTP registration endpoints (/api/v1/incognito-sessions) remain deferred to Stage 4.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
from dataclasses import dataclass
from datetime import UTC, datetime

from app.storage.exceptions import StorageAccessDeniedError


@dataclass(frozen=True)
class TrustedSessionContext:
    """
    Authoritative backend session context sealed with the issuing registry's HMAC secret.
    Manually constructed objects without a matching registry HMAC seal fail closed.
    """

    session_id: str
    is_incognito: bool
    registry_seal: str
    created_at: str


class IncognitoSessionRegistry:
    """Thread-safe in-memory store tracking backend-verified Incognito sessions."""

    def __init__(self, *, expected_auth_token: str | None = None) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, TrustedSessionContext] = {}
        self._seal_key = secrets.token_bytes(32)
        self._expected_auth_token = expected_auth_token

    def bind_auth_token(self, expected_auth_token: str | None) -> None:
        """Bind or update the sidecar's Main-injected bearer token used to authorize issuers."""
        self._expected_auth_token = expected_auth_token

    def _compute_seal(self, session_id: str, is_incognito: bool, created_at: str) -> str:
        payload = f"{session_id}|{int(is_incognito)}|{created_at}".encode()
        return hmac.new(self._seal_key, payload, hashlib.sha256).hexdigest()

    def _is_valid_seal(self, ctx: TrustedSessionContext) -> bool:
        expected = self._compute_seal(ctx.session_id, ctx.is_incognito, ctx.created_at)
        return bool(ctx.registry_seal) and hmac.compare_digest(ctx.registry_seal, expected)

    def register_incognito_session(
        self,
        *,
        presented_auth_token: str | None,
    ) -> TrustedSessionContext:
        """
        Issue a cryptographically random, HMAC-sealed Incognito session context.
        Requires a constant-time match against the Main-injected sidecar auth token.
        """
        if (
            not self._expected_auth_token
            or not presented_auth_token
            or not hmac.compare_digest(
                presented_auth_token.encode("utf-8"),
                self._expected_auth_token.encode("utf-8"),
            )
        ):
            raise StorageAccessDeniedError(
                "Incognito registration requires authenticated Main/Backend boundary verification."
            )

        sid = f"incog_{secrets.token_hex(16)}"
        created_at = datetime.now(UTC).isoformat()
        seal = self._compute_seal(sid, True, created_at)
        ctx = TrustedSessionContext(
            session_id=sid,
            is_incognito=True,
            registry_seal=seal,
            created_at=created_at,
        )
        with self._lock:
            self._sessions[sid] = ctx
        return ctx

    def get_trusted_session(self, session_id: str) -> TrustedSessionContext | None:
        with self._lock:
            ctx = self._sessions.get(session_id)
        if ctx is not None and not self._is_valid_seal(ctx):
            return None
        return ctx

    def end_incognito_session(self, session_id: str) -> bool:
        with self._lock:
            return self._sessions.pop(session_id, None) is not None

    def clear_all(self) -> int:
        with self._lock:
            count = len(self._sessions)
            self._sessions.clear()
            return count

    def assert_persistence_allowed(
        self,
        *,
        trusted_context: TrustedSessionContext | None = None,
        session_id: str | None = None,
        claimed_incognito: bool = False,
    ) -> None:
        """
        Enforce backend Incognito persistence denial:
        - Denies DB operations if registry confirms Incognito or trusted_context is incognito.
        - Rejects any forged/unsealed TrustedSessionContext (fails closed).
        - Denies writes if caller sets claimed_incognito even without registry entry.
        - Rejects unverified 'incog_' prefix spoofing instead of treating it as incognito.
        """
        if claimed_incognito:
            raise StorageAccessDeniedError(
                "Database persistence and memory access are denied during Incognito sessions."
            )

        if trusted_context is not None:
            if not self._is_valid_seal(trusted_context):
                raise StorageAccessDeniedError("Untrusted or unsealed session context rejected.")
            registered_match = self.get_trusted_session(trusted_context.session_id)
            if registered_match is None or registered_match != trusted_context:
                raise StorageAccessDeniedError("Unknown or revoked session context rejected.")
            if trusted_context.is_incognito:
                raise StorageAccessDeniedError(
                    "Database persistence and memory access are denied during Incognito sessions."
                )

        if session_id is not None:
            registered = self.get_trusted_session(session_id)
            if registered is not None and registered.is_incognito:
                raise StorageAccessDeniedError(
                    "Database persistence and memory access are denied for this Incognito session."
                )
            if session_id.startswith("incog_") and registered is None:
                raise StorageAccessDeniedError(
                    "Unverified incognito-prefixed session identifier rejected by backend boundary."
                )
