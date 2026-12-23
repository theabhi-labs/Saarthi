"""
Backend-authoritative Incognito session registry, atomic activation coordinator,
universal terminal-delivery & extraction admission, and database-access guard
(Stages 3, 6.3, 6.4.2, 6.4.3, 6.4.4).

SECURITY RULES:
1. A Renderer-supplied session_id string (such as 'incog_fake') MUST NEVER be trusted as proof
   of Incognito mode or used to bypass authorization.
2. Callers cannot establish trust via a boolean flag. Issuing a server-side Incognito
   TrustedSessionContext requires presenting a verified runtime sidecar auth token checked
   in constant time against Main-injected SAARTHI_AUTH_TOKEN.
3. Normal <-> Incognito transitions share a single synchronization boundary (`_lock`) defining
   one atomic linearization point. Registry locks are NEVER held across provider network calls,
   DbWorker awaits, SQLite I/O, or ASGI/socket writes.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from app.storage.exceptions import (
    CitationEligibilityStaleError,
    StorageAccessDeniedError,
    StorageBusyError,
)

SessionMode = Literal["normal", "incognito"]
PersistentOpType = Literal[
    "settings_read",
    "settings_write",
    "terminal_deliver",
    "extraction_commit",
    "memory_reindex",
]
RequestTerminalState = Literal["active", "cancelled", "committed_complete"]
ExtractionState = Literal["active", "cancelled", "committing"]
_SNAPSHOT_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_STRICT_INCOGNITO_ID_RE = re.compile(r"^incog_[a-f0-9]{32}$")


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
    generation: int = 0


@dataclass(frozen=True)
class SessionModeSnapshot:
    """
    Immutable per-request session mode, generation, and policy/mutation version snapshot.
    Prevents stale snapshots from dispatching memory context, citing stale items, or persisting.
    """

    session_id: str
    mode: SessionMode
    generation: int
    captured_at: str
    snapshot_seal: str
    trusted_context: TrustedSessionContext | None = None
    policy_version: int = 0
    mutation_version: int = 0


@dataclass(frozen=True)
class ProviderDispatchAdmission:
    """
    Sealed short-lived admission proof granting ordering priority for provider dispatch.
    Never grants upstream network retraction if Incognito activates after dispatch began,
    but blocks un-admitted or post-transition retries from reusing stale memory context.
    """

    request_id: str
    mode: SessionMode
    generation: int
    memory_allowed: bool
    session_id: str | None
    admission_seal: str


@dataclass(frozen=True)
class IncognitoActivationResult:
    """Atomic result of activating (or idempotently reusing) the active Incognito session."""

    context: TrustedSessionContext
    created: bool
    mode: SessionMode
    generation: int
    cancelled_normal_count: int


@dataclass(frozen=True)
class IncognitoTerminationResult:
    """Atomic result of ending an active Incognito session."""

    session_id: str
    ended: bool
    mode: SessionMode
    generation: int
    active: bool


@dataclass(frozen=True)
class PersistentOperationLease:
    """
    HMAC-sealed lease authorizing bounded persistent settings access, universal terminal
    delivery handoff, or extraction commit inside the coordinated registry lifecycle.
    """

    lease_id: str
    session_id: str
    generation: int
    operation_type: PersistentOpType
    operation_id: str
    lease_seal: str
    mode: SessionMode = "normal"
    has_citations: bool = False
    bound_policy_version: int | None = None
    bound_mutation_version: int | None = None


@dataclass(frozen=True)
class ExtractionAdmission:
    """Sealed admission binding a background extraction task to mode, generation, and versions."""

    extraction_id: str
    turn_id: str
    session_id: str
    generation: int
    bound_policy_version: int
    bound_mutation_version: int
    bound_invalidating_mutation_version: int
    cancel_event: asyncio.Event
    admission_seal: str


@dataclass(frozen=True)
class MemoryMutationTicket:
    """Synchronization handle released in `finally` after a memory mutation completes/rolls back."""

    ticket_id: str
    destructive: bool


@dataclass
class _ActiveRequestEntry:
    request_id: str
    mode: SessionMode
    generation: int
    session_id: str | None
    cancel_event: asyncio.Event
    loop: asyncio.AbstractEventLoop | None
    terminal_state: RequestTerminalState = "active"


@dataclass
class _ActiveLeaseEntry:
    lease: PersistentOperationLease


@dataclass
class _ActiveExtractionEntry:
    extraction_id: str
    turn_id: str
    session_id: str
    generation: int
    bound_policy_version: int
    bound_mutation_version: int
    cancel_event: asyncio.Event
    loop: asyncio.AbstractEventLoop | None
    state: ExtractionState = "active"


def _signal_cancel_handle(
    cancel_event: asyncio.Event,
    loop: asyncio.AbstractEventLoop | None,
) -> None:
    """Signal an asyncio.Event safely across the owning event loop or same thread."""
    if cancel_event.is_set():
        return
    if loop is not None and not loop.is_closed():
        try:
            running = asyncio.get_running_loop()
            if running is loop:
                cancel_event.set()
                return
        except RuntimeError:
            pass
        try:
            loop.call_soon_threadsafe(cancel_event.set)
            return
        except RuntimeError:
            pass
    cancel_event.set()


def is_valid_incognito_session_id_format(session_id: str) -> bool:
    """Validate strict backend-issued Incognito session ID syntax (`incog_<32 hex>`)."""
    return bool(_STRICT_INCOGNITO_ID_RE.fullmatch(session_id))


class IncognitoSessionRegistry:
    """
    Thread-safe in-memory coordinator tracking backend-verified Incognito sessions,
    monotonic mode/policy/mutation generations, universal terminal leases, background
    extraction admissions, and active request cancellation handles.
    """

    def __init__(self, *, expected_auth_token: str | None = None) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, TrustedSessionContext] = {}
        self._active_session_id: str | None = None
        self._active_requests: dict[str, _ActiveRequestEntry] = {}
        self._seal_key = secrets.token_bytes(32)
        self._expected_auth_token = expected_auth_token
        self._generation = 0
        self._policy_version = 0
        self._mutation_version = 0
        self._invalidating_mutation_version = 0
        self._current_mode: SessionMode = "normal"
        self._shutting_down = False
        self._active_leases: dict[str, _ActiveLeaseEntry] = {}
        self._active_extractions: dict[str, _ActiveExtractionEntry] = {}
        self._released_lease_count = 0
        self._pending_activation_owner: str | None = None
        self._active_settings_write_count = 0
        self._active_memory_mutations: set[str] = set()
        self._lease_waiters: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        self._activation_waiters: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        self._citation_drain_waiters: list[
            tuple[asyncio.Event, asyncio.AbstractEventLoop | None]
        ] = []
        self._mutation_drain_waiters: list[
            tuple[asyncio.Event, asyncio.AbstractEventLoop | None]
        ] = []
        self._reindex_handles: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        self._sync_lease_drained_event = threading.Event()
        self._sync_lease_drained_event.set()

    @property
    def current_generation(self) -> int:
        with self._lock:
            return self._generation

    @property
    def current_policy_version(self) -> int:
        with self._lock:
            return self._policy_version

    @property
    def current_mutation_version(self) -> int:
        with self._lock:
            return self._mutation_version

    @property
    def current_invalidating_mutation_version(self) -> int:
        with self._lock:
            return self._invalidating_mutation_version

    @property
    def current_mode(self) -> SessionMode:
        with self._lock:
            return self._current_mode

    @property
    def active_session_id(self) -> str | None:
        with self._lock:
            return self._active_session_id

    @property
    def active_request_count(self) -> int:
        with self._lock:
            return len(self._active_requests)

    @property
    def active_lease_count(self) -> int:
        with self._lock:
            return len(self._active_leases)

    @property
    def active_extraction_count(self) -> int:
        with self._lock:
            return len(self._active_extractions)

    @property
    def released_lease_count(self) -> int:
        with self._lock:
            return self._released_lease_count

    @property
    def is_incognito_activation_pending(self) -> bool:
        with self._lock:
            return self._pending_activation_owner is not None

    def bind_auth_token(self, expected_auth_token: str | None) -> None:
        """Bind or update the sidecar's Main-injected bearer token used to authorize issuers."""
        self._expected_auth_token = expected_auth_token

    def _verify_issuer_token(self, presented_auth_token: str | None) -> None:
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

    def _compute_seal(
        self,
        session_id: str,
        is_incognito: bool,
        created_at: str,
        generation: int = 0,
    ) -> str:
        payload = f"{session_id}|{int(is_incognito)}|{created_at}|{generation}".encode()
        return hmac.new(self._seal_key, payload, hashlib.sha256).hexdigest()

    def _compute_snapshot_seal(
        self,
        session_id: str,
        mode: SessionMode,
        generation: int,
        captured_at: str,
        policy_version: int = 0,
        mutation_version: int = 0,
    ) -> str:
        raw = (
            f"snap|{session_id}|{mode}|{generation}|{captured_at}"
            f"|{policy_version}|{mutation_version}"
        )
        return hmac.new(self._seal_key, raw.encode(), hashlib.sha256).hexdigest()

    def _compute_admission_seal(
        self,
        request_id: str,
        mode: SessionMode,
        generation: int,
        memory_allowed: bool,
        session_id: str | None,
    ) -> str:
        raw = f"adm|{request_id}|{mode}|{generation}|{int(memory_allowed)}|{session_id or ''}"
        return hmac.new(self._seal_key, raw.encode(), hashlib.sha256).hexdigest()

    def _compute_lease_seal(
        self,
        lease_id: str,
        session_id: str,
        generation: int,
        operation_type: PersistentOpType,
        operation_id: str,
        mode: SessionMode,
        has_citations: bool,
        bound_policy_version: int | None,
        bound_mutation_version: int | None,
    ) -> str:
        raw = (
            f"lease|{lease_id}|{session_id}|{generation}|{operation_type}|{operation_id}"
            f"|{mode}|{int(has_citations)}|{bound_policy_version}|{bound_mutation_version}"
        )
        return hmac.new(self._seal_key, raw.encode(), hashlib.sha256).hexdigest()

    def _compute_extraction_seal(
        self,
        extraction_id: str,
        turn_id: str,
        session_id: str,
        generation: int,
        bound_policy_version: int,
        bound_mutation_version: int,
        bound_inv_mut_version: int,
    ) -> str:
        raw = (
            f"ext|{extraction_id}|{turn_id}|{session_id}|{generation}"
            f"|{bound_policy_version}|{bound_mutation_version}|{bound_inv_mut_version}"
        )
        return hmac.new(self._seal_key, raw.encode(), hashlib.sha256).hexdigest()

    def _is_valid_seal(self, ctx: TrustedSessionContext) -> bool:
        expected = self._compute_seal(
            ctx.session_id,
            ctx.is_incognito,
            ctx.created_at,
            ctx.generation,
        )
        return bool(ctx.registry_seal) and hmac.compare_digest(ctx.registry_seal, expected)

    def _is_valid_snapshot_seal(self, snapshot: SessionModeSnapshot) -> bool:
        expected = self._compute_snapshot_seal(
            snapshot.session_id,
            snapshot.mode,
            snapshot.generation,
            snapshot.captured_at,
            snapshot.policy_version,
            snapshot.mutation_version,
        )
        return bool(snapshot.snapshot_seal) and hmac.compare_digest(
            snapshot.snapshot_seal,
            expected,
        )

    def _is_valid_admission_seal(self, admission: ProviderDispatchAdmission) -> bool:
        expected = self._compute_admission_seal(
            admission.request_id,
            admission.mode,
            admission.generation,
            admission.memory_allowed,
            admission.session_id,
        )
        return bool(admission.admission_seal) and hmac.compare_digest(
            admission.admission_seal,
            expected,
        )

    def _is_valid_lease_seal(self, lease: PersistentOperationLease) -> bool:
        expected = self._compute_lease_seal(
            lease.lease_id,
            lease.session_id,
            lease.generation,
            lease.operation_type,
            lease.operation_id,
            lease.mode,
            lease.has_citations,
            lease.bound_policy_version,
            lease.bound_mutation_version,
        )
        return bool(lease.lease_seal) and hmac.compare_digest(lease.lease_seal, expected)

    def _is_valid_extraction_seal(self, admission: ExtractionAdmission) -> bool:
        expected = self._compute_extraction_seal(
            admission.extraction_id,
            admission.turn_id,
            admission.session_id,
            admission.generation,
            admission.bound_policy_version,
            admission.bound_mutation_version,
            admission.bound_invalidating_mutation_version,
        )
        return bool(admission.admission_seal) and hmac.compare_digest(
            admission.admission_seal,
            expected,
        )

    def _has_blocking_citation_or_extraction_leases_locked(
        self,
        *,
        exclude_lease: PersistentOperationLease | None = None,
    ) -> bool:
        for entry in self._active_leases.values():
            lease = entry.lease
            if exclude_lease is not None and lease.lease_id == exclude_lease.lease_id:
                continue
            if lease.operation_type == "terminal_deliver" and lease.has_citations:
                return True
            if lease.operation_type == "extraction_commit":
                return True
        return False

    def _assert_lease_valid_locked(self, lease: PersistentOperationLease) -> None:
        if self._shutting_down:
            raise StorageAccessDeniedError("Sidecar is shutting down.")
        entry = self._active_leases.get(lease.lease_id)
        if entry is None or entry.lease != lease:
            raise StorageAccessDeniedError(
                "Unknown, expired, or released persistent operation lease."
            )
        if lease.mode == "normal":
            if self._current_mode != "normal" or lease.generation != self._generation:
                raise StorageAccessDeniedError(
                    "Persistent operation lease invalidated by session mode transition."
                )
        else:
            if (
                self._current_mode != "incognito"
                or self._active_session_id != lease.session_id
                or lease.generation != self._generation
            ):
                raise StorageAccessDeniedError(
                    "Incognito terminal lease invalidated by session termination."
                )

    def acquire_persistent_lease(
        self,
        *,
        snapshot: SessionModeSnapshot,
        operation_type: PersistentOpType,
        operation_id: str | None = None,
    ) -> PersistentOperationLease:
        """
        Atomically register a Normal-mode persistent-operation lease under `_lock`.
        Blocks immediately if shutting down, Incognito is active, Incognito activation
        is pending, or snapshot generation is stale.
        """
        if operation_type not in ("settings_read", "settings_write"):
            raise StorageAccessDeniedError(
                "Unsupported persistent operation type for settings lease."
            )
        if not isinstance(snapshot, SessionModeSnapshot) or not self._is_valid_snapshot_seal(
            snapshot
        ):
            raise StorageAccessDeniedError("Untrusted or unsealed session snapshot rejected.")

        resolved_op_id = operation_id or f"pop_{secrets.token_hex(8)}"
        lease_id = f"lease_{secrets.token_hex(16)}"

        with self._lock:
            if self._shutting_down:
                raise StorageAccessDeniedError("Sidecar is shutting down.")
            if self._current_mode != "normal" or snapshot.mode != "normal":
                raise StorageAccessDeniedError(
                    "Persistent operations are denied while Incognito mode is active."
                )
            if self._pending_activation_owner is not None:
                raise StorageAccessDeniedError(
                    "Persistent operation rejected because Incognito activation is pending."
                )
            if snapshot.generation != self._generation:
                raise StorageAccessDeniedError(
                    "Session mode transition invalidated this persistent operation snapshot."
                )

            seal = self._compute_lease_seal(
                lease_id,
                snapshot.session_id,
                self._generation,
                operation_type,
                resolved_op_id,
                "normal",
                False,
                None,
                None,
            )
            lease = PersistentOperationLease(
                lease_id=lease_id,
                session_id=snapshot.session_id,
                generation=self._generation,
                operation_type=operation_type,
                operation_id=resolved_op_id,
                lease_seal=seal,
                mode="normal",
                has_citations=False,
            )
            self._active_leases[lease_id] = _ActiveLeaseEntry(lease=lease)
            if operation_type == "settings_write":
                self._active_settings_write_count += 1
            self._sync_lease_drained_event.clear()
            return lease

    def register_reindex_handle(
        self,
        cancel_event: asyncio.Event,
        loop: asyncio.AbstractEventLoop | None,
    ) -> None:
        """Register a cooperative background re-index handle for Incognito/shutdown signal."""
        with self._lock:
            self._reindex_handles.append((cancel_event, loop))

    def unregister_reindex_handle(self, cancel_event: asyncio.Event) -> None:
        with self._lock:
            self._reindex_handles = [
                (ev, lp) for ev, lp in self._reindex_handles if ev is not cancel_event
            ]

    def acquire_memory_reindex_lease(
        self,
        *,
        operation_id: str | None = None,
    ) -> PersistentOperationLease:
        """
        Atomically acquire a bounded Normal-mode lease for one background re-index batch.
        Fails closed immediately if shutting down, Incognito is active, or activation is pending.
        """
        resolved_op_id = operation_id or f"reindex_{secrets.token_hex(8)}"
        lease_id = f"lease_{secrets.token_hex(16)}"

        with self._lock:
            if self._shutting_down:
                raise StorageAccessDeniedError("Sidecar is shutting down.")
            if self._current_mode != "normal":
                raise StorageAccessDeniedError(
                    "Background re-indexing is denied while Incognito mode is active."
                )
            if self._pending_activation_owner is not None:
                raise StorageAccessDeniedError(
                    "Background re-indexing paused because Incognito activation is pending."
                )
            seal = self._compute_lease_seal(
                lease_id,
                "system_memory_reindex",
                self._generation,
                "memory_reindex",
                resolved_op_id,
                "normal",
                False,
                None,
                None,
            )
            lease = PersistentOperationLease(
                lease_id=lease_id,
                session_id="system_memory_reindex",
                generation=self._generation,
                operation_type="memory_reindex",
                operation_id=resolved_op_id,
                lease_seal=seal,
                mode="normal",
                has_citations=False,
            )
            self._active_leases[lease_id] = _ActiveLeaseEntry(lease=lease)
            self._sync_lease_drained_event.clear()
            return lease

    def acquire_terminal_delivery_lease(
        self,
        *,
        request_id: str,
        snapshot: SessionModeSnapshot | None,
        has_citations: bool,
        cancel_event: asyncio.Event,
    ) -> PersistentOperationLease:
        """
        Universal terminal-delivery admission gate required before any chat completion
        (/chat or /chat/stream, with or without citations) can commit terminal completion.
        Raises CitationEligibilityStaleError if session remains Normal & uncancelled but
        policy/mutation versions changed (caller downgrades has_citations=False safely).
        """
        if cancel_event.is_set():
            raise StorageAccessDeniedError("Request cancelled prior to terminal delivery.")

        if snapshot is not None and (
            not isinstance(snapshot, SessionModeSnapshot)
            or not self._is_valid_snapshot_seal(snapshot)
        ):
            raise StorageAccessDeniedError("Untrusted or unsealed session snapshot rejected.")

        lease_id = f"lease_{secrets.token_hex(16)}"

        with self._lock:
            if self._shutting_down:
                raise StorageAccessDeniedError("Sidecar is shutting down.")

            req_entry = self._active_requests.get(request_id)
            if req_entry is not None and (
                req_entry.terminal_state == "cancelled" or req_entry.cancel_event.is_set()
            ):
                raise StorageAccessDeniedError("Request was cancelled prior to terminal commit.")

            if snapshot is None:
                eff_mode: SessionMode = "normal" if req_entry is None else req_entry.mode
                if eff_mode == "normal":
                    if self._current_mode != "normal" or self._pending_activation_owner is not None:
                        raise StorageAccessDeniedError(
                            "Normal terminal delivery denied during Incognito transition."
                        )
                    if req_entry is not None and req_entry.generation != self._generation:
                        raise StorageAccessDeniedError(
                            "Normal terminal delivery invalidated by generation change."
                        )
                    eff_sid = (
                        req_entry.session_id or "legacy_normal_session"
                        if req_entry
                        else "legacy_normal_session"
                    )
                else:
                    raise StorageAccessDeniedError(
                        "Snapshot required for Incognito terminal lease."
                    )
                if has_citations:
                    raise CitationEligibilityStaleError(
                        "Cannot deliver citations without authoritative session snapshot."
                    )
                bound_pol = None
                bound_mut = None
            elif snapshot.mode == "normal":
                if (
                    self._current_mode != "normal"
                    or self._pending_activation_owner is not None
                    or snapshot.generation != self._generation
                ):
                    raise StorageAccessDeniedError(
                        "Normal terminal delivery invalidated by Incognito activation."
                    )
                eff_mode = "normal"
                eff_sid = snapshot.session_id
                if has_citations:
                    if (
                        snapshot.policy_version != self._policy_version
                        or snapshot.mutation_version != self._mutation_version
                        or self._active_settings_write_count > 0
                        or len(self._active_memory_mutations) > 0
                    ):
                        raise CitationEligibilityStaleError(
                            "Policy or memory mutation invalidated citation freshness."
                        )
                    bound_pol = snapshot.policy_version
                    bound_mut = snapshot.mutation_version
                else:
                    bound_pol = None
                    bound_mut = None
            else:
                if (
                    self._current_mode != "incognito"
                    or self._active_session_id != snapshot.session_id
                    or snapshot.generation != self._generation
                ):
                    raise StorageAccessDeniedError(
                        "Incognito terminal delivery invalidated by session termination."
                    )
                if has_citations:
                    raise StorageAccessDeniedError("Citations are never permitted in Incognito.")
                eff_mode = "incognito"
                eff_sid = snapshot.session_id
                bound_pol = None
                bound_mut = None

            seal = self._compute_lease_seal(
                lease_id,
                eff_sid,
                self._generation,
                "terminal_deliver",
                request_id,
                eff_mode,
                has_citations,
                bound_pol,
                bound_mut,
            )
            lease = PersistentOperationLease(
                lease_id=lease_id,
                session_id=eff_sid,
                generation=self._generation,
                operation_type="terminal_deliver",
                operation_id=request_id,
                lease_seal=seal,
                mode=eff_mode,
                has_citations=has_citations,
                bound_policy_version=bound_pol,
                bound_mutation_version=bound_mut,
            )
            self._active_leases[lease_id] = _ActiveLeaseEntry(lease=lease)
            self._sync_lease_drained_event.clear()
            return lease

    def commit_terminal_delivery(
        self,
        *,
        request_id: str,
        lease: PersistentOperationLease,
        cancel_event: asyncio.Event,
    ) -> None:
        """
        Irrevocable per-request linearization point:
        Transitions `_ActiveRequestEntry.terminal_state` from `'active'` to `'committed_complete'`
        while holding a valid `terminal_deliver` lease. Once committed, cancellation or Incognito
        cannot convert this response into a cancelled turn or preempt its bounded handoff.
        """
        if not isinstance(lease, PersistentOperationLease) or not self._is_valid_lease_seal(lease):
            raise StorageAccessDeniedError("Untrusted or unsealed terminal delivery lease.")

        with self._lock:
            self._assert_lease_valid_locked(lease)
            if cancel_event.is_set():
                raise StorageAccessDeniedError("Request cancelled prior to terminal commit.")
            entry = self._active_requests.get(request_id)
            if entry is not None:
                if entry.terminal_state == "cancelled":
                    raise StorageAccessDeniedError("Request already cancelled before commit.")
                entry.terminal_state = "committed_complete"

    def try_cancel_request(self, request_id: str) -> bool:
        """
        Atomically cancel a request ONLY if its terminal outcome has not committed.
        Returns False if unknown or already `committed_complete`.
        """
        ev_to_set: asyncio.Event | None = None
        loop_ref: asyncio.AbstractEventLoop | None = None
        with self._lock:
            entry = self._active_requests.get(request_id)
            if entry is None:
                return False
            if entry.terminal_state == "committed_complete":
                return False
            entry.terminal_state = "cancelled"
            ev_to_set = entry.cancel_event
            loop_ref = entry.loop

        if ev_to_set is not None:
            _signal_cancel_handle(ev_to_set, loop_ref)
        return True

    def is_request_committed_complete(self, request_id: str) -> bool:
        with self._lock:
            entry = self._active_requests.get(request_id)
            return entry is not None and entry.terminal_state == "committed_complete"

    def assert_persistent_lease_valid(self, lease: PersistentOperationLease) -> None:
        """Verify an active, HMAC-sealed persistent lease before executing SQL or committing."""
        if not isinstance(lease, PersistentOperationLease) or not self._is_valid_lease_seal(lease):
            raise StorageAccessDeniedError(
                "Untrusted or unsealed persistent operation lease rejected."
            )
        with self._lock:
            self._assert_lease_valid_locked(lease)

    def bump_policy_version(self, lease: PersistentOperationLease) -> int:
        """
        Atomically advance `policy_version` inside settings `BEGIN IMMEDIATE` pre-COMMIT,
        while holding a verified `settings_write` lease.
        """
        if (
            not isinstance(lease, PersistentOperationLease)
            or lease.operation_type != "settings_write"
            or not self._is_valid_lease_seal(lease)
        ):
            raise StorageAccessDeniedError("Valid settings_write lease required to bump policy.")
        with self._lock:
            self._assert_lease_valid_locked(lease)
            self._policy_version += 1
            return self._policy_version

    def bump_mutation_version(self, *, destructive: bool = False) -> int:
        """
        Atomically advance `mutation_version` (and `invalidating_mutation_version` on
        edits/deletes/clears) inside `BEGIN IMMEDIATE` pre-COMMIT.
        """
        with self._lock:
            self._mutation_version += 1
            if destructive:
                self._invalidating_mutation_version += 1
            return self._mutation_version

    def release_persistent_lease(self, lease: PersistentOperationLease | None) -> bool:
        """
        Idempotently release a verified persistent lease and wake awaiting Incognito,
        settings, and memory-mutation waiters outside `_lock`.
        """
        if lease is None or not isinstance(lease, PersistentOperationLease):
            return False
        if not self._is_valid_lease_seal(lease):
            return False

        lease_waiters: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        cit_waiters: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        mut_waiters: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        with self._lock:
            entry = self._active_leases.get(lease.lease_id)
            if entry is None or entry.lease != lease:
                return False
            self._active_leases.pop(lease.lease_id, None)
            self._released_lease_count += 1
            if lease.operation_type == "settings_write" and self._active_settings_write_count > 0:
                self._active_settings_write_count -= 1
            if not self._active_leases and not self._active_memory_mutations:
                self._sync_lease_drained_event.set()
                lease_waiters = list(self._lease_waiters)
                self._lease_waiters.clear()
            if not self._has_blocking_citation_or_extraction_leases_locked():
                cit_waiters = list(self._citation_drain_waiters)
                self._citation_drain_waiters.clear()
            if (
                not self._active_memory_mutations
                and not self._has_active_extraction_commit_locked()
            ):
                mut_waiters = list(self._mutation_drain_waiters)
                self._mutation_drain_waiters.clear()

        for ev, loop in lease_waiters:
            _signal_cancel_handle(ev, loop)
        for ev, loop in cit_waiters:
            _signal_cancel_handle(ev, loop)
        for ev, loop in mut_waiters:
            _signal_cancel_handle(ev, loop)
        return True

    def _has_active_extraction_commit_locked(self) -> bool:
        return any(
            entry.lease.operation_type == "extraction_commit"
            for entry in self._active_leases.values()
        )

    def admit_background_extraction(
        self,
        *,
        snapshot: SessionModeSnapshot,
        turn_id: str,
        cancel_event: asyncio.Event | None = None,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> ExtractionAdmission:
        """
        Synchronously admit a background post-turn extraction job under `_lock`.
        Does NOT hold a blocking lease during Gemini extraction I/O.
        """
        if not isinstance(snapshot, SessionModeSnapshot) or not self._is_valid_snapshot_seal(
            snapshot
        ):
            raise StorageAccessDeniedError("Untrusted or unsealed session snapshot rejected.")

        extraction_id = f"ext_{secrets.token_hex(12)}"
        ev = cancel_event if cancel_event is not None else asyncio.Event()

        with self._lock:
            if self._shutting_down:
                raise StorageAccessDeniedError("Sidecar is shutting down.")
            if (
                self._current_mode != "normal"
                or snapshot.mode != "normal"
                or self._pending_activation_owner is not None
            ):
                raise StorageAccessDeniedError("Extraction disallowed during Incognito.")
            if snapshot.generation != self._generation:
                raise StorageAccessDeniedError("Extraction snapshot generation is stale.")
            if (
                snapshot.policy_version != self._policy_version
                or self._active_settings_write_count > 0
                or len(self._active_memory_mutations) > 0
            ):
                raise StorageAccessDeniedError("Policy or mutation change blocked extraction.")

            pol_v = self._policy_version
            mut_v = self._mutation_version
            inv_mut_v = self._invalidating_mutation_version
            seal = self._compute_extraction_seal(
                extraction_id,
                turn_id,
                snapshot.session_id,
                self._generation,
                pol_v,
                mut_v,
                inv_mut_v,
            )
            admission = ExtractionAdmission(
                extraction_id=extraction_id,
                turn_id=turn_id,
                session_id=snapshot.session_id,
                generation=self._generation,
                bound_policy_version=pol_v,
                bound_mutation_version=mut_v,
                bound_invalidating_mutation_version=inv_mut_v,
                cancel_event=ev,
                admission_seal=seal,
            )
            self._active_extractions[extraction_id] = _ActiveExtractionEntry(
                extraction_id=extraction_id,
                turn_id=turn_id,
                session_id=snapshot.session_id,
                generation=self._generation,
                bound_policy_version=pol_v,
                bound_mutation_version=mut_v,
                cancel_event=ev,
                loop=loop,
                state="active",
            )
            return admission

    def is_extraction_admission_active(self, admission: ExtractionAdmission) -> bool:
        """Non-raising check whether an extraction admission remains active & un-invalidated."""
        if not isinstance(admission, ExtractionAdmission) or not self._is_valid_extraction_seal(
            admission
        ):
            return False
        with self._lock:
            if self._shutting_down:
                return False
            ext_entry = self._active_extractions.get(admission.extraction_id)
            if (
                ext_entry is None
                or ext_entry.state != "active"
                or ext_entry.cancel_event.is_set()
                or admission.cancel_event.is_set()
            ):
                return False
            if self._current_mode != "normal" or self._pending_activation_owner is not None:
                return False
            if admission.generation != self._generation:
                return False
            if admission.bound_policy_version != self._policy_version:
                return False
            return (
                admission.bound_invalidating_mutation_version == self._invalidating_mutation_version
            )

    async def acquire_extraction_commit_lease_async(
        self,
        admission: ExtractionAdmission,
        *,
        drain_timeout_seconds: float = 2.0,
    ) -> PersistentOperationLease:
        """
        Revalidate an active background extraction after Gemini returns and serialize
        acquisition of a short-lived `extraction_commit` lease OUTSIDE `_lock` before
        creating proposals or writing SQLite.
        """
        if not isinstance(admission, ExtractionAdmission) or not self._is_valid_extraction_seal(
            admission
        ):
            raise StorageAccessDeniedError("Untrusted or unsealed extraction admission rejected.")

        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.05, float(drain_timeout_seconds))
        lease_id = f"lease_{secrets.token_hex(16)}"

        while True:
            waiter: tuple[asyncio.Event, asyncio.AbstractEventLoop | None] | None = None
            with self._lock:
                if self._shutting_down:
                    raise StorageAccessDeniedError("Sidecar is shutting down.")
                ext_entry = self._active_extractions.get(admission.extraction_id)
                if (
                    ext_entry is None
                    or ext_entry.state != "active"
                    or ext_entry.cancel_event.is_set()
                    or admission.cancel_event.is_set()
                ):
                    raise StorageAccessDeniedError(
                        "Extraction operation cancelled before commit admission."
                    )
                if self._current_mode != "normal" or self._pending_activation_owner is not None:
                    raise StorageAccessDeniedError(
                        "Extraction commit denied while Incognito is active or pending."
                    )
                if admission.generation != self._generation:
                    raise StorageAccessDeniedError(
                        "Extraction commit invalidated by mode transition."
                    )
                if (
                    admission.bound_policy_version != self._policy_version
                    or self._active_settings_write_count > 0
                ):
                    raise StorageAccessDeniedError(
                        "Extraction commit aborted due to concurrent settings policy change."
                    )
                if (
                    admission.bound_invalidating_mutation_version
                    != self._invalidating_mutation_version
                ):
                    raise StorageAccessDeniedError(
                        "Extraction commit aborted due to invalidating memory mutation."
                    )

                if (
                    not self._active_memory_mutations
                    and not self._has_active_extraction_commit_locked()
                ):
                    ext_entry.state = "committing"
                    seal = self._compute_lease_seal(
                        lease_id,
                        admission.session_id,
                        self._generation,
                        "extraction_commit",
                        admission.extraction_id,
                        "normal",
                        False,
                        admission.bound_policy_version,
                        admission.bound_mutation_version,
                    )
                    lease = PersistentOperationLease(
                        lease_id=lease_id,
                        session_id=admission.session_id,
                        generation=self._generation,
                        operation_type="extraction_commit",
                        operation_id=admission.extraction_id,
                        lease_seal=seal,
                        mode="normal",
                        has_citations=False,
                        bound_policy_version=admission.bound_policy_version,
                        bound_mutation_version=admission.bound_mutation_version,
                    )
                    self._active_leases[lease_id] = _ActiveLeaseEntry(lease=lease)
                    self._sync_lease_drained_event.clear()
                    return lease

                ev = asyncio.Event()
                waiter = (ev, loop)
                self._mutation_drain_waiters.append(waiter)

            remaining = deadline - loop.time()
            if remaining <= 0:
                with self._lock:
                    if waiter in self._mutation_drain_waiters:
                        self._mutation_drain_waiters.remove(waiter)
                raise StorageBusyError("Timed out waiting for mutation/extraction commit slot.")
            try:
                await asyncio.wait_for(waiter[0].wait(), timeout=remaining)
            except BaseException as exc:
                with self._lock:
                    if waiter in self._mutation_drain_waiters:
                        self._mutation_drain_waiters.remove(waiter)
                if isinstance(exc, TimeoutError):
                    raise StorageBusyError(
                        "Timed out waiting for mutation/extraction commit slot."
                    ) from exc
                raise

    def release_extraction_entry(
        self,
        admission: ExtractionAdmission | None,
        *,
        lease: PersistentOperationLease | None = None,
    ) -> None:
        """Idempotently release any extraction commit lease and remove active extraction entry."""
        if lease is not None:
            self.release_persistent_lease(lease)
        if admission is None:
            return
        with self._lock:
            self._active_extractions.pop(admission.extraction_id, None)

    async def await_citation_and_extraction_commit_drain_async(
        self,
        *,
        lease: PersistentOperationLease | None = None,
        drain_timeout_seconds: float = 2.0,
    ) -> None:
        """
        Called by `settings_write` OUTSIDE `_lock` and BEFORE entering `DbWorker.execute_tx()`
        to drain any pre-existing citation-bearing `terminal_deliver` or `extraction_commit` leases.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.05, float(drain_timeout_seconds))
        while True:
            waiter: tuple[asyncio.Event, asyncio.AbstractEventLoop | None] | None = None
            with self._lock:
                if self._shutting_down:
                    raise StorageAccessDeniedError("Sidecar is shutting down.")
                if not self._has_blocking_citation_or_extraction_leases_locked(exclude_lease=lease):
                    return
                ev = asyncio.Event()
                waiter = (ev, loop)
                self._citation_drain_waiters.append(waiter)

            remaining = deadline - loop.time()
            if remaining <= 0:
                with self._lock:
                    if waiter in self._citation_drain_waiters:
                        self._citation_drain_waiters.remove(waiter)
                raise StorageBusyError(
                    "Timed out draining active citation/extraction commits before settings update."
                )
            try:
                await asyncio.wait_for(waiter[0].wait(), timeout=remaining)
            except BaseException as exc:
                with self._lock:
                    if waiter in self._citation_drain_waiters:
                        self._citation_drain_waiters.remove(waiter)
                if isinstance(exc, TimeoutError):
                    raise StorageBusyError(
                        "Timed out draining active citation/extraction commits on settings."
                    ) from exc
                raise

    async def acquire_memory_mutation_gate_async(
        self,
        *,
        destructive: bool,
        exclude_lease: PersistentOperationLease | None = None,
        drain_timeout_seconds: float = 2.0,
    ) -> MemoryMutationTicket:
        """
        Coordinate `memory_items` mutations (`insert`, `update`, `delete`, `clear`) with
        citation deliveries and extraction commits OUTSIDE `_lock` and BEFORE entering DbWorker.
        """
        ticket_id = f"mut_{secrets.token_hex(8)}"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.05, float(drain_timeout_seconds))

        with self._lock:
            if self._shutting_down:
                raise StorageAccessDeniedError("Sidecar is shutting down.")
            if self._current_mode == "incognito" or self._pending_activation_owner is not None:
                raise StorageAccessDeniedError(
                    "Memory mutations are denied while Incognito is active or pending."
                )
            self._active_memory_mutations.add(ticket_id)

        try:
            while True:
                waiter: tuple[asyncio.Event, asyncio.AbstractEventLoop | None] | None = None
                with self._lock:
                    if self._shutting_down:
                        raise StorageAccessDeniedError("Sidecar is shutting down.")
                    if not self._has_blocking_citation_or_extraction_leases_locked(
                        exclude_lease=exclude_lease
                    ):
                        return MemoryMutationTicket(ticket_id=ticket_id, destructive=destructive)
                    ev = asyncio.Event()
                    waiter = (ev, loop)
                    self._citation_drain_waiters.append(waiter)

                remaining = deadline - loop.time()
                if remaining <= 0:
                    with self._lock:
                        if waiter in self._citation_drain_waiters:
                            self._citation_drain_waiters.remove(waiter)
                    raise StorageBusyError(
                        "Timed out waiting for citation/extraction drain before memory mutation."
                    )
                try:
                    await asyncio.wait_for(waiter[0].wait(), timeout=remaining)
                except BaseException as exc:
                    with self._lock:
                        if waiter in self._citation_drain_waiters:
                            self._citation_drain_waiters.remove(waiter)
                    if isinstance(exc, TimeoutError):
                        raise StorageBusyError(
                            "Timed out waiting for citation/extraction drain before mutation."
                        ) from exc
                    raise
        except BaseException:
            self.release_memory_mutation_gate(
                MemoryMutationTicket(ticket_id=ticket_id, destructive=destructive)
            )
            raise

    def release_memory_mutation_gate(self, ticket: MemoryMutationTicket | None) -> None:
        """Idempotently release memory mutation fence and wake drain waiters if empty."""
        if ticket is None:
            return
        waiters: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        mut_waiters: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        with self._lock:
            if ticket.ticket_id not in self._active_memory_mutations:
                return
            self._active_memory_mutations.discard(ticket.ticket_id)
            if not self._active_leases and not self._active_memory_mutations:
                self._sync_lease_drained_event.set()
                waiters = list(self._lease_waiters)
                self._lease_waiters.clear()
            if (
                not self._active_memory_mutations
                and not self._has_active_extraction_commit_locked()
            ):
                mut_waiters = list(self._mutation_drain_waiters)
                self._mutation_drain_waiters.clear()
        for ev, loop in waiters:
            _signal_cancel_handle(ev, loop)
        for ev, loop in mut_waiters:
            _signal_cancel_handle(ev, loop)

    def _finalize_incognito_activation_locked(
        self,
        *,
        idempotent: bool,
    ) -> tuple[
        IncognitoActivationResult,
        list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]],
    ]:
        handles_to_cancel: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        existing_ctx = (
            self._sessions.get(self._active_session_id)
            if self._active_session_id is not None
            else None
        )
        if (
            idempotent
            and self._current_mode == "incognito"
            and existing_ctx is not None
            and self._is_valid_seal(existing_ctx)
        ):
            for entry in self._active_requests.values():
                if entry.mode == "normal" and entry.terminal_state == "active":
                    entry.terminal_state = "cancelled"
                    handles_to_cancel.append((entry.cancel_event, entry.loop))
            for ext in self._active_extractions.values():
                if ext.state == "active":
                    ext.state = "cancelled"
                    handles_to_cancel.append((ext.cancel_event, ext.loop))
            res = IncognitoActivationResult(
                context=existing_ctx,
                created=False,
                mode="incognito",
                generation=self._generation,
                cancelled_normal_count=0,
            )
            return res, handles_to_cancel

        self._generation += 1
        gen = self._generation
        self._current_mode = "incognito"
        self._sessions.clear()
        sid = f"incog_{secrets.token_hex(16)}"
        created_at = datetime.now(UTC).isoformat()
        seal = self._compute_seal(sid, True, created_at, gen)
        ctx = TrustedSessionContext(
            session_id=sid,
            is_incognito=True,
            registry_seal=seal,
            created_at=created_at,
            generation=gen,
        )
        self._sessions[sid] = ctx
        self._active_session_id = sid
        for entry in self._active_requests.values():
            if entry.mode == "normal" and entry.terminal_state == "active":
                entry.terminal_state = "cancelled"
                handles_to_cancel.append((entry.cancel_event, entry.loop))
        for ext in self._active_extractions.values():
            if ext.state == "active":
                ext.state = "cancelled"
                handles_to_cancel.append((ext.cancel_event, ext.loop))

        res = IncognitoActivationResult(
            context=ctx,
            created=True,
            mode="incognito",
            generation=gen,
            cancelled_normal_count=0,
        )
        return res, handles_to_cancel

    def _cancel_active_extractions_locked(
        self,
    ) -> list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]]:
        handles: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        for ext in self._active_extractions.values():
            if ext.state == "active":
                ext.state = "cancelled"
                handles.append((ext.cancel_event, ext.loop))
        handles.extend(self._reindex_handles)
        return handles

    async def activate_incognito_session_async(
        self,
        *,
        presented_auth_token: str | None,
        idempotent: bool = True,
        drain_timeout_seconds: float = 2.0,
    ) -> IncognitoActivationResult:
        """
        Async linearization point for entering Incognito mode:
        1. Verify Main bearer token.
        2. Mark activation pending so new Normal persistent/terminal/extraction admissions fail
           immediately, and cooperatively cancel active background extractions.
        3. Outside `_lock`, await drain of active leases (settings, ALL `terminal_deliver`,
           and `extraction_commit`) plus in-flight memory mutations (never slow Gemini calls).
        4. Linearize under `_lock` (generation++, mode='incognito'), cancel un-committed Normal
           requests outside `_lock`. Rolls back pending flag cleanly on timeout/cancel/shutdown.
        """
        self._verify_issuer_token(presented_auth_token)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.05, float(drain_timeout_seconds))

        while True:
            pending_token: str | None = None
            drain_waiter: tuple[asyncio.Event, asyncio.AbstractEventLoop | None] | None = None
            act_waiter: tuple[asyncio.Event, asyncio.AbstractEventLoop | None] | None = None
            fast_res: IncognitoActivationResult | None = None
            handles_to_cancel: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
            pre_cancel_extractions: list[
                tuple[asyncio.Event, asyncio.AbstractEventLoop | None]
            ] = []

            with self._lock:
                if self._shutting_down:
                    raise StorageAccessDeniedError("Sidecar is shutting down.")

                existing_ctx = (
                    self._sessions.get(self._active_session_id)
                    if self._active_session_id is not None
                    else None
                )
                if (
                    idempotent
                    and self._current_mode == "incognito"
                    and existing_ctx is not None
                    and self._is_valid_seal(existing_ctx)
                ):
                    fast_res, handles_to_cancel = self._finalize_incognito_activation_locked(
                        idempotent=True
                    )
                elif self._pending_activation_owner is not None:
                    act_ev = asyncio.Event()
                    act_waiter = (act_ev, loop)
                    self._activation_waiters.append(act_waiter)
                else:
                    pending_token = secrets.token_hex(8)
                    self._pending_activation_owner = pending_token
                    pre_cancel_extractions = self._cancel_active_extractions_locked()
                    if self._active_leases or self._active_memory_mutations:
                        drain_ev = asyncio.Event()
                        drain_waiter = (drain_ev, loop)
                        self._lease_waiters.append(drain_waiter)

            for ev, ev_loop in pre_cancel_extractions:
                _signal_cancel_handle(ev, ev_loop)

            if fast_res is not None:
                cancelled_count = 0
                for ev, ev_loop in handles_to_cancel:
                    if not ev.is_set():
                        cancelled_count += 1
                    _signal_cancel_handle(ev, ev_loop)
                return IncognitoActivationResult(
                    context=fast_res.context,
                    created=fast_res.created,
                    mode=fast_res.mode,
                    generation=fast_res.generation,
                    cancelled_normal_count=cancelled_count,
                )

            if act_waiter is not None:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    with self._lock:
                        if act_waiter in self._activation_waiters:
                            self._activation_waiters.remove(act_waiter)
                    raise StorageBusyError("Timed out waiting for concurrent Incognito activation.")
                try:
                    await asyncio.wait_for(act_waiter[0].wait(), timeout=remaining)
                except BaseException as exc:
                    with self._lock:
                        if act_waiter in self._activation_waiters:
                            self._activation_waiters.remove(act_waiter)
                    if isinstance(exc, TimeoutError):
                        raise StorageBusyError(
                            "Timed out waiting for concurrent Incognito activation."
                        ) from exc
                    raise
                continue

            if drain_waiter is not None:
                remaining = max(0.01, deadline - loop.time())
                try:
                    await asyncio.wait_for(drain_waiter[0].wait(), timeout=remaining)
                except BaseException as exc:
                    wake_waiters: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
                    with self._lock:
                        if drain_waiter in self._lease_waiters:
                            self._lease_waiters.remove(drain_waiter)
                        if self._pending_activation_owner == pending_token:
                            self._pending_activation_owner = None
                        wake_waiters = list(self._activation_waiters)
                        self._activation_waiters.clear()
                    for ev, ev_loop in wake_waiters:
                        _signal_cancel_handle(ev, ev_loop)
                    if isinstance(exc, TimeoutError):
                        raise StorageBusyError(
                            "Timed out draining active operations before activating Incognito."
                        ) from exc
                    raise

            wake_waiters = []
            with self._lock:
                try:
                    if self._shutting_down:
                        raise StorageAccessDeniedError("Sidecar is shutting down.")
                    if self._active_leases or self._active_memory_mutations:
                        raise StorageBusyError("Active operations prevented Incognito activation.")
                    res, handles_to_cancel = self._finalize_incognito_activation_locked(
                        idempotent=idempotent
                    )
                finally:
                    if self._pending_activation_owner == pending_token:
                        self._pending_activation_owner = None
                    wake_waiters = list(self._activation_waiters)
                    self._activation_waiters.clear()

            for ev, ev_loop in wake_waiters:
                _signal_cancel_handle(ev, ev_loop)

            cancelled_count = 0
            for ev, ev_loop in handles_to_cancel:
                if not ev.is_set():
                    cancelled_count += 1
                _signal_cancel_handle(ev, ev_loop)

            return IncognitoActivationResult(
                context=res.context,
                created=res.created,
                mode=res.mode,
                generation=res.generation,
                cancelled_normal_count=cancelled_count,
            )

    def activate_incognito_session(
        self,
        *,
        presented_auth_token: str | None,
        idempotent: bool = True,
        drain_timeout_seconds: float = 2.0,
    ) -> IncognitoActivationResult:
        """
        Synchronous atomic linearization point for entering Incognito mode.
        Blocks new persistent/terminal/extraction admissions and waits outside `_lock` if
        any lease or mutation is active.
        """
        self._verify_issuer_token(presented_auth_token)
        pending_token: str | None = None
        need_wait = False
        pre_cancel_extractions: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []

        with self._lock:
            if self._shutting_down:
                raise StorageAccessDeniedError("Sidecar is shutting down.")
            existing_ctx = (
                self._sessions.get(self._active_session_id)
                if self._active_session_id is not None
                else None
            )
            if (
                idempotent
                and self._current_mode == "incognito"
                and existing_ctx is not None
                and self._is_valid_seal(existing_ctx)
            ):
                res, handles_to_cancel = self._finalize_incognito_activation_locked(idempotent=True)
                fast_done = True
            else:
                fast_done = False
                if self._pending_activation_owner is not None:
                    raise StorageBusyError("Incognito activation is already in progress.")
                pending_token = secrets.token_hex(8)
                self._pending_activation_owner = pending_token
                pre_cancel_extractions = self._cancel_active_extractions_locked()
                need_wait = bool(self._active_leases or self._active_memory_mutations)

        for ev, loop in pre_cancel_extractions:
            _signal_cancel_handle(ev, loop)

        if fast_done:
            cancelled_count = 0
            for ev, loop in handles_to_cancel:
                if not ev.is_set():
                    cancelled_count += 1
                _signal_cancel_handle(ev, loop)
            return IncognitoActivationResult(
                context=res.context,
                created=res.created,
                mode=res.mode,
                generation=res.generation,
                cancelled_normal_count=cancelled_count,
            )

        if need_wait:
            drained = self._sync_lease_drained_event.wait(
                timeout=max(0.01, float(drain_timeout_seconds))
            )
            if not drained:
                wake_waiters: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
                with self._lock:
                    if self._pending_activation_owner == pending_token:
                        self._pending_activation_owner = None
                    wake_waiters = list(self._activation_waiters)
                    self._activation_waiters.clear()
                for ev, loop in wake_waiters:
                    _signal_cancel_handle(ev, loop)
                raise StorageBusyError(
                    "Timed out draining active operations before activating Incognito."
                )

        wake_waiters = []
        with self._lock:
            try:
                if self._shutting_down:
                    raise StorageAccessDeniedError("Sidecar is shutting down.")
                if self._active_leases or self._active_memory_mutations:
                    raise StorageBusyError("Active operations prevented Incognito activation.")
                res, handles_to_cancel = self._finalize_incognito_activation_locked(
                    idempotent=idempotent
                )
            finally:
                if self._pending_activation_owner == pending_token:
                    self._pending_activation_owner = None
                wake_waiters = list(self._activation_waiters)
                self._activation_waiters.clear()

        for ev, loop in wake_waiters:
            _signal_cancel_handle(ev, loop)

        cancelled_count = 0
        for ev, loop in handles_to_cancel:
            if not ev.is_set():
                cancelled_count += 1
            _signal_cancel_handle(ev, loop)

        return IncognitoActivationResult(
            context=res.context,
            created=res.created,
            mode=res.mode,
            generation=res.generation,
            cancelled_normal_count=cancelled_count,
        )

    def register_incognito_session(
        self,
        *,
        presented_auth_token: str | None,
    ) -> TrustedSessionContext:
        """Issue a new cryptographically random, HMAC-sealed Incognito session context."""
        return self.activate_incognito_session(
            presented_auth_token=presented_auth_token,
            idempotent=False,
        ).context

    def get_trusted_session(self, session_id: str) -> TrustedSessionContext | None:
        with self._lock:
            ctx = self._sessions.get(session_id)
        if ctx is not None and not self._is_valid_seal(ctx):
            return None
        return ctx

    def end_incognito_session_checked(self, session_id: str) -> IncognitoTerminationResult:
        """Atomically terminate ONLY the currently active matching Incognito session."""
        if not is_valid_incognito_session_id_format(session_id):
            with self._lock:
                return IncognitoTerminationResult(
                    session_id=session_id,
                    ended=False,
                    mode=self._current_mode,
                    generation=self._generation,
                    active=self._current_mode == "incognito",
                )

        handles_to_cancel: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        with self._lock:
            if self._active_session_id != session_id or session_id not in self._sessions:
                return IncognitoTerminationResult(
                    session_id=session_id,
                    ended=False,
                    mode=self._current_mode,
                    generation=self._generation,
                    active=self._current_mode == "incognito",
                )

            self._sessions.pop(session_id, None)
            self._active_session_id = None
            self._generation += 1
            gen = self._generation
            self._current_mode = "normal"
            for entry in self._active_requests.values():
                if (
                    entry.mode == "incognito"
                    and entry.session_id == session_id
                    and entry.terminal_state == "active"
                ):
                    entry.terminal_state = "cancelled"
                    handles_to_cancel.append((entry.cancel_event, entry.loop))

        for ev, loop in handles_to_cancel:
            _signal_cancel_handle(ev, loop)

        return IncognitoTerminationResult(
            session_id=session_id,
            ended=True,
            mode="normal",
            generation=gen,
            active=False,
        )

    def end_incognito_session(self, session_id: str) -> bool:
        return self.end_incognito_session_checked(session_id).ended

    def begin_shutdown(self) -> int:
        """
        Fence all new session transitions, admissions, and persistence snapshots, bump
        generation, wake waiters, and cancel un-committed requests/extractions outside `_lock`.
        """
        handles_to_cancel: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        waiters_to_wake: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        with self._lock:
            self._shutting_down = True
            self._generation += 1
            self._sessions.clear()
            self._active_session_id = None
            self._current_mode = "normal"
            self._sync_lease_drained_event.set()
            waiters_to_wake.extend(self._lease_waiters)
            waiters_to_wake.extend(self._activation_waiters)
            waiters_to_wake.extend(self._citation_drain_waiters)
            waiters_to_wake.extend(self._mutation_drain_waiters)
            self._lease_waiters.clear()
            self._activation_waiters.clear()
            self._citation_drain_waiters.clear()
            self._mutation_drain_waiters.clear()
            for entry in self._active_requests.values():
                if entry.terminal_state == "active":
                    entry.terminal_state = "cancelled"
                    handles_to_cancel.append((entry.cancel_event, entry.loop))
            for ext in self._active_extractions.values():
                if ext.state == "active":
                    ext.state = "cancelled"
                    handles_to_cancel.append((ext.cancel_event, ext.loop))
            handles_to_cancel.extend(self._reindex_handles)

        for ev, loop in waiters_to_wake:
            _signal_cancel_handle(ev, loop)

        cancelled = 0
        for ev, loop in handles_to_cancel:
            if not ev.is_set():
                cancelled += 1
            _signal_cancel_handle(ev, loop)
        return cancelled

    def clear_all(self) -> int:
        handles_to_cancel: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        waiters_to_wake: list[tuple[asyncio.Event, asyncio.AbstractEventLoop | None]] = []
        with self._lock:
            count = len(self._sessions)
            had_active = count > 0 or self._current_mode != "normal"
            self._sessions.clear()
            self._active_session_id = None
            if had_active:
                self._generation += 1
            self._current_mode = "normal"
            self._pending_activation_owner = None
            self._active_leases.clear()
            self._active_settings_write_count = 0
            self._active_memory_mutations.clear()
            self._sync_lease_drained_event.set()
            waiters_to_wake.extend(self._lease_waiters)
            waiters_to_wake.extend(self._activation_waiters)
            waiters_to_wake.extend(self._citation_drain_waiters)
            waiters_to_wake.extend(self._mutation_drain_waiters)
            self._lease_waiters.clear()
            self._activation_waiters.clear()
            self._citation_drain_waiters.clear()
            self._mutation_drain_waiters.clear()
            for entry in self._active_requests.values():
                handles_to_cancel.append((entry.cancel_event, entry.loop))
            for ext in self._active_extractions.values():
                handles_to_cancel.append((ext.cancel_event, ext.loop))
            handles_to_cancel.extend(self._reindex_handles)
            self._active_requests.clear()
            self._active_extractions.clear()

        for ev, loop in waiters_to_wake:
            _signal_cancel_handle(ev, loop)
        for ev, loop in handles_to_cancel:
            _signal_cancel_handle(ev, loop)
        return count

    def track_pending_request(
        self,
        *,
        request_id: str,
        snapshot: SessionModeSnapshot | None,
        cancel_event: asyncio.Event,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> None:
        """
        Register an active chat request before/during retrieval so Incognito activation can
        signal its cancel_event without awaiting I/O or holding locks across network calls.
        """
        mode: SessionMode = snapshot.mode if snapshot is not None else "normal"
        sid = snapshot.session_id if snapshot is not None else None
        with self._lock:
            if self._shutting_down or (self._current_mode == "incognito" and mode == "normal"):
                gen = self._generation
                should_cancel = self._shutting_down or snapshot is not None
                term_state: RequestTerminalState = "cancelled" if should_cancel else "active"
            else:
                gen = snapshot.generation if snapshot is not None else self._generation
                should_cancel = False
                term_state = "active"
            self._active_requests[request_id] = _ActiveRequestEntry(
                request_id=request_id,
                mode=mode,
                generation=gen,
                session_id=sid,
                cancel_event=cancel_event,
                loop=loop,
                terminal_state=term_state,
            )
        if should_cancel:
            _signal_cancel_handle(cancel_event, loop)

    def admit_provider_dispatch(
        self,
        *,
        request_id: str,
        snapshot: SessionModeSnapshot | None,
        cancel_event: asyncio.Event,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> ProviderDispatchAdmission:
        """
        Atomic provider-dispatch admission gate synchronized with Incognito activation.
        Rejects Normal requests invalidated or cancelled before dispatch, and suppresses
        memory_context if policy version changed since retrieval snapshot.
        """
        if cancel_event.is_set():
            raise StorageAccessDeniedError("Request was cancelled before provider dispatch.")

        with self._lock:
            if self._shutting_down:
                raise StorageAccessDeniedError("Sidecar is shutting down.")
            existing_req = self._active_requests.get(request_id)
            if existing_req is not None and (
                existing_req.terminal_state == "cancelled" or existing_req.cancel_event.is_set()
            ):
                raise StorageAccessDeniedError("Request was cancelled before provider dispatch.")

            if snapshot is None:
                mode: SessionMode = "normal" if self._current_mode == "normal" else "incognito"
                gen = self._generation
                memory_allowed = False
                eff_sid: str | None = None
            else:
                if not self._is_valid_snapshot_seal(snapshot):
                    raise StorageAccessDeniedError("Untrusted or unsealed session snapshot.")
                if snapshot.mode == "normal":
                    if (
                        self._current_mode != "normal"
                        or self._pending_activation_owner is not None
                        or snapshot.generation != self._generation
                    ):
                        raise StorageAccessDeniedError(
                            "Normal request invalidated by session mode transition before dispatch."
                        )
                    mode = "normal"
                    gen = self._generation
                    # Pre-dispatch policy invalidation suppresses memory_context safely
                    memory_allowed = (
                        snapshot.policy_version == self._policy_version
                        and self._active_settings_write_count == 0
                    )
                    eff_sid = snapshot.session_id
                else:
                    if (
                        self._current_mode != "incognito"
                        or self._active_session_id != snapshot.session_id
                        or snapshot.generation != self._generation
                    ):
                        raise StorageAccessDeniedError(
                            "Incognito session ended or superseded before provider dispatch."
                        )
                    mode = "incognito"
                    gen = self._generation
                    memory_allowed = False
                    eff_sid = snapshot.session_id

            self._active_requests[request_id] = _ActiveRequestEntry(
                request_id=request_id,
                mode=mode,
                generation=gen,
                session_id=eff_sid,
                cancel_event=cancel_event,
                loop=loop,
                terminal_state="active",
            )
            seal = self._compute_admission_seal(request_id, mode, gen, memory_allowed, eff_sid)

        return ProviderDispatchAdmission(
            request_id=request_id,
            mode=mode,
            generation=gen,
            memory_allowed=memory_allowed,
            session_id=eff_sid,
            admission_seal=seal,
        )

    def is_admission_valid(self, admission: ProviderDispatchAdmission) -> bool:
        """Verify dispatch admission remains valid for current generation/mode (no stale retry)."""
        if not isinstance(admission, ProviderDispatchAdmission):
            return False
        if not self._is_valid_admission_seal(admission):
            return False
        with self._lock:
            if self._shutting_down:
                return False
            entry = self._active_requests.get(admission.request_id)
            if entry is not None and (
                entry.terminal_state == "cancelled" or entry.cancel_event.is_set()
            ):
                return False
            if admission.generation != self._generation:
                return False
            if admission.mode == "normal":
                return self._current_mode == "normal" and self._pending_activation_owner is None
            return (
                self._current_mode == "incognito"
                and self._active_session_id == admission.session_id
            )

    def release_active_request(
        self,
        request_id: str,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Idempotently clean up request tracking without touching newer handles."""
        with self._lock:
            entry = self._active_requests.get(request_id)
            if entry is None:
                return
            if cancel_event is not None and entry.cancel_event is not cancel_event:
                return
            self._active_requests.pop(request_id, None)

    def capture_session_snapshot(
        self,
        *,
        session_id: str | None = None,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
    ) -> SessionModeSnapshot:
        """
        Capture an HMAC-sealed immutable mode/generation/policy/mutation snapshot at request start.
        Fails closed on missing/malformed session IDs, unsealed contexts, or spoofed 'incog_' IDs.
        """
        resolved_trusted: TrustedSessionContext | None = None
        if trusted_context is not None:
            if not self._is_valid_seal(trusted_context):
                raise StorageAccessDeniedError("Untrusted or unsealed session context rejected.")
            if trusted_context.is_incognito:
                registered = self.get_trusted_session(trusted_context.session_id)
                if registered is None or registered != trusted_context:
                    raise StorageAccessDeniedError("Unknown or revoked session context rejected.")
            resolved_trusted = trusted_context

        eff_session_id = session_id or (
            resolved_trusted.session_id if resolved_trusted is not None else None
        )
        if not isinstance(eff_session_id, str) or not _SNAPSHOT_SESSION_ID_RE.fullmatch(
            eff_session_id
        ):
            raise StorageAccessDeniedError(
                "Valid backend-verified session identity is required for memory access."
            )

        with self._lock:
            if self._shutting_down:
                raise StorageAccessDeniedError("Sidecar is shutting down.")
            registered_by_sid = self._sessions.get(eff_session_id)
            if registered_by_sid is not None and not self._is_valid_seal(registered_by_sid):
                registered_by_sid = None

            if eff_session_id.startswith("incog_") and registered_by_sid is None:
                raise StorageAccessDeniedError(
                    "Unverified incognito-prefixed session identifier rejected by backend boundary."
                )

            is_incog = bool(
                claimed_incognito
                or (resolved_trusted is not None and resolved_trusted.is_incognito)
                or (registered_by_sid is not None and registered_by_sid.is_incognito)
                or self._current_mode == "incognito"
            )
            mode: SessionMode = "incognito" if is_incog else "normal"
            gen = self._generation
            pol_v = self._policy_version
            mut_v = self._mutation_version
            captured_at = datetime.now(UTC).isoformat()
            snap_seal = self._compute_snapshot_seal(
                eff_session_id,
                mode,
                gen,
                captured_at,
                pol_v,
                mut_v,
            )

        return SessionModeSnapshot(
            session_id=eff_session_id,
            mode=mode,
            generation=gen,
            captured_at=captured_at,
            snapshot_seal=snap_seal,
            trusted_context=registered_by_sid or resolved_trusted,
            policy_version=pol_v,
            mutation_version=mut_v,
        )

    def is_snapshot_valid_for_persistence(self, snapshot: SessionModeSnapshot) -> bool:
        """
        Return True only when the snapshot has a valid HMAC seal, started in normal mode,
        still belongs to the current active generation, and the registry is still in normal mode.
        """
        if not isinstance(snapshot, SessionModeSnapshot):
            return False
        if not self._is_valid_snapshot_seal(snapshot):
            return False
        if snapshot.mode != "normal":
            return False
        with self._lock:
            return (
                (not self._shutting_down)
                and self._current_mode == "normal"
                and self._pending_activation_owner is None
                and snapshot.generation == self._generation
            )

    def is_normal_mode_active(self) -> bool:
        """Non-raising check whether Normal mode is currently active without pending switch."""
        with self._lock:
            return (
                (not self._shutting_down)
                and self._current_mode == "normal"
                and self._pending_activation_owner is None
            )

    def is_snapshot_policy_current(self, snapshot: SessionModeSnapshot) -> bool:
        """Verify snapshot policy version matches current policy version."""
        if not isinstance(snapshot, SessionModeSnapshot) or not self._is_valid_snapshot_seal(
            snapshot
        ):
            return False
        with self._lock:
            return (
                snapshot.policy_version == self._policy_version
                and self._active_settings_write_count == 0
            )

    def verify_snapshot(self, snapshot: SessionModeSnapshot) -> SessionModeSnapshot:
        """Verify a caller-supplied SessionModeSnapshot HMAC seal. Fails closed on forgery."""
        if not isinstance(snapshot, SessionModeSnapshot) or not self._is_valid_snapshot_seal(
            snapshot
        ):
            raise StorageAccessDeniedError("Untrusted or unsealed session snapshot rejected.")
        return snapshot

    def assert_snapshot_valid_for_persistence(self, snapshot: SessionModeSnapshot) -> None:
        """Fail closed if a request snapshot is forged, Incognito, or invalidated by mode switch."""
        if not self._is_valid_snapshot_seal(snapshot):
            raise StorageAccessDeniedError("Untrusted or unsealed session snapshot rejected.")
        if snapshot.mode == "incognito":
            raise StorageAccessDeniedError(
                "Incognito session snapshot is barred from persistence and extraction."
            )
        with self._lock:
            if self._shutting_down:
                raise StorageAccessDeniedError("Sidecar is shutting down.")
            if (
                self._current_mode != "normal"
                or self._pending_activation_owner is not None
                or snapshot.generation != self._generation
            ):
                raise StorageAccessDeniedError(
                    "Session mode transition invalidated this request for memory persistence."
                )

    def assert_persistence_allowed(
        self,
        *,
        trusted_context: TrustedSessionContext | None = None,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        snapshot: SessionModeSnapshot | None = None,
        lease: PersistentOperationLease | None = None,
    ) -> None:
        """
        Enforce backend Incognito & shutdown persistence denial:
        - Denies DB operations if shutting down, registry current_mode is 'incognito',
          or Incognito activation is pending.
        - Rejects any forged/unsealed TrustedSessionContext, snapshot, or lease (fails closed).
        - Denies writes if caller sets claimed_incognito or passes an unverified 'incog_' ID.
        """
        if claimed_incognito:
            raise StorageAccessDeniedError(
                "Database persistence and memory access are denied during Incognito sessions."
            )

        with self._lock:
            if self._shutting_down:
                raise StorageAccessDeniedError("Sidecar is shutting down.")
            if self._current_mode == "incognito" or self._pending_activation_owner is not None:
                raise StorageAccessDeniedError(
                    "Database persistence and memory access are denied during Incognito sessions."
                )

        if snapshot is not None:
            self.assert_snapshot_valid_for_persistence(snapshot)

        if lease is not None:
            self.assert_persistent_lease_valid(lease)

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
