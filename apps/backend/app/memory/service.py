"""Backend-owned Memory Service coordinating validation, consent, Incognito, and storage."""

from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Literal

from app.memory.exceptions import (
    MemoryAuthorizationError,
    MemoryDuplicateError,
    MemoryNotFoundError,
    MemoryValidationError,
)
from app.memory.normalizer import (
    build_normalized_keywords,
    expand_search_query_for_fts,
)
from app.memory.schemas import (
    MemoryCreateRequest,
    MemoryDeleteResponse,
    MemoryListResponse,
    MemoryResponse,
    MemoryRetentionPolicy,
    MemorySearchHit,
    MemorySearchRequest,
    MemorySearchResponse,
    MemoryUpdateRequest,
    memory_record_to_response,
)
from app.memory.sensitive_guard import validate_memory_content_safety
from app.storage.exceptions import StorageAccessDeniedError
from app.storage.incognito import TrustedSessionContext
from app.storage.repository import StorageRepository

MemoryMainActionHeader = Literal["user_confirmed", "manual_create", "auto_preference"]
_POLICY_SETTINGS_KEY = "memory_retention_policy"


def _validate_iso_timestamp_if_set(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MemoryValidationError(
            "expires_at must be a valid ISO-8601 timestamp string."
        ) from exc
    return cleaned


class MemoryService:
    """
    Domain service governing Memory CRUD, Hinglish-aware FTS5 search, consent enforcement,
    secret/sensitive filtering, and fail-closed Incognito session isolation.
    """

    def __init__(self, repository: StorageRepository) -> None:
        self._repo = repository

    async def get_retention_policy(self) -> MemoryRetentionPolicy:
        raw = await self._repo.get_setting(_POLICY_SETTINGS_KEY)
        if not raw:
            return MemoryRetentionPolicy()
        try:
            return MemoryRetentionPolicy.model_validate(json.loads(raw))
        except Exception:
            return MemoryRetentionPolicy()

    async def set_retention_policy(self, policy: MemoryRetentionPolicy) -> MemoryRetentionPolicy:
        await self._repo.set_setting(_POLICY_SETTINGS_KEY, policy.model_dump_json())
        return policy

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

    async def _enforce_create_authorization(
        self,
        request: MemoryCreateRequest,
        *,
        main_action_header: str | None,
    ) -> None:
        if main_action_header not in ("user_confirmed", "manual_create", "auto_preference"):
            raise MemoryAuthorizationError(
                "Permanent memory creation requires trusted Main-boundary consent action header.",
                code="MISSING_MAIN_AUTHORIZATION",
            )

        policy = await self.get_retention_policy()
        if not policy.memory_enabled:
            raise MemoryAuthorizationError(
                "Long-term memory is currently disabled in user consent settings.",
                code="MEMORY_DISABLED",
            )

        approval = request.authorization.approval_source
        if approval == "auto_preference":
            if main_action_header != "auto_preference":
                raise MemoryAuthorizationError("Mismatched auto_preference authorization action.")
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

        # 'user_confirmed' and 'manual' require explicit confirmation + matching Main header
        expected_headers = (
            ("user_confirmed",)
            if approval == "user_confirmed"
            else ("manual_create", "user_confirmed")
        )
        if (
            main_action_header not in expected_headers
            or not request.authorization.explicit_user_confirmed
        ):
            raise MemoryAuthorizationError(
                "Permanent memory creation requires explicit user confirmation.",
                code="EXPLICIT_CONFIRMATION_REQUIRED",
            )

    async def create_memory(
        self,
        request: MemoryCreateRequest,
        *,
        main_action_header: str | None,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemoryResponse:
        self._assert_not_incognito(
            session_id=session_id or request.source_conversation_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        await self._enforce_create_authorization(request, main_action_header=main_action_header)

        is_auto = request.authorization.approval_source == "auto_preference"
        validate_memory_content_safety(
            content=request.content,
            entities=request.entities,
            sensitive_consent_acknowledged=request.authorization.sensitive_consent_acknowledged,
            is_auto_capture=is_auto,
        )

        validated_expiry = _validate_iso_timestamp_if_set(request.expires_at)

        if request.source_conversation_id is not None:
            exists = await self._repo.conversation_exists(request.source_conversation_id)
            if not exists:
                raise MemoryValidationError(
                    f"Referenced source conversation '{request.source_conversation_id}' "
                    "does not exist.",
                    code="INVALID_SOURCE_CONVERSATION",
                )

        duplicate = await self._repo.find_duplicate_memory(
            category=request.category,
            content=request.content,
        )
        if duplicate is not None:
            raise MemoryDuplicateError(duplicate.id)

        keywords = build_normalized_keywords(request.content, request.entities)
        record = await self._repo.insert_memory(
            category=request.category,
            content=request.content,
            keywords_normalized=keywords,
            entities=request.entities,
            source_conversation_id=request.source_conversation_id,
            source_message_id=request.source_message_id,
            is_pinned=request.is_pinned,
            confidence=request.confidence,
            sensitivity="normal",
            approval_source=request.authorization.approval_source,
            expires_at=validated_expiry,
            trusted_context=trusted_context,
            claimed_incognito=claimed_incognito,
        )
        return memory_record_to_response(record)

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
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemoryResponse:
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        existing = await self._repo.get_memory(
            memory_id,
            trusted_context=trusted_context,
            claimed_incognito=claimed_incognito,
        )
        if existing is None:
            raise MemoryNotFoundError(memory_id)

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

        validate_memory_content_safety(
            content=next_content,
            entities=next_entities,
            sensitive_consent_acknowledged=request.sensitive_consent_acknowledged,
            is_auto_capture=False,
        )

        if request.content is not None or request.category is not None:
            dup = await self._repo.find_duplicate_memory(
                category=next_category,
                content=next_content,
            )
            if dup is not None and dup.id != memory_id:
                raise MemoryDuplicateError(dup.id)

        next_keywords = build_normalized_keywords(next_content, next_entities)
        update_expiry = request.clear_expires_at or request.expires_at is not None
        next_expiry = (
            None if request.clear_expires_at else _validate_iso_timestamp_if_set(request.expires_at)
        )

        updated = await self._repo.update_memory_fields(
            memory_id,
            category=request.category,
            content=request.content,
            keywords_normalized=next_keywords,
            entities=request.entities,
            is_pinned=request.is_pinned,
            status=request.status,
            expires_at=next_expiry,
            update_expires_at=update_expiry,
            trusted_context=trusted_context,
            claimed_incognito=claimed_incognito,
        )
        if updated is None:
            raise MemoryNotFoundError(memory_id)
        return memory_record_to_response(updated)

    async def delete_memory(
        self,
        memory_id: str,
        *,
        session_id: str | None = None,
        claimed_incognito: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> MemoryDeleteResponse:
        self._assert_not_incognito(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            trusted_context=trusted_context,
        )
        deleted = await self._repo.delete_memory(
            memory_id,
            trusted_context=trusted_context,
            claimed_incognito=claimed_incognito,
        )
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
