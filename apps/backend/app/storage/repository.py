"""Database-level storage lifecycle & CRUD primitives (Stage 3 internal foundation only)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar

from app.storage.db_worker import DbWorker
from app.storage.exceptions import ApprovalAlreadyUsedStorageError, StorageError
from app.storage.fts_safety import build_safe_fts5_match_query
from app.storage.incognito import (
    IncognitoSessionRegistry,
    PersistentOperationLease,
    SessionModeSnapshot,
    TrustedSessionContext,
)
from app.storage.secret_guard import assert_no_secrets

_T = TypeVar("_T")
REINDEX_STATE_KEY = "memory_keyword_reindex_state"


@dataclass(frozen=True)
class ReindexBatchOutcome:
    """Result of one atomic BEGIN IMMEDIATE legacy keyword re-index batch."""

    scanned_rows: int
    updated_rows: int
    next_cursor_id: str
    completed: bool
    fts_repaired: bool
    processed_total: int


@dataclass(frozen=True)
class ApprovalConsumeRecord:
    """Single-use approval payload persisted inside the same transaction as memory mutations."""

    token_id: str
    operation: str
    memory_id: str | None
    payload_hash: str
    session_id: str
    expires_at_iso: str


@dataclass(frozen=True)
class CitationFreshnessRow:
    """Bounded primary-key freshness metadata for chat citations (no memory text)."""

    memory_id: str
    category: str
    updated_at: str
    pinned: bool


class _NothingModifiedRollback(Exception):
    """Internal control-flow exception ensuring clean TX rollback on 404 targets."""


def _consume_approval_in_tx(conn: sqlite3.Connection, approval: ApprovalConsumeRecord) -> None:
    """Consume single-use approval inside an active BEGIN IMMEDIATE transaction."""
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    conn.execute(
        "DELETE FROM consumed_memory_approvals WHERE julianday(expires_at) < julianday(?)",
        (now_iso,),
    )
    try:
        conn.execute(
            """
            INSERT INTO consumed_memory_approvals (
                token_id, operation, memory_id, payload_hash, session_id,
                expires_at, consumed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                approval.token_id,
                approval.operation,
                approval.memory_id,
                approval.payload_hash,
                approval.session_id,
                approval.expires_at_iso,
                now_iso,
            ),
        )
    except sqlite3.IntegrityError as exc:
        raise ApprovalAlreadyUsedStorageError(
            "One-time memory approval token has already been used."
        ) from exc


@dataclass(frozen=True)
class ConversationRecord:
    id: str
    title: str
    language_mode: str
    is_archived: bool
    message_count: int
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class MessageRecord:
    id: str
    conversation_id: str
    role: str
    content_md: str
    input_mode: str
    created_at: str


@dataclass(frozen=True)
class MemoryRecord:
    id: str
    category: str
    content: str
    keywords_normalized: str
    entities_json: str
    source_conversation_id: str | None
    is_pinned: bool
    confidence: float
    status: str
    created_at: str
    updated_at: str
    source_message_id: str | None = None
    sensitivity: str = "normal"
    approval_source: str = "user_confirmed"
    superseded_by: str | None = None
    expires_at: str | None = None
    last_recalled_at: str | None = None


_MEMORY_SELECT_COLUMNS = (
    "id, category, content, keywords_normalized, entities_json, "
    "source_conversation_id, is_pinned, confidence, status, created_at, updated_at, "
    "source_message_id, sensitivity, approval_source, superseded_by, expires_at, last_recalled_at"
)

_MEMORY_SELECT_ALIASED = (
    "m.id, m.category, m.content, m.keywords_normalized, m.entities_json, "
    "m.source_conversation_id, m.is_pinned, m.confidence, m.status, m.created_at, m.updated_at, "
    "m.source_message_id, m.sensitivity, m.approval_source, m.superseded_by, m.expires_at, "
    "m.last_recalled_at"
)


def _row_to_memory(r: tuple[object, ...]) -> MemoryRecord:
    return MemoryRecord(
        id=str(r[0]),
        category=str(r[1]),
        content=str(r[2]),
        keywords_normalized=str(r[3]),
        entities_json=str(r[4]),
        source_conversation_id=str(r[5]) if r[5] is not None else None,
        is_pinned=bool(r[6]),
        confidence=float(r[7]) if isinstance(r[7], int | float) else 1.0,
        status=str(r[8]),
        created_at=str(r[9]),
        updated_at=str(r[10]),
        source_message_id=str(r[11]) if r[11] is not None else None,
        sensitivity=str(r[12]),
        approval_source=str(r[13]),
        superseded_by=str(r[14]) if r[14] is not None else None,
        expires_at=str(r[15]) if r[15] is not None else None,
        last_recalled_at=str(r[16]) if r[16] is not None else None,
    )


class StorageRepository:
    """
    Internal parameterized SQLite repository routed strictly through DbWorker.
    Enforces secret_guard on writes and IncognitoSessionRegistry denial checks.
    """

    def __init__(
        self,
        worker: DbWorker,
        incognito_registry: IncognitoSessionRegistry | None = None,
    ) -> None:
        self._worker = worker
        self._incognito = incognito_registry or IncognitoSessionRegistry()

    @property
    def incognito_registry(self) -> IncognitoSessionRegistry:
        return self._incognito

    def _guard_session(
        self,
        *,
        trusted_context: TrustedSessionContext | None = None,
        session_id: str | None = None,
        claimed_incognito: bool = False,
    ) -> None:
        self._incognito.assert_persistence_allowed(
            trusted_context=trusted_context,
            session_id=session_id,
            claimed_incognito=claimed_incognito,
        )

    async def _execute_mutation_tx(self, fn: Callable[[sqlite3.Connection], _T]) -> _T:
        """Execute a write transaction and convert raw SQLite driver errors into StorageError."""
        try:
            return await self._worker.execute_tx(fn)
        except StorageError:
            raise
        except sqlite3.Error as exc:
            raise StorageError("Database persistence failed; transaction rolled back.") from exc

    async def create_conversation(
        self,
        *,
        title: str,
        language_mode: str = "auto",
        conversation_id: str | None = None,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
    ) -> ConversationRecord:
        cid = conversation_id or f"conv_{uuid.uuid4().hex[:16]}"
        self._guard_session(
            trusted_context=trusted_context,
            session_id=cid,
            claimed_incognito=claimed_incognito,
        )
        assert_no_secrets(title)
        now = datetime.now(UTC).isoformat()

        def _op(conn: sqlite3.Connection) -> ConversationRecord:
            conn.execute(
                """
                INSERT INTO conversations (
                    id, title, language_mode, summary_text,
                    is_archived, message_count, created_at, updated_at
                )
                VALUES (?, ?, ?, NULL, 0, 0, ?, ?)
                """,
                (cid, title, language_mode, now, now),
            )
            return ConversationRecord(
                id=cid,
                title=title,
                language_mode=language_mode,
                is_archived=False,
                message_count=0,
                created_at=now,
                updated_at=now,
            )

        return await self._worker.execute_tx(_op)

    async def append_message(
        self,
        *,
        conversation_id: str,
        role: str,
        content_md: str,
        input_mode: str = "text",
        message_id: str | None = None,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
    ) -> MessageRecord:
        self._guard_session(
            trusted_context=trusted_context,
            session_id=conversation_id,
            claimed_incognito=claimed_incognito,
        )
        assert_no_secrets(content_md)
        mid = message_id or f"msg_{uuid.uuid4().hex[:16]}"
        now = datetime.now(UTC).isoformat()

        def _op(conn: sqlite3.Connection) -> MessageRecord:
            conn.execute(
                """
                INSERT INTO messages (
                    id, conversation_id, role, content_md, input_mode,
                    citations_json, provider_meta_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, NULL, NULL, ?)
                """,
                (mid, conversation_id, role, content_md, input_mode, now),
            )
            conn.execute(
                """
                UPDATE conversations
                SET message_count = message_count + 1, updated_at = ?
                WHERE id = ?
                """,
                (now, conversation_id),
            )
            return MessageRecord(
                id=mid,
                conversation_id=conversation_id,
                role=role,
                content_md=content_md,
                input_mode=input_mode,
                created_at=now,
            )

        return await self._worker.execute_tx(_op)

    async def delete_conversation(
        self,
        conversation_id: str,
        *,
        delete_linked_memories: bool = False,
        trusted_context: TrustedSessionContext | None = None,
    ) -> bool:
        self._guard_session(trusted_context=trusted_context, session_id=conversation_id)

        def _op(conn: sqlite3.Connection) -> bool:
            if delete_linked_memories:
                conn.execute(
                    "DELETE FROM memory_items WHERE source_conversation_id = ?",
                    (conversation_id,),
                )
            cur = conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
            return cur.rowcount > 0

        return await self._worker.execute_tx(_op)

    async def list_messages(self, conversation_id: str) -> list[MessageRecord]:
        self._guard_session(session_id=conversation_id)

        def _op(conn: sqlite3.Connection) -> list[MessageRecord]:
            rows = conn.execute(
                """
                SELECT id, conversation_id, role, content_md, input_mode, created_at
                FROM messages
                WHERE conversation_id = ?
                ORDER BY created_at ASC
                """,
                (conversation_id,),
            ).fetchall()
            return [
                MessageRecord(
                    id=str(r[0]),
                    conversation_id=str(r[1]),
                    role=str(r[2]),
                    content_md=str(r[3]),
                    input_mode=str(r[4]),
                    created_at=str(r[5]),
                )
                for r in rows
            ]

        return await self._worker.execute(_op)

    async def conversation_exists(self, conversation_id: str) -> bool:
        def _op(conn: sqlite3.Connection) -> bool:
            row = conn.execute(
                "SELECT 1 FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
            return row is not None

        return await self._worker.execute(_op)

    async def message_exists(self, message_id: str, *, conversation_id: str | None = None) -> bool:
        def _op(conn: sqlite3.Connection) -> bool:
            if conversation_id is not None:
                row = conn.execute(
                    "SELECT 1 FROM messages WHERE id = ? AND conversation_id = ?",
                    (message_id, conversation_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT 1 FROM messages WHERE id = ?",
                    (message_id,),
                ).fetchone()
            return row is not None

        return await self._worker.execute(_op)

    async def consume_memory_approval(
        self,
        *,
        token_id: str,
        operation: str,
        memory_id: str | None,
        payload_hash: str,
        session_id: str,
        expires_at_iso: str,
    ) -> bool:
        """
        Atomically consume a one-time approval token inside a single-writer BEGIN IMMEDIATE
        transaction. Returns False if token_id was already consumed.
        """
        record = ApprovalConsumeRecord(
            token_id=token_id,
            operation=operation,
            memory_id=memory_id,
            payload_hash=payload_hash,
            session_id=session_id,
            expires_at_iso=expires_at_iso,
        )

        def _op(conn: sqlite3.Connection) -> bool:
            try:
                _consume_approval_in_tx(conn, record)
                return True
            except ApprovalAlreadyUsedStorageError:
                return False

        return await self._worker.execute_tx(_op)

    @staticmethod
    def find_duplicate_memory_in_conn(
        conn: sqlite3.Connection,
        *,
        category: str,
        content: str,
    ) -> MemoryRecord | None:
        """
        Check active non-expired memories in `category` for lexical duplicates using the
        (status, is_pinned, category) composite index without 17-column fetches or sorting.
        """
        normalized_target = " ".join(content.lower().split())
        norm_len = len(normalized_target)
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        rows = conn.execute(
            """
            SELECT id, content
            FROM memory_items
            WHERE status = 'active'
              AND is_pinned IN (0, 1)
              AND category = ?
              AND (expires_at IS NULL OR julianday(expires_at) > julianday(?))
            """,
            (category, now_iso),
        ).fetchall()
        matched_id: str | None = None
        for r in rows:
            raw_content = str(r[1])
            if raw_content == content:
                matched_id = str(r[0])
                break
            if raw_content.isascii() and len(raw_content) < norm_len:
                continue
            if " ".join(raw_content.lower().split()) == normalized_target:
                matched_id = str(r[0])
                break
        if matched_id is None:
            return None
        full_row = conn.execute(
            f"SELECT {_MEMORY_SELECT_COLUMNS} FROM memory_items WHERE id = ?",
            (matched_id,),
        ).fetchone()
        return _row_to_memory(full_row) if full_row else None

    async def find_duplicate_memory(self, *, category: str, content: str) -> MemoryRecord | None:
        def _op(conn: sqlite3.Connection) -> MemoryRecord | None:
            return self.find_duplicate_memory_in_conn(conn, category=category, content=content)

        return await self._worker.execute(_op)

    async def insert_memory(
        self,
        *,
        category: str,
        content: str,
        keywords_normalized: str = "",
        entities: list[str] | None = None,
        source_conversation_id: str | None = None,
        source_message_id: str | None = None,
        is_pinned: bool = False,
        confidence: float = 1.0,
        sensitivity: str = "normal",
        approval_source: str = "user_confirmed",
        expires_at: str | None = None,
        memory_id: str | None = None,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
        approval: ApprovalConsumeRecord | None = None,
        pre_approval_tx_guard: Callable[[sqlite3.Connection], None] | None = None,
        in_tx_guard: Callable[[sqlite3.Connection], None] | None = None,
        commit_lease: PersistentOperationLease | None = None,
    ) -> MemoryRecord:
        self._guard_session(
            trusted_context=trusted_context,
            session_id=source_conversation_id,
            claimed_incognito=claimed_incognito,
        )
        assert_no_secrets(content, keywords_normalized)
        mid = memory_id or f"mem_{uuid.uuid4().hex[:16]}"
        entities_json = json.dumps(entities or [])
        now = datetime.now(UTC).isoformat()

        ticket = await self._incognito.acquire_memory_mutation_gate_async(
            destructive=False,
            exclude_lease=commit_lease,
        )
        try:

            def _op(conn: sqlite3.Connection) -> MemoryRecord:
                if commit_lease is not None:
                    self._incognito.assert_persistent_lease_valid(commit_lease)
                if pre_approval_tx_guard is not None:
                    pre_approval_tx_guard(conn)
                if approval is not None:
                    _consume_approval_in_tx(conn, approval)
                if in_tx_guard is not None:
                    in_tx_guard(conn)
                conn.execute(
                    """
                    INSERT INTO memory_items (
                        id, category, content, keywords_normalized, entities_json,
                        source_conversation_id, source_message_id, is_pinned, confidence,
                        sensitivity, status, approval_source, superseded_by, expires_at,
                        created_at, updated_at, last_recalled_at
                    )
                    VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active',
                        ?, NULL, ?, ?, ?, NULL
                    )
                    """,
                    (
                        mid,
                        category,
                        content,
                        keywords_normalized,
                        entities_json,
                        source_conversation_id,
                        source_message_id,
                        1 if is_pinned else 0,
                        confidence,
                        sensitivity,
                        approval_source,
                        expires_at,
                        now,
                        now,
                    ),
                )
                self._incognito.bump_mutation_version(destructive=False)
                return MemoryRecord(
                    id=mid,
                    category=category,
                    content=content,
                    keywords_normalized=keywords_normalized,
                    entities_json=entities_json,
                    source_conversation_id=source_conversation_id,
                    is_pinned=is_pinned,
                    confidence=confidence,
                    status="active",
                    created_at=now,
                    updated_at=now,
                    source_message_id=source_message_id,
                    sensitivity=sensitivity,
                    approval_source=approval_source,
                    superseded_by=None,
                    expires_at=expires_at,
                    last_recalled_at=None,
                )

            return await self._execute_mutation_tx(_op)
        finally:
            self._incognito.release_memory_mutation_gate(ticket)

    async def list_memories(
        self,
        *,
        category: str | None = None,
        status: str | None = "active",
        limit: int = 20,
        offset: int = 0,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
    ) -> tuple[list[MemoryRecord], int]:
        self._guard_session(trusted_context=trusted_context, claimed_incognito=claimed_incognito)
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        clauses: list[str] = ["(expires_at IS NULL OR julianday(expires_at) > julianday(?))"]
        params: list[object] = [now_iso]
        if category is not None:
            clauses.append("category = ?")
            params.append(category)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where_sql = " AND ".join(clauses)

        def _op(conn: sqlite3.Connection) -> tuple[list[MemoryRecord], int]:
            total_row = conn.execute(
                f"SELECT COUNT(*) FROM memory_items WHERE {where_sql}",
                tuple(params),
            ).fetchone()
            total = int(total_row[0]) if total_row else 0
            rows = conn.execute(
                f"""
                SELECT {_MEMORY_SELECT_COLUMNS}
                FROM memory_items
                WHERE {where_sql}
                ORDER BY is_pinned DESC, updated_at DESC, id ASC
                LIMIT ? OFFSET ?
                """,
                (*params, limit, offset),
            ).fetchall()
            return [_row_to_memory(r) for r in rows], total

        return await self._worker.execute(_op)

    async def update_memory(
        self,
        memory_id: str,
        *,
        content: str,
        keywords_normalized: str | None = None,
    ) -> bool:
        updated = await self.update_memory_fields(
            memory_id,
            content=content,
            keywords_normalized=keywords_normalized,
        )
        return updated is not None

    async def update_memory_fields(
        self,
        memory_id: str,
        *,
        category: str | None = None,
        content: str | None = None,
        keywords_normalized: str | None = None,
        entities: list[str] | None = None,
        is_pinned: bool | None = None,
        sensitivity: str | None = None,
        status: str | None = None,
        expires_at: str | None = None,
        update_expires_at: bool = False,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
        approval: ApprovalConsumeRecord | None = None,
        resolve_in_tx: Callable[[sqlite3.Connection, MemoryRecord], tuple[str, str]] | None = None,
        exclude_expired: bool = False,
    ) -> MemoryRecord | None:
        """
        Update strictly permitted mutable fields in one atomic transaction (including
        optional one-time approval consumption), preserving immutable provenance.
        """
        self._guard_session(trusted_context=trusted_context, claimed_incognito=claimed_incognito)
        assert_no_secrets(content, keywords_normalized)
        now = datetime.now(UTC).isoformat()
        now_cmp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        ticket = await self._incognito.acquire_memory_mutation_gate_async(destructive=True)
        try:

            def _op(conn: sqlite3.Connection) -> MemoryRecord:
                if approval is not None:
                    _consume_approval_in_tx(conn, approval)

                if exclude_expired:
                    existing_row = conn.execute(
                        f"""
                        SELECT {_MEMORY_SELECT_COLUMNS}
                        FROM memory_items
                        WHERE id = ?
                          AND (expires_at IS NULL OR julianday(expires_at) > julianday(?))
                        """,
                        (memory_id, now_cmp),
                    ).fetchone()
                else:
                    existing_row = conn.execute(
                        f"SELECT {_MEMORY_SELECT_COLUMNS} FROM memory_items WHERE id = ?",
                        (memory_id,),
                    ).fetchone()

                if not existing_row:
                    raise _NothingModifiedRollback()

                existing = _row_to_memory(existing_row)
                resolved_kw = keywords_normalized
                resolved_sens = sensitivity
                if resolve_in_tx is not None:
                    resolved_kw, resolved_sens = resolve_in_tx(conn, existing)

                next_category = category if category is not None else existing.category
                next_content = content if content is not None else existing.content
                next_kw = resolved_kw if resolved_kw is not None else existing.keywords_normalized
                next_entities = (
                    json.dumps(entities) if entities is not None else existing.entities_json
                )
                next_pinned = is_pinned if is_pinned is not None else existing.is_pinned
                next_sensitivity = (
                    resolved_sens if resolved_sens is not None else existing.sensitivity
                )
                next_status = status if status is not None else existing.status
                next_expires = expires_at if update_expires_at else existing.expires_at

                conn.execute(
                    """
                    UPDATE memory_items
                    SET category = ?, content = ?, keywords_normalized = ?, entities_json = ?,
                        is_pinned = ?, sensitivity = ?, status = ?, expires_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        next_category,
                        next_content,
                        next_kw,
                        next_entities,
                        1 if next_pinned else 0,
                        next_sensitivity,
                        next_status,
                        next_expires,
                        now,
                        memory_id,
                    ),
                )
                row = conn.execute(
                    f"SELECT {_MEMORY_SELECT_COLUMNS} FROM memory_items WHERE id = ?",
                    (memory_id,),
                ).fetchone()
                if not row:
                    raise _NothingModifiedRollback()
                self._incognito.bump_mutation_version(destructive=True)
                return _row_to_memory(row)

            try:
                return await self._execute_mutation_tx(_op)
            except _NothingModifiedRollback:
                return None
        finally:
            self._incognito.release_memory_mutation_gate(ticket)

    async def delete_memory(
        self,
        memory_id: str,
        *,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
        approval: ApprovalConsumeRecord | None = None,
    ) -> bool:
        self._guard_session(trusted_context=trusted_context, claimed_incognito=claimed_incognito)

        ticket = await self._incognito.acquire_memory_mutation_gate_async(destructive=True)
        try:

            def _op(conn: sqlite3.Connection) -> bool:
                if approval is not None:
                    _consume_approval_in_tx(conn, approval)
                cur = conn.execute("DELETE FROM memory_items WHERE id = ?", (memory_id,))
                if cur.rowcount == 0:
                    raise _NothingModifiedRollback()
                self._incognito.bump_mutation_version(destructive=True)
                return True

            try:
                return await self._execute_mutation_tx(_op)
            except _NothingModifiedRollback:
                return False
        finally:
            self._incognito.release_memory_mutation_gate(ticket)

    async def search_memories_fts(
        self,
        query: str,
        *,
        limit: int = 10,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
    ) -> list[MemoryRecord]:
        ranked = await self.search_memories_fts_ranked(
            query,
            limit=limit,
            trusted_context=trusted_context,
            claimed_incognito=claimed_incognito,
        )
        return [item for item, _score in ranked]

    async def search_memories_fts_ranked(
        self,
        query: str,
        *,
        category: str | None = None,
        status: str | None = "active",
        sensitivity: str | None = None,
        limit: int = 10,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
    ) -> list[tuple[MemoryRecord, float]]:
        self._guard_session(trusted_context=trusted_context, claimed_incognito=claimed_incognito)
        match_expr = build_safe_fts5_match_query(query)
        if not match_expr:
            return []

        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        clauses = [
            "memory_fts MATCH ?",
            "(m.expires_at IS NULL OR julianday(m.expires_at) > julianday(?))",
        ]
        params: list[object] = [match_expr, now_iso]
        if category is not None:
            clauses.append("m.category = ?")
            params.append(category)
        if status is not None:
            clauses.append("m.status = ?")
            params.append(status)
        if sensitivity is not None:
            clauses.append("m.sensitivity = ?")
            params.append(sensitivity)
        where_sql = " AND ".join(clauses)

        def _op(conn: sqlite3.Connection) -> list[tuple[MemoryRecord, float]]:
            rows = conn.execute(
                f"""
                SELECT {_MEMORY_SELECT_ALIASED}, bm25(memory_fts) AS rank_score
                FROM memory_fts AS f
                JOIN memory_items AS m ON m.rowid = f.rowid
                WHERE {where_sql}
                ORDER BY rank_score ASC, m.is_pinned DESC, m.updated_at DESC
                LIMIT ?
                """,
                (*params, max(1, min(limit, 50))),
            ).fetchall()
            out: list[tuple[MemoryRecord, float]] = []
            for r in rows:
                record = _row_to_memory(r[:-1])
                raw_bm25 = float(r[-1]) if isinstance(r[-1], int | float) else 0.0
                out.append((record, raw_bm25))
            return out

        return await self._worker.execute(_op)

    async def list_pinned_active_memories(
        self,
        *,
        sensitivity: str = "normal",
        limit: int = 10,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
    ) -> list[MemoryRecord]:
        """Fetch bounded active non-expired pinned candidates filtered by sensitivity."""
        self._guard_session(trusted_context=trusted_context, claimed_incognito=claimed_incognito)
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        capped_limit = max(1, min(limit, 10))

        def _op(conn: sqlite3.Connection) -> list[MemoryRecord]:
            rows = conn.execute(
                f"""
                SELECT {_MEMORY_SELECT_COLUMNS}
                FROM memory_items
                WHERE status = 'active'
                  AND is_pinned = 1
                  AND sensitivity = ?
                  AND (expires_at IS NULL OR julianday(expires_at) > julianday(?))
                ORDER BY updated_at DESC, id ASC
                LIMIT ?
                """,
                (sensitivity, now_iso, capped_limit),
            ).fetchall()
            return [_row_to_memory(r) for r in rows]

        return await self._worker.execute(_op)

    async def revalidate_citations(
        self,
        candidate_items: Sequence[tuple[str, str, str]],
        *,
        lease: PersistentOperationLease,
    ) -> dict[str, CitationFreshnessRow]:
        """
        Bounded primary-key freshness revalidation for candidate citations (max 5 IDs),
        executed on DbWorker while holding an active `terminal_deliver` lease.
        """
        capped = list(candidate_items[:5])
        if not capped:
            return {}
        unique_ids = list(dict.fromkeys(mid for mid, _cat, _upd in capped if mid))
        if not unique_ids:
            return {}
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        placeholders = ", ".join("?" for _ in unique_ids)

        def _op(conn: sqlite3.Connection) -> dict[str, CitationFreshnessRow]:
            self._incognito.assert_persistent_lease_valid(lease)
            rows = conn.execute(
                f"""
                SELECT id, category, updated_at, is_pinned
                FROM memory_items
                WHERE id IN ({placeholders})
                  AND +status = 'active'
                  AND sensitivity = 'normal'
                  AND (expires_at IS NULL OR julianday(expires_at) > julianday(?))
                """,
                (*unique_ids, now_iso),
            ).fetchall()
            out: dict[str, CitationFreshnessRow] = {}
            for row in rows:
                mid = str(row[0])
                out[mid] = CitationFreshnessRow(
                    memory_id=mid,
                    category=str(row[1]),
                    updated_at=str(row[2]),
                    pinned=bool(row[3]),
                )
            return out

        return await self._worker.execute(_op)

    async def touch_last_recalled_at(
        self,
        memory_ids: list[str],
        *,
        snapshot: SessionModeSnapshot | None = None,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
    ) -> int:
        """Update last_recalled_at asynchronously after prompt retrieval (non-Incognito only)."""
        self._guard_session(trusted_context=trusted_context, claimed_incognito=claimed_incognito)
        unique_ids = list(dict.fromkeys(mid for mid in memory_ids if mid))
        if not unique_ids:
            return 0
        now_iso = datetime.now(UTC).isoformat()
        placeholders = ", ".join("?" for _ in unique_ids)

        def _op(conn: sqlite3.Connection) -> int:
            if snapshot is not None:
                self._incognito.assert_snapshot_valid_for_persistence(snapshot)
                if not self._incognito.is_snapshot_policy_current(snapshot):
                    return 0
            cur = conn.execute(
                f"""
                UPDATE memory_items
                SET last_recalled_at = ?
                WHERE id IN ({placeholders}) AND status = 'active'
                """,
                (now_iso, *unique_ids),
            )
            return max(0, cur.rowcount)

        return await self._execute_mutation_tx(_op)

    async def get_memory(
        self,
        memory_id: str,
        *,
        trusted_context: TrustedSessionContext | None = None,
        claimed_incognito: bool = False,
        include_expired: bool = False,
    ) -> MemoryRecord | None:
        self._guard_session(trusted_context=trusted_context, claimed_incognito=claimed_incognito)
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        def _op(conn: sqlite3.Connection) -> MemoryRecord | None:
            if include_expired:
                r = conn.execute(
                    f"SELECT {_MEMORY_SELECT_COLUMNS} FROM memory_items WHERE id = ?",
                    (memory_id,),
                ).fetchone()
            else:
                r = conn.execute(
                    f"""
                    SELECT {_MEMORY_SELECT_COLUMNS}
                    FROM memory_items
                    WHERE id = ? AND (expires_at IS NULL OR julianday(expires_at) > julianday(?))
                    """,
                    (memory_id, now_iso),
                ).fetchone()
            return _row_to_memory(r) if r else None

        return await self._worker.execute(_op)

    async def get_setting(self, key: str) -> str | None:
        def _op(conn: sqlite3.Connection) -> str | None:
            row = conn.execute(
                "SELECT value_json FROM user_settings WHERE key = ?",
                (key,),
            ).fetchone()
            return str(row[0]) if row else None

        return await self._worker.execute(_op)

    async def get_setting_with_lease(
        self,
        key: str,
        *,
        lease: PersistentOperationLease,
    ) -> tuple[str, str] | None:
        """
        Read `(value_json, updated_at)` strictly after verifying an active Normal-mode
        PersistentOperationLease on the DbWorker thread.
        """

        def _op(conn: sqlite3.Connection) -> tuple[str, str] | None:
            self._incognito.assert_persistent_lease_valid(lease)
            row = conn.execute(
                "SELECT value_json, updated_at FROM user_settings WHERE key = ?",
                (key,),
            ).fetchone()
            return (str(row[0]), str(row[1])) if row else None

        return await self._worker.execute(_op)

    async def update_setting_atomic_with_lease(
        self,
        key: str,
        *,
        lease: PersistentOperationLease,
        merge_fn: Callable[[str | None], str],
    ) -> tuple[str, str]:
        """
        Execute read-modify-write inside one BEGIN IMMEDIATE transaction after verifying
        the active PersistentOperationLease and checking secret guards.
        """

        def _tx(conn: sqlite3.Connection) -> tuple[str, str]:
            self._incognito.assert_persistent_lease_valid(lease)
            row = conn.execute(
                "SELECT value_json FROM user_settings WHERE key = ?",
                (key,),
            ).fetchone()
            existing_raw = str(row[0]) if row else None
            merged_json = merge_fn(existing_raw)
            assert_no_secrets(key, merged_json)
            updated_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            conn.execute(
                """
                INSERT INTO user_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, merged_json, updated_at),
            )
            self._incognito.bump_policy_version(lease)
            return merged_json, updated_at

        return await self._execute_mutation_tx(_tx)

    async def set_setting(self, key: str, value_json: str) -> None:
        assert_no_secrets(key, value_json)
        now = datetime.now(UTC).isoformat()

        def _op(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO user_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, value_json, now),
            )

        await self._worker.execute_tx(_op)

    async def get_reindex_checkpoint_raw(self) -> str | None:
        """Read internal keyword re-index checkpoint JSON without mutating state."""
        return await self.get_setting(REINDEX_STATE_KEY)

    async def has_any_memory_items(self) -> bool:
        """Return True iff at least one row exists in memory_items (O(1) PK check)."""

        def _op(conn: sqlite3.Connection) -> bool:
            return conn.execute("SELECT 1 FROM memory_items LIMIT 1").fetchone() is not None

        return await self._worker.execute(_op)

    async def repair_fts_with_lease(
        self,
        *,
        lease: PersistentOperationLease,
    ) -> bool:
        """
        Detect missing, orphan, duplicate, or corrupted FTS5 entries via `integrity-check`,
        `memory_fts_docsize` rowset parity, and `fts5vocab` offset uniqueness. Repairs
        idempotently via `rebuild` only when inconsistency is found.
        """
        if lease.operation_type != "memory_reindex":
            raise StorageError("repair_fts_with_lease requires a valid memory_reindex lease.")

        def _op(conn: sqlite3.Connection) -> bool:
            self._incognito.assert_persistent_lease_valid(lease)
            conn.execute("BEGIN IMMEDIATE;")
            try:
                self._incognito.assert_persistent_lease_valid(lease)
                needs_rebuild = False
                try:
                    conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('integrity-check');")
                except sqlite3.DatabaseError:
                    needs_rebuild = True
                if not needs_rebuild:
                    missing = conn.execute(
                        "SELECT 1 FROM memory_items m "
                        "LEFT JOIN memory_fts_docsize d ON d.id = m.rowid "
                        "WHERE d.id IS NULL LIMIT 1"
                    ).fetchone()
                    orphan = conn.execute(
                        "SELECT 1 FROM memory_fts_docsize d "
                        "LEFT JOIN memory_items m ON m.rowid = d.id "
                        "WHERE m.rowid IS NULL LIMIT 1"
                    ).fetchone()
                    if missing is not None or orphan is not None:
                        needs_rebuild = True
                if not needs_rebuild:
                    conn.execute(
                        "CREATE VIRTUAL TABLE temp._saarthi_fts_audit "
                        "USING fts5vocab('main', 'memory_fts', 'instance');"
                    )
                    try:
                        dup = conn.execute(
                            "SELECT 1 FROM temp._saarthi_fts_audit "
                            "GROUP BY doc, col, offset HAVING COUNT(*) > 1 LIMIT 1"
                        ).fetchone()
                        if dup is not None:
                            needs_rebuild = True
                    finally:
                        conn.execute("DROP TABLE IF EXISTS temp._saarthi_fts_audit;")
                if needs_rebuild:
                    conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('rebuild');")
                    conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('integrity-check');")
                conn.execute("COMMIT;")
                return needs_rebuild
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        return await self._worker.execute(_op)

    async def run_reindex_batch_with_lease(
        self,
        *,
        cursor_id: str,
        batch_size: int,
        target_version: int,
        prior_processed_rows: int,
        lease: PersistentOperationLease,
        build_keywords_fn: Callable[[str, list[str]], str],
        verify_fts_on_complete: bool = True,
    ) -> ReindexBatchOutcome:
        """
        Execute one bounded, atomic BEGIN IMMEDIATE re-index batch across ALL memory_items
        rows (`id > cursor_id ORDER BY id ASC LIMIT batch_size`), updating ONLY
        `keywords_normalized` (syncing `memory_fts` via trg_memory_au) alongside checkpoint.
        Detects missing docsize rows or pre-existing FTS keyword desync and rebuilds safely.
        """
        if lease.operation_type != "memory_reindex":
            raise StorageError("Invalid lease operation_type for memory re-index batch.")
        capped_batch = max(1, min(int(batch_size), 500))

        def _extract_ascii_probe_token(raw_kw: str) -> str | None:
            for part in raw_kw.replace("_", " ").split():
                if len(part) >= 2 and part.isascii() and part.isalnum():
                    return part.lower()
            return None

        def _op(conn: sqlite3.Connection) -> ReindexBatchOutcome:
            self._incognito.assert_persistent_lease_valid(lease)
            conn.execute("BEGIN IMMEDIATE;")
            try:
                self._incognito.assert_persistent_lease_valid(lease)
                rows = conn.execute(
                    """
                    SELECT rowid, id, content, entities_json, keywords_normalized
                    FROM memory_items
                    WHERE id > ?
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (cursor_id, capped_batch),
                ).fetchall()

                fts_repaired = False
                if rows:
                    rowids = [int(r[0]) for r in rows]
                    ph = ", ".join("?" for _ in rowids)
                    doc_cnt_row = conn.execute(
                        f"SELECT COUNT(*) FROM memory_fts_docsize WHERE id IN ({ph})",
                        tuple(rowids),
                    ).fetchone()
                    if not doc_cnt_row or int(doc_cnt_row[0]) != len(rowids):
                        fts_repaired = True
                    else:
                        for rowid, _rid, _rc, _re, raw_old_kw in rows:
                            probe = _extract_ascii_probe_token(str(raw_old_kw))
                            if probe is not None:
                                match_ok = conn.execute(
                                    "SELECT 1 FROM memory_fts WHERE rowid = ? "
                                    "AND memory_fts MATCH ?",
                                    (int(rowid), f'keywords_normalized : "{probe}"'),
                                ).fetchone()
                                if match_ok is None:
                                    fts_repaired = True
                                    break

                updates: list[tuple[str, str]] = []
                for _rowid, rid, raw_content, raw_entities, raw_old_kw in rows:
                    entities: list[str] = []
                    if isinstance(raw_entities, str) and raw_entities:
                        try:
                            parsed = json.loads(raw_entities)
                            if isinstance(parsed, list):
                                entities = [str(item) for item in parsed]
                        except ValueError:
                            entities = []
                    new_kw = build_keywords_fn(str(raw_content), entities)
                    if new_kw != str(raw_old_kw):
                        updates.append((new_kw, str(rid)))

                if updates:
                    try:
                        conn.executemany(
                            "UPDATE memory_items SET keywords_normalized = ? WHERE id = ?",
                            updates,
                        )
                    except sqlite3.DatabaseError:
                        conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('rebuild');")
                        conn.executemany(
                            "UPDATE memory_items SET keywords_normalized = ? WHERE id = ?",
                            updates,
                        )
                        fts_repaired = True

                next_cursor = str(rows[-1][1]) if rows else cursor_id
                if len(rows) < capped_batch:
                    has_more = (
                        conn.execute(
                            "SELECT 1 FROM memory_items WHERE id > ? LIMIT 1",
                            (next_cursor,),
                        ).fetchone()
                        is not None
                    )
                    completed = not has_more
                else:
                    completed = False

                if fts_repaired:
                    conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('rebuild');")
                    conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('integrity-check');")
                elif completed and verify_fts_on_complete:
                    try:
                        conn.execute(
                            "INSERT INTO memory_fts(memory_fts) VALUES('integrity-check');"
                        )
                        missing = conn.execute(
                            "SELECT 1 FROM memory_items m "
                            "LEFT JOIN memory_fts_docsize d ON d.id = m.rowid "
                            "WHERE d.id IS NULL LIMIT 1"
                        ).fetchone()
                        orphan = conn.execute(
                            "SELECT 1 FROM memory_fts_docsize d "
                            "LEFT JOIN memory_items m ON m.rowid = d.id "
                            "WHERE m.rowid IS NULL LIMIT 1"
                        ).fetchone()
                        if missing is not None or orphan is not None:
                            raise sqlite3.DatabaseError("FTS5 docsize parity mismatch.")
                    except sqlite3.DatabaseError:
                        conn.execute("INSERT INTO memory_fts(memory_fts) VALUES('rebuild');")
                        conn.execute(
                            "INSERT INTO memory_fts(memory_fts) VALUES('integrity-check');"
                        )
                        fts_repaired = True

                processed_total = max(0, int(prior_processed_rows)) + len(rows)
                persisted_cursor = "" if completed else next_cursor
                now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                checkpoint_json = json.dumps(
                    {
                        "target_version": int(target_version),
                        "completed": completed,
                        "cursor_id": persisted_cursor,
                        "processed_rows": processed_total,
                        "updated_at": now_iso,
                    },
                    separators=(",", ":"),
                )
                conn.execute(
                    """
                    INSERT INTO user_settings (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (REINDEX_STATE_KEY, checkpoint_json, now_iso),
                )
                conn.execute("COMMIT;")
                return ReindexBatchOutcome(
                    scanned_rows=len(rows),
                    updated_rows=len(updates),
                    next_cursor_id=persisted_cursor,
                    completed=completed,
                    fts_repaired=fts_repaired,
                    processed_total=processed_total,
                )
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        return await self._worker.execute(_op)

    async def checkpoint_wal(self) -> None:
        """Flush WAL frames cleanly back into main database file."""

        def _op(conn: sqlite3.Connection) -> None:
            if not self._worker.paths.is_memory:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

        await self._worker.execute(_op)

    async def clear_all_data_internal(self, *, remove_backups: bool = True) -> dict[str, int]:
        """
        Internal database-level clear-all primitive (NOT exposed via public HTTP/IPC in Stage 3).
        Atomically deletes all persisted rows in one transaction, clears Incognito RAM registry,
        checkpoints WAL, runs VACUUM, and removes pre-migration backup files when requested.
        """
        incognito_cleared = self._incognito.clear_all()

        ticket = await self._incognito.acquire_memory_mutation_gate_async(destructive=True)
        try:

            def _delete_tx(conn: sqlite3.Connection) -> dict[str, int]:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    msg_del = conn.execute("DELETE FROM messages").rowcount
                    mem_del = conn.execute("DELETE FROM memory_items").rowcount
                    conv_del = conn.execute("DELETE FROM conversations").rowcount
                    cfg_del = conn.execute("DELETE FROM user_settings").rowcount
                    self._incognito.bump_mutation_version(destructive=True)
                    conn.execute("COMMIT;")
                    return {
                        "messages_deleted": max(0, msg_del),
                        "memories_deleted": max(0, mem_del),
                        "conversations_deleted": max(0, conv_del),
                        "settings_deleted": max(0, cfg_del),
                        "incognito_cleared": incognito_cleared,
                    }
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise

            counts = await self._worker.execute(_delete_tx)

            def _reclaim(conn: sqlite3.Connection) -> None:
                if not self._worker.paths.is_memory:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn.execute("VACUUM;")
                if not self._worker.paths.is_memory:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

            await self._worker.execute(_reclaim)
        finally:
            self._incognito.release_memory_mutation_gate(ticket)

        backups_removed = 0
        backups_dir: Path | None = self._worker.paths.backups_dir
        if remove_backups and backups_dir is not None and backups_dir.is_dir():
            for item in backups_dir.glob("*.db"):
                item.unlink(missing_ok=True)
                backups_removed += 1
        counts["backups_removed"] = backups_removed
        return counts
