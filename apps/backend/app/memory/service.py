"""Backend Memory Service: validation, one-time atomic approvals, Incognito, and storage."""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime

from app.memory.approval import (
    MemoryOperation,
    VerifiedApproval,
    canonical_create_payload_hash,
    canonical_delete_payload_hash,
    canonical_update_payload_hash,
    issue_approval_header,
    normalize_utc_iso,
    verify_approval_header,
)
from app.memory.exceptions import (
    MemoryAuthorizationError,
    MemoryDuplicateError,
    MemoryNotFoundError,
    MemoryPolicyUnavailableError,
    MemoryServiceError,
    MemoryValidationError,
)
from app.memory.normalizer import (
    build_normalized_keywords,
    expand_search_query_for_fts,
)
from app.memory.schemas import (
    MemoryConsentAuthorization,
    MemoryCreateRequest,
    MemoryDeleteResponse,
    MemoryListResponse,
    MemoryResponse,
    MemoryRetentionPolicy,
    MemorySearchHit,
    MemorySearchRequest,
    MemorySearchResponse,
    MemorySettingsResponse,
    MemorySettingsUpdateRequest,
    MemoryUpdateRequest,
    memory_record_to_response,
)
from app.memory.sensitive_guard import validate_memory_content_safety
from app.storage.exceptions import (
    ApprovalAlreadyUsedStorageError,
    StorageAccessDeniedError,
    StorageBusyError,
)
from app.storage.incognito import (
    IncognitoSessionRegistry,
    PersistentOperationLease,
    TrustedSessionContext,
)
from app.storage.repository import ApprovalConsumeRecord, MemoryRecord, StorageRepository

_POLICY_SETTINGS_KEY = "memory_retention_policy"


def _parse_strict_policy(raw: str | None) -> MemoryRetentionPolicy:
    if raw is None:
        return MemoryRetentionPolicy()
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("memory_enabled"), bool):
            raise ValueError("Policy JSON missing explicit boolean 'memory_enabled'.")
        return MemoryRetentionPolicy.model_validate(parsed)
    except Exception as exc:
        raise MemoryPolicyUnavailableError() from exc


def _policy_to_settings_response(
    policy: MemoryRetentionPolicy,
    *,
    raw_updated_at: str | None,
) -> MemorySettingsResponse:
    try:
        updated_iso = (
            normalize_utc_iso(raw_updated_at)
            if raw_updated_at is not None
            else datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        )
    except MemoryValidationError as exc:
        raise MemoryPolicyUnavailableError() from exc

    return MemorySettingsResponse(
        memory_enabled=policy.memory_enabled,
        memory_capture_mode=policy.memory_capture_mode,
        memory_retention_days=policy.memory_retention_days,
        save_conversation_history=policy.save_conversation_history,
        conversation_retention_days=policy.conversation_retention_days,
        updated_at=updated_iso or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
    )


def _raise_settings_boundary_error(
    exc: StorageAccessDeniedError,
    *,
    reg: IncognitoSessionRegistry,
    claimed_incognito: bool,
    incognito_code: str,
    incognito_message: str,
) -> None:
    msg = str(exc)
    if "shutting down" in msg.lower():
        raise MemoryServiceError(
            code="SERVICE_SHUTTING_DOWN",
            message="Local AI sidecar is shutting down.",
            http_status=503,
        ) from exc
    if reg.current_mode == "incognito" or claimed_incognito or "incognito" in msg.lower():
        raise MemoryAuthorizationError(incognito_message, code=incognito_code) from exc
    raise MemoryAuthorizationError(msg, code="SESSION_OR_INCOGNITO_REJECTED") from exc


def _to_consume_record(verified: VerifiedApproval) -> ApprovalConsumeRecord:
    return ApprovalConsumeRecord(
        token_id=verified.token_id,
        operation=verified.operation,
        memory_id=verified.memory_id,
        payload_hash=verified.payload_hash,
        session_id=verified.session_id,
        expires_at_iso=verified.expires_at_iso,
    )


class MemoryService:
    """
    Domain service governing Memory CRUD, Hinglish-aware FTS5 search, atomic one-time
    Main approvals, secret/sensitive filtering, UTC expiry, and fail-closed Incognito checks.
    """

    def __init__(
        self,
        repository: StorageRepository,
        *,
        approval_secret: str | None = None,
        max_approval_ttl_seconds: int = 60,
    ) -> None:
        self._repo = repository
        self._approval_secret = approval_secret
        self._max_approval_ttl_seconds = max_approval_ttl_seconds

    async def get_retention_policy(self) -> MemoryRetentionPolicy:
        raw = await self._repo.get_setting(_POLICY_SETTINGS_KEY)
        if raw is None:
            return MemoryRetentionPolicy()
        try:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict) or not isinstance(parsed.get("memory_enabled"), bool):
                raise ValueError("Policy JSON missing required boolean 'memory_enabled'.")
            return MemoryRetentionPolicy.model_validate(parsed)
        except Exception:
            # Corrupted or unverifiable persisted policy state must never silently enable memory.
            return MemoryRetentionPolicy(
                memory_enabled=False,
                memory_capture_mode="manual_only",
                save_conversation_history=False,
            )

    async def get_retention_policy_strict(self) -> MemoryRetentionPolicy:
        """
        Read persisted retention policy strictly for gating (Decision D3).
        Absent row -> Phase 6 documented default (memory_enabled=True, ask mode).
        Corrupted, incomplete, or unreadable row -> raises MemoryPolicyUnavailableError (503).
        """
        try:
            raw = await self._repo.get_setting(_POLICY_SETTINGS_KEY)
        except Exception as exc:
            raise MemoryPolicyUnavailableError() from exc
        if raw is None:
            return MemoryRetentionPolicy()
        try:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict) or not isinstance(parsed.get("memory_enabled"), bool):
                raise ValueError("Policy JSON missing explicit boolean 'memory_enabled'.")
            return MemoryRetentionPolicy.model_validate(parsed)
        except Exception as exc:
            raise MemoryPolicyUnavailableError() from exc

    async def set_retention_policy(self, policy: MemoryRetentionPolicy) -> MemoryRetentionPolicy:
        await self._repo.set_setting(_POLICY_SETTINGS_KEY, policy.model_dump_json())
        return policy

    async def get_settings(
        self,
        *,
        session_id: str | None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemorySettingsResponse:
        """
        Read persistent memory settings in Normal mode after capturing a snapshot and
        acquiring a bounded Normal-mode PersistentOperationLease before accessing SQLite.
        """
        reg = self._repo.incognito_registry
        try:
            snapshot = reg.capture_session_snapshot(
                session_id=session_id,
                trusted_context=trusted_context,
                claimed_incognito=claimed_incognito,
            )
        except StorageAccessDeniedError as exc:
            _raise_settings_boundary_error(
                exc,
                reg=reg,
                claimed_incognito=claimed_incognito,
                incognito_code="INCOGNITO_ACTIVE",
                incognito_message="Memory settings cannot be read while Incognito mode is active.",
            )

        if snapshot.mode == "incognito":
            raise MemoryAuthorizationError(
                "Memory settings cannot be read while Incognito mode is active.",
                code="INCOGNITO_ACTIVE",
            )

        try:
            lease = reg.acquire_persistent_lease(
                snapshot=snapshot,
                operation_type="settings_read",
            )
        except StorageAccessDeniedError as exc:
            _raise_settings_boundary_error(
                exc,
                reg=reg,
                claimed_incognito=claimed_incognito,
                incognito_code="INCOGNITO_ACTIVE",
                incognito_message="Memory settings cannot be read while Incognito mode is active.",
            )

        try:
            try:
                row = await self._repo.get_setting_with_lease(_POLICY_SETTINGS_KEY, lease=lease)
            except StorageAccessDeniedError as exc:
                _raise_settings_boundary_error(
                    exc,
                    reg=reg,
                    claimed_incognito=claimed_incognito,
                    incognito_code="INCOGNITO_ACTIVE",
                    incognito_message=(
                        "Memory settings cannot be read while Incognito mode is active."
                    ),
                )
            except sqlite3.Error as exc:
                raise MemoryPolicyUnavailableError() from exc

            raw_json = row[0] if row is not None else None
            raw_updated = row[1] if row is not None else None
            policy = _parse_strict_policy(raw_json)
            return _policy_to_settings_response(policy, raw_updated_at=raw_updated)
        finally:
            reg.release_persistent_lease(lease)

    async def update_settings(
        self,
        request: MemorySettingsUpdateRequest,
        *,
        session_id: str | None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemorySettingsResponse:
        """
        Atomically update supplied memory settings in Normal mode inside a BEGIN IMMEDIATE
        transaction protected by a registered PersistentOperationLease.
        """
        if not request.model_fields_set:
            raise MemoryValidationError(
                "At least one memory setting field must be provided.",
                code="INVALID_SETTINGS_UPDATE",
            )

        reg = self._repo.incognito_registry
        try:
            snapshot = reg.capture_session_snapshot(
                session_id=session_id,
                trusted_context=trusted_context,
                claimed_incognito=claimed_incognito,
            )
        except StorageAccessDeniedError as exc:
            _raise_settings_boundary_error(
                exc,
                reg=reg,
                claimed_incognito=claimed_incognito,
                incognito_code="INCOGNITO_PERSISTENCE_DENIED",
                incognito_message=(
                    "Memory settings cannot be modified while Incognito mode is active."
                ),
            )

        if snapshot.mode == "incognito":
            raise MemoryAuthorizationError(
                "Memory settings cannot be modified while Incognito mode is active.",
                code="INCOGNITO_PERSISTENCE_DENIED",
            )

        try:
            lease = reg.acquire_persistent_lease(
                snapshot=snapshot,
                operation_type="settings_write",
            )
        except StorageAccessDeniedError as exc:
            _raise_settings_boundary_error(
                exc,
                reg=reg,
                claimed_incognito=claimed_incognito,
                incognito_code="INCOGNITO_PERSISTENCE_DENIED",
                incognito_message=(
                    "Memory settings cannot be modified while Incognito mode is active."
                ),
            )

        patch_values = {field: getattr(request, field) for field in request.model_fields_set}

        def _merge_in_tx(existing_raw: str | None) -> str:
            base_policy = _parse_strict_policy(existing_raw)
            merged_dict = base_policy.model_dump()
            merged_dict.update(patch_values)
            updated_policy = MemoryRetentionPolicy.model_validate(merged_dict)
            return updated_policy.model_dump_json()

        try:
            try:
                await reg.await_citation_and_extraction_commit_drain_async(lease=lease)
                merged_json, updated_iso = await self._repo.update_setting_atomic_with_lease(
                    _POLICY_SETTINGS_KEY,
                    lease=lease,
                    merge_fn=_merge_in_tx,
                )
            except StorageAccessDeniedError as exc:
                _raise_settings_boundary_error(
                    exc,
                    reg=reg,
                    claimed_incognito=claimed_incognito,
                    incognito_code="INCOGNITO_PERSISTENCE_DENIED",
                    incognito_message=(
                        "Memory settings cannot be modified while Incognito mode is active."
                    ),
                )
            except StorageBusyError as exc:
                raise MemoryServiceError(
                    code="SERVICE_BUSY",
                    message=("Memory settings update timed out waiting for active delivery drain."),
                    http_status=503,
                ) from exc

            final_policy = _parse_strict_policy(merged_json)
            return _policy_to_settings_response(final_policy, raw_updated_at=updated_iso)
        finally:
            reg.release_persistent_lease(lease)

    def _assert_not_incognito(
        self,
        *,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> None:
        try:
            self._repo.incognito_registry.assert_persistence_allowed(
                trusted_context=trusted_context,
                session_id=session_id,
                claimed_incognito=claimed_incognito,
            )
        except StorageAccessDeniedError as exc:
            raise MemoryAuthorizationError(str(exc), code="INCOGNITO_PERSISTENCE_DENIED") from exc

    def _verify_approval(
        self,
        *,
        operation: MemoryOperation,
        memory_id: str | None,
        payload_hash: str,
        approval_token: str | None,
        session_id: str | None,
    ) -> ApprovalConsumeRecord:
        verified = verify_approval_header(
            approval_header=approval_token,
            approval_secret=self._approval_secret,
            expected_operation=operation,
            expected_memory_id=memory_id,
            expected_payload_hash=payload_hash,
            request_session_id=session_id,
            max_ttl_seconds=self._max_approval_ttl_seconds,
        )
        return _to_consume_record(verified)

    async def _enforce_create_policy(self, request: MemoryCreateRequest) -> None:
        """
        Enforce backend consent policy independently from Renderer booleans.
        explicit_user_confirmed is NEVER trusted as authorization; actual user approval
        comes strictly from the Main-issued single-use approval token.
        """
        policy = await self.get_retention_policy_strict()
        if not policy.memory_enabled:
            raise MemoryAuthorizationError(
                "Long-term memory is currently disabled in user consent settings.",
                code="MEMORY_DISABLED",
            )

        approval = request.authorization.approval_source
        if approval == "auto_preference":
            if policy.memory_capture_mode != "auto_preferences":
                raise MemoryAuthorizationError(
                    "Auto-Save Preferences is disabled; explicit user confirmation required.",
                    code="EXPLICIT_CONFIRMATION_REQUIRED",
                )
            if request.category != "preference":
                raise MemoryAuthorizationError(
                    "Auto-Save mode permits low-sensitivity 'preference' items only.",
                    code="AUTO_SAVE_CATEGORY_RESTRICTED",
                )
            return

        if approval == "user_confirmed" and policy.memory_capture_mode == "manual_only":
            raise MemoryAuthorizationError(
                "Memory mode is set to Manual Only; use explicit manual creation.",
                code="MANUAL_ONLY_POLICY_ACTIVE",
            )

    async def create_memory(
        self,
        request: MemoryCreateRequest,
        *,
        approval_token: str | None,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
        commit_lease: PersistentOperationLease | None = None,
        extra_in_tx_guard: Callable[[sqlite3.Connection], None] | None = None,
    ) -> MemoryResponse:
        # Step 1: Non-DB boundary, consent, content safety, expiry, and approval signature checks
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        if request.source_conversation_id is not None:
            self._assert_not_incognito(
                session_id=request.source_conversation_id,
                claimed_incognito=claimed_incognito,
                trusted_context=trusted_context,
            )

        await self._enforce_create_policy(request)

        is_auto = request.authorization.approval_source == "auto_preference"
        sensitivity = validate_memory_content_safety(
            content=request.content,
            entities=request.entities,
            sensitive_consent_acknowledged=request.authorization.sensitive_consent_acknowledged,
            is_auto_capture=is_auto,
        )
        validated_expiry = normalize_utc_iso(request.expires_at)

        payload_hash = canonical_create_payload_hash(request)
        approval_consume = self._verify_approval(
            operation="create",
            memory_id=None,
            payload_hash=payload_hash,
            approval_token=approval_token,
            session_id=session_id,
        )

        keywords = build_normalized_keywords(request.content, request.entities)

        # Step 2: Atomic single-TX approval consumption + DB provenance/dup checks + insert
        def _in_tx_guard(conn: sqlite3.Connection) -> None:
            if request.source_conversation_id is not None:
                conv_ok = conn.execute(
                    "SELECT 1 FROM conversations WHERE id = ?",
                    (request.source_conversation_id,),
                ).fetchone()
                if conv_ok is None:
                    raise MemoryValidationError(
                        f"Referenced source conversation '{request.source_conversation_id}' "
                        "does not exist.",
                        code="INVALID_SOURCE_CONVERSATION",
                    )

            if request.source_message_id is not None:
                if request.source_conversation_id is not None:
                    msg_ok = conn.execute(
                        "SELECT 1 FROM messages WHERE id = ? AND conversation_id = ?",
                        (request.source_message_id, request.source_conversation_id),
                    ).fetchone()
                else:
                    msg_ok = conn.execute(
                        "SELECT 1 FROM messages WHERE id = ?",
                        (request.source_message_id,),
                    ).fetchone()
                if msg_ok is None:
                    raise MemoryValidationError(
                        f"Referenced source message '{request.source_message_id}' does not exist.",
                        code="INVALID_SOURCE_MESSAGE",
                    )

            dup = StorageRepository.find_duplicate_memory_in_conn(
                conn,
                category=request.category,
                content=request.content,
            )
            if dup is not None:
                raise MemoryDuplicateError(dup.id)

        try:
            record = await self._repo.insert_memory(
                category=request.category,
                content=request.content,
                keywords_normalized=keywords,
                entities=request.entities,
                source_conversation_id=request.source_conversation_id,
                source_message_id=request.source_message_id,
                is_pinned=request.is_pinned,
                confidence=request.confidence,
                sensitivity=sensitivity,
                approval_source=request.authorization.approval_source,
                expires_at=validated_expiry,
                trusted_context=trusted_context,
                claimed_incognito=claimed_incognito,
                approval=approval_consume,
                pre_approval_tx_guard=extra_in_tx_guard,
                in_tx_guard=_in_tx_guard,
                commit_lease=commit_lease,
            )
        except ApprovalAlreadyUsedStorageError as exc:
            raise MemoryAuthorizationError(
                "One-time memory approval token has already been used.",
                code="APPROVAL_ALREADY_USED",
            ) from exc

        return memory_record_to_response(record)

    async def auto_save_extracted_preference(
        self,
        *,
        content: str,
        entities: list[str],
        confidence: float,
        source_conversation_id: str | None = None,
        source_message_id: str | None = None,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
        commit_lease: PersistentOperationLease | None = None,
    ) -> MemoryResponse:
        """
        Save a low-sensitivity preference ONLY when backend policy is auto_preferences,
        using the exact single-transaction approval consumption and persistence pipeline.
        """
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        policy = await self.get_retention_policy_strict()
        if not policy.memory_enabled or policy.memory_capture_mode != "auto_preferences":
            raise MemoryAuthorizationError(
                "Auto-Save Preferences policy is not enabled.",
                code="AUTO_SAVE_DISABLED",
            )
        if not self._approval_secret:
            raise MemoryAuthorizationError(
                "Approval capability secret unavailable for auto_preferences.",
                code="APPROVAL_VERIFIER_UNAVAILABLE",
            )

        create_req = MemoryCreateRequest(
            category="preference",
            content=content,
            entities=entities,
            source_conversation_id=source_conversation_id,
            source_message_id=source_message_id,
            is_pinned=False,
            confidence=confidence,
            authorization=MemoryConsentAuthorization(
                approval_source="auto_preference",
                explicit_user_confirmed=False,
                sensitive_consent_acknowledged=False,
            ),
        )
        effective_sid = (
            session_id if session_id and len(session_id) >= 8 else "auto_pref_backend_session"
        )
        token_hdr = issue_approval_header(
            approval_secret=self._approval_secret,
            operation="create",
            memory_id=None,
            payload_hash=canonical_create_payload_hash(create_req),
            session_id=effective_sid,
            ttl_seconds=self._max_approval_ttl_seconds,
        )
        return await self.create_memory(
            create_req,
            approval_token=token_hdr,
            session_id=effective_sid,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
            commit_lease=commit_lease,
        )

    async def get_memory(
        self,
        memory_id: str,
        *,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemoryResponse:
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        record = await self._repo.get_memory(
            memory_id,
            trusted_context=trusted_context,
            claimed_incognito=claimed_incognito,
        )
        if record is None:
            raise MemoryNotFoundError(memory_id)
        return memory_record_to_response(record)

    async def list_memories(
        self,
        *,
        category: str | None = None,
        status: str | None = "active",
        page: int = 1,
        page_size: int = 20,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemoryListResponse:
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        offset = (page - 1) * page_size
        records, total = await self._repo.list_memories(
            category=category,
            status=status,
            limit=page_size,
            offset=offset,
            trusted_context=trusted_context,
            claimed_incognito=claimed_incognito,
        )
        total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 0
        return MemoryListResponse(
            items=[memory_record_to_response(r) for r in records],
            page=page,
            page_size=page_size,
            total=total,
            total_pages=total_pages,
        )

    async def update_memory(
        self,
        memory_id: str,
        request: MemoryUpdateRequest,
        *,
        approval_token: str | None,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemoryResponse:
        # Step 1: Non-DB boundary, pre-safety, expiry, and approval signature checks
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        if request.content is not None or request.entities is not None:
            validate_memory_content_safety(
                content=request.content or "",
                entities=request.entities,
                sensitive_consent_acknowledged=request.sensitive_consent_acknowledged,
                is_auto_capture=False,
            )

        update_expiry = request.clear_expires_at or request.expires_at is not None
        next_expiry = None if request.clear_expires_at else normalize_utc_iso(request.expires_at)

        payload_hash = canonical_update_payload_hash(memory_id, request)
        approval_consume = self._verify_approval(
            operation="update",
            memory_id=memory_id,
            payload_hash=payload_hash,
            approval_token=approval_token,
            session_id=session_id,
        )

        # Step 2: Single atomic transaction consuming approval + checking/mutating memory_items
        def _resolve_and_validate_in_tx(
            conn: sqlite3.Connection, existing: MemoryRecord
        ) -> tuple[str, str]:
            next_content = request.content if request.content is not None else existing.content
            next_category = request.category if request.category is not None else existing.category

            if request.entities is not None:
                next_entities = request.entities
            else:
                try:
                    parsed = json.loads(existing.entities_json)
                    next_entities = [str(x) for x in parsed] if isinstance(parsed, list) else []
                except json.JSONDecodeError:
                    next_entities = []

            effective_sensitive_ack = request.sensitive_consent_acknowledged or (
                existing.sensitivity == "sensitive_consented"
                and request.content is None
                and request.entities is None
            )
            next_sensitivity = validate_memory_content_safety(
                content=next_content,
                entities=next_entities,
                sensitive_consent_acknowledged=effective_sensitive_ack,
                is_auto_capture=False,
            )

            if request.content is not None or request.category is not None:
                dup = StorageRepository.find_duplicate_memory_in_conn(
                    conn,
                    category=next_category,
                    content=next_content,
                )
                if dup is not None and dup.id != memory_id:
                    raise MemoryDuplicateError(dup.id)

            next_keywords = build_normalized_keywords(next_content, next_entities)
            return next_keywords, next_sensitivity

        try:
            updated = await self._repo.update_memory_fields(
                memory_id,
                category=request.category,
                content=request.content,
                entities=request.entities,
                is_pinned=request.is_pinned,
                status=request.status,
                expires_at=next_expiry,
                update_expires_at=update_expiry,
                trusted_context=trusted_context,
                claimed_incognito=claimed_incognito,
                approval=approval_consume,
                resolve_in_tx=_resolve_and_validate_in_tx,
                exclude_expired=True,
            )
        except ApprovalAlreadyUsedStorageError as exc:
            raise MemoryAuthorizationError(
                "One-time memory approval token has already been used.",
                code="APPROVAL_ALREADY_USED",
            ) from exc

        if updated is None:
            raise MemoryNotFoundError(memory_id)
        return memory_record_to_response(updated)

    async def delete_memory(
        self,
        memory_id: str,
        *,
        approval_token: str | None,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemoryDeleteResponse:
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )

        payload_hash = canonical_delete_payload_hash(memory_id)
        approval_consume = self._verify_approval(
            operation="delete",
            memory_id=memory_id,
            payload_hash=payload_hash,
            approval_token=approval_token,
            session_id=session_id,
        )

        try:
            deleted = await self._repo.delete_memory(
                memory_id,
                trusted_context=trusted_context,
                claimed_incognito=claimed_incognito,
                approval=approval_consume,
            )
        except ApprovalAlreadyUsedStorageError as exc:
            raise MemoryAuthorizationError(
                "One-time memory approval token has already been used.",
                code="APPROVAL_ALREADY_USED",
            ) from exc

        if not deleted:
            raise MemoryNotFoundError(memory_id)
        return MemoryDeleteResponse(id=memory_id, deleted=True)

    async def search_memories(
        self,
        request: MemorySearchRequest,
        *,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemorySearchResponse:
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        normalized_query = expand_search_query_for_fts(request.query)
        ranked = await self._repo.search_memories_fts_ranked(
            normalized_query,
            category=request.category,
            status=request.status,
            limit=request.limit,
            trusted_context=trusted_context,
            claimed_incognito=claimed_incognito,
        )
        hits = [
            MemorySearchHit(
                memory=memory_record_to_response(record),
                # SQLite FTS5 bm25() returns negative scores where more negative = better match.
                relevance_score=round(max(0.0, -raw_bm25), 4),
            )
            for record, raw_bm25 in ranked
        ]
        return MemorySearchResponse(
            query=request.query,
            items=hits,
            total_returned=len(hits),
        )
