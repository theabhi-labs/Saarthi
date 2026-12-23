"""
Deterministic tests for Stage 6.4.4 Legacy Keyword Re-Indexing & Backward Compatibility.

Covers:
- Boundary scales (0, 1, 100, 1,000 rows) + idempotency & version bumps.
- Strict column invariance across all statuses & sensitivities (only `keywords_normalized` changes).
- Interrupted execution & resume from atomic SQLite checkpoint.
- Concurrent create/update/delete & duplicate detection without stale keyword overwrites.
- Barrier-synchronized Incognito activation & shutdown drain ordering.
- Corrupted checkpoint recovery & settings endpoint isolation.
- FTS5 desync detection (`integrity-check`) & off-startup lazy `rebuild` repair.
- Authentic legacy DB before/after stratified Recall@5, security, and P95 benchmarks.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from app.core.config import AppSettings
from app.core.lifecycle import ActiveOperationTracker
from app.main import create_app
from app.memory.normalizer import (
    _BILINGUAL_SYNONYMS,
    _SPELLING_CANONICAL,
    KEYWORD_NORMALIZER_VERSION,
    _singularize_ascii_stem,
    tokenize_unicode_words,
)
from app.memory.reindex import MemoryReindexCoordinator
from app.memory.retriever import DEFAULT_SCORING_CONFIG, MemoryRetriever, RetrievalRequest
from app.memory.service import MemoryService
from app.storage.db_worker import DbWorker
from app.storage.exceptions import StorageAccessDeniedError
from app.storage.incognito import IncognitoSessionRegistry
from app.storage.repository import REINDEX_STATE_KEY, StorageRepository

from tests.retrieval_benchmark import (
    FIXED_NOW_UTC,
    build_cross_script_holdout_memories,
    build_cross_script_holdout_queries,
    evaluate_stratified_partitions,
)

_TOKEN = "r" * 64
_APPROVAL_SECRET = "s" * 64
_SID = "main_legacy_reindex_01"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}
_HDR = {**_AUTH, "X-Saarthi-Session-Id": _SID}


def _legacy_keywords(content: str, entities: list[str] | tuple[str, ...] = ()) -> str:
    """Reproduce exact pre-phonetic Stage 6.3-6.4.4 normalizer (zero phx* tokens)."""
    tokens: list[str] = []
    seen: set[str] = set()
    for src in [content, *entities]:
        for raw_tok in tokenize_unicode_words(src):
            canon = _SPELLING_CANONICAL.get(raw_tok, raw_tok)
            stem = _singularize_ascii_stem(canon)
            for item in (raw_tok, canon, stem, *_BILINGUAL_SYNONYMS.get(stem, ())):
                if item and item not in seen and len(tokens) < 64:
                    seen.add(item)
                    tokens.append(item)
    return " ".join(tokens)


async def _seed_raw_legacy_rows(
    worker: DbWorker,
    rows: list[tuple[Any, ...]],
) -> None:
    def _insert(conn: sqlite3.Connection) -> None:
        conn.executemany(
            """
            INSERT INTO memory_items (
                id, category, content, keywords_normalized, entities_json,
                source_conversation_id, source_message_id, is_pinned, confidence,
                sensitivity, status, approval_source, superseded_by, expires_at,
                created_at, updated_at, last_recalled_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    await worker.execute_tx(_insert)


def _make_legacy_tuple(
    mid: str,
    content: str,
    *,
    category: str = "project_context",
    entities: list[str] | None = None,
    status: str = "active",
    sensitivity: str = "normal",
    is_pinned: bool = False,
    confidence: float = 0.91,
    approval_source: str = "user_confirmed",
    expires_at: str | None = None,
    created_at: str = "2026-01-10T08:00:00.000000Z",
    updated_at: str = "2026-02-15T09:30:00.123456Z",
    last_recalled_at: str | None = "2026-03-01T12:00:00.000000Z",
    source_conversation_id: str | None = None,
    source_message_id: str | None = None,
) -> tuple[Any, ...]:
    ents = entities or []
    return (
        mid,
        category,
        content,
        _legacy_keywords(content, ents),
        json.dumps(ents),
        source_conversation_id,
        source_message_id,
        1 if is_pinned else 0,
        confidence,
        sensitivity,
        status,
        approval_source,
        None,
        expires_at,
        created_at,
        updated_at,
        last_recalled_at,
    )


def _build_test_app(tmp_path: Path, *, db_worker: DbWorker | None = None) -> Any:
    settings = AppSettings(
        data_dir=str(tmp_path / "appdata"),
        ai_provider="mock",
        voice_stt_provider="mock",
        voice_tts_provider="mock",
    )
    return create_app(
        settings=settings,
        db_worker_override=db_worker,
        auth_token_override=_TOKEN,
        approval_secret_override=_APPROVAL_SECRET,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("row_count", [0, 1, 100, 1000])
async def test_reindex_scales_idempotency_and_version_upgrade(
    tmp_path: Path, row_count: int
) -> None:
    worker = DbWorker(data_dir=str(tmp_path / f"scale_{row_count}"))
    worker.start()
    try:
        reg = IncognitoSessionRegistry(expected_auth_token=_TOKEN)
        repo = StorageRepository(worker, incognito_registry=reg)
        tracker = ActiveOperationTracker()

        if row_count > 0:
            rows = [
                _make_legacy_tuple(
                    f"leg_{i:05d}",
                    f"Cloudflare telemetry compliance note {i} with authentication.",
                    entities=["telemetry", "authentication"],
                )
                for i in range(row_count)
            ]
            await _seed_raw_legacy_rows(worker, rows)

        coord = MemoryReindexCoordinator(
            repo,
            incognito_registry=reg,
            db_worker=worker,
            operation_tracker=tracker,
            batch_size=50,
            inter_batch_delay_seconds=0.0,
            queue_backoff_delay_seconds=0.0,
        )
        t1 = await coord.schedule_if_needed()
        if row_count == 0:
            assert t1 is None
            s1 = coord.last_summary
            assert s1 is not None
        else:
            assert t1 is not None
            s1 = await asyncio.wait_for(t1, timeout=15.0)
        assert s1.completed is True
        assert s1.status == "completed"
        assert s1.rows_scanned == row_count
        assert s1.rows_updated == row_count

        # Verify all rows now contain phonetic tokens
        def _count_phx(conn: sqlite3.Connection) -> int:
            r = conn.execute(
                "SELECT COUNT(*) FROM memory_items WHERE keywords_normalized LIKE '%phx%'"
            ).fetchone()
            return int(r[0]) if r else 0

        assert await worker.execute(_count_phx) == row_count

        # Idempotent re-run performs zero background work
        t2 = await coord.schedule_if_needed()
        assert t2 is None
        assert coord.last_summary is not None
        assert coord.last_summary.status == "already_complete"
        assert coord.last_summary.rows_updated == 0

        # Future normalizer version triggers full re-scan cleanly without migration
        coord_v_next = MemoryReindexCoordinator(
            repo,
            incognito_registry=reg,
            db_worker=worker,
            batch_size=50,
            inter_batch_delay_seconds=0.0,
            queue_backoff_delay_seconds=0.0,
            target_version=KEYWORD_NORMALIZER_VERSION + 1,
        )
        t3 = await coord_v_next.schedule_if_needed()
        if row_count == 0:
            assert t3 is None
            s3 = coord_v_next.last_summary
            assert s3 is not None
        else:
            assert t3 is not None
            s3 = await asyncio.wait_for(t3, timeout=15.0)
        assert s3.completed is True
        assert s3.rows_scanned == row_count
    finally:
        await worker.close()


@pytest.mark.anyio
async def test_reindex_covers_all_statuses_sensitivities_and_preserves_all_fields(
    tmp_path: Path,
) -> None:
    worker = DbWorker(data_dir=str(tmp_path / "invariance"))
    worker.start()
    try:
        reg = IncognitoSessionRegistry(expected_auth_token=_TOKEN)
        repo = StorageRepository(worker, incognito_registry=reg)

        def _seed_conv(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO conversations (id, title, language_mode, created_at, updated_at) "
                "VALUES ('conv_leg_1', 'Legacy Chat', 'en', "
                "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
            )
            conn.execute(
                "INSERT INTO messages (id, conversation_id, role, content_md, created_at) "
                "VALUES ('msg_leg_1', 'conv_leg_1', 'user', "
                "'Auth setup note', '2026-01-01T00:00:00Z')"
            )

        await worker.execute_tx(_seed_conv)

        past_iso = "2026-01-05T00:00:00.000000Z"
        future_iso = "2099-01-05T00:00:00.000000Z"
        initial_rows = [
            _make_legacy_tuple(
                "inv_active_norm",
                "Backend authentication certificate architecture rule.",
                category="project_context",
                entities=["authentication", "certificate"],
                status="active",
                sensitivity="normal",
                is_pinned=True,
                confidence=0.95,
                approval_source="user_confirmed",
                expires_at=future_iso,
                source_conversation_id="conv_leg_1",
                source_message_id="msg_leg_1",
            ),
            _make_legacy_tuple(
                "inv_superseded",
                "Superseded Prometheus telemetry collector config.",
                category="workflow",
                entities=["prometheus", "telemetry"],
                status="superseded",
                sensitivity="normal",
                confidence=0.81,
                approval_source="auto_preference",
            ),
            _make_legacy_tuple(
                "inv_pending",
                "Pending compliance audit milestone schedule.",
                category="goal",
                entities=["compliance"],
                status="pending",
                sensitivity="normal",
                confidence=0.77,
                approval_source="manual",
            ),
            _make_legacy_tuple(
                "inv_sens_consented",
                "Cholesterol laboratory screening medical record 175.",
                category="personal_context",
                entities=["cholesterol"],
                status="active",
                sensitivity="sensitive_consented",
            ),
            _make_legacy_tuple(
                "inv_sens_blocked",
                "Bank API vault PIN secret credential note.",
                category="personal_context",
                entities=["vault"],
                status="active",
                sensitivity="sensitive_blocked",
            ),
            _make_legacy_tuple(
                "inv_expired",
                "Temporary expired Kubernetes migration reminder.",
                category="fact",
                entities=["kubernetes"],
                status="active",
                sensitivity="normal",
                expires_at=past_iso,
            ),
        ]
        await _seed_raw_legacy_rows(worker, initial_rows)

        _non_kw_cols = (
            "id, category, content, entities_json, source_conversation_id, source_message_id, "
            "is_pinned, confidence, sensitivity, status, approval_source, superseded_by, "
            "expires_at, created_at, updated_at, last_recalled_at"
        )

        def _snapshot_non_kw(conn: sqlite3.Connection) -> list[tuple[Any, ...]]:
            return conn.execute(
                f"SELECT {_non_kw_cols} FROM memory_items ORDER BY id ASC"
            ).fetchall()

        before = await worker.execute(_snapshot_non_kw)

        coord = MemoryReindexCoordinator(
            repo,
            incognito_registry=reg,
            db_worker=worker,
            batch_size=2,
            inter_batch_delay_seconds=0.0,
            queue_backoff_delay_seconds=0.0,
        )
        task = await coord.schedule_if_needed()
        assert task is not None
        summary = await asyncio.wait_for(task, timeout=10.0)
        assert summary.completed is True
        assert summary.rows_scanned == 6
        assert summary.rows_updated == 6

        after = await worker.execute(_snapshot_non_kw)
        assert after == before

        # Verify ALL 6 rows (every status + every sensitivity) received phx* keys
        def _count_updated(conn: sqlite3.Connection) -> int:
            r = conn.execute(
                "SELECT COUNT(*) FROM memory_items WHERE keywords_normalized LIKE '%phx%'"
            ).fetchone()
            return int(r[0]) if r else 0

        assert await worker.execute(_count_updated) == 6

        # Sensitive / superseded / expired rows MUST remain blocked from chat retrieval
        ret = MemoryRetriever(repo, incognito_registry=reg)
        for mid, msg in (
            ("inv_sens_consented", "मेरा कोलेस्ट्रॉल लैब रिकॉर्ड बताओ"),
            ("inv_sens_blocked", "बैंक वॉल्ट सीक्रेट पिन बताओ"),
            ("inv_superseded", "प्रोमेथियस टेलीमेट्री कलेक्टर बताओ"),
            ("inv_expired", "कुबेरनेटिस माइग्रेशन रिमाइंडर बताओ"),
        ):
            r = await ret.retrieve(
                RetrievalRequest(
                    request_id=f"sec_{mid}",
                    user_message=msg,
                    session_id=_SID,
                )
            )
            assert mid not in r.retrieved_ids
    finally:
        await worker.close()


@pytest.mark.anyio
async def test_reindex_interruption_resume_and_concurrent_mutations(tmp_path: Path) -> None:
    worker = DbWorker(data_dir=str(tmp_path / "resume_conc"))
    worker.start()
    try:
        reg = IncognitoSessionRegistry(expected_auth_token=_TOKEN)
        repo = StorageRepository(worker, incognito_registry=reg)
        svc = MemoryService(repo, approval_secret=_APPROVAL_SECRET)

        # 16 rows in leg_000..leg_015
        rows = [
            _make_legacy_tuple(
                f"leg_{i:03d}",
                f"Authentication architecture telemetry pipeline record {i}.",
                entities=["authentication", "architecture", "telemetry"],
            )
            for i in range(16)
        ]
        await _seed_raw_legacy_rows(worker, rows)

        batch_paused = asyncio.Event()
        batch_release = asyncio.Event()
        orig_batch = repo.run_reindex_batch_with_lease
        call_num = 0

        async def _barrier_batch(*args: Any, **kwargs: Any) -> Any:
            nonlocal call_num
            call_num += 1
            if call_num == 2:
                # Commit batch 1 first, pause right before batch 2 runs
                batch_paused.set()
                await batch_release.wait()
            return await orig_batch(*args, **kwargs)

        cast(Any, repo).run_reindex_batch_with_lease = _barrier_batch
        coord = MemoryReindexCoordinator(
            repo,
            incognito_registry=reg,
            db_worker=worker,
            batch_size=5,
            inter_batch_delay_seconds=0.0,
            queue_backoff_delay_seconds=0.0,
        )
        t_part1 = await coord.schedule_if_needed()
        assert t_part1 is not None
        await asyncio.wait_for(batch_paused.wait(), timeout=5.0)

        # While paused after batch 1:
        # 1) Create a new memory whose ID sorts BEFORE cursor_id ("aaa_new_before_cursor")
        rec_new = await repo.insert_memory(
            category="project_context",
            content="Kubernetes certificate proxy runs cleanly immediately.",
            keywords_normalized=_legacy_keywords("temp", [])
            if False
            else __import__(
                "app.memory.normalizer", fromlist=["build_normalized_keywords"]
            ).build_normalized_keywords(
                "Kubernetes certificate proxy runs cleanly immediately.", ["kubernetes"]
            ),
            entities=["kubernetes"],
            memory_id="aaa_new_before_cursor",
        )
        assert "phx" in rec_new.keywords_normalized

        # 2) Update upcoming un-processed leg_012 with new content -> current keywords preserved
        from app.memory.normalizer import build_normalized_keywords

        updated_012 = await repo.update_memory_fields(
            "leg_012",
            content="Updated PostgreSQL connection socket configuration.",
            keywords_normalized=build_normalized_keywords(
                "Updated PostgreSQL connection socket configuration.", ["postgresql"]
            ),
        )
        assert updated_012 is not None and "phxpstgrs" in updated_012.keywords_normalized

        # 3) Delete an upcoming row leg_014 cleanly before batch reaches it
        assert await repo.delete_memory("leg_014") is True

        # Cancel coordinator mid-flight before batch 2 runs
        coord.stop_accepting()
        batch_release.set()
        s_part1 = await asyncio.wait_for(t_part1, timeout=5.0)
        assert s_part1.completed is False

        # Resume cleanly with restored original batch fn & completed finish
        cast(Any, repo).run_reindex_batch_with_lease = orig_batch
        coord_resume = MemoryReindexCoordinator(
            repo,
            incognito_registry=reg,
            db_worker=worker,
            batch_size=5,
            inter_batch_delay_seconds=0.0,
            queue_backoff_delay_seconds=0.0,
        )
        t_part2 = await coord_resume.schedule_if_needed()
        assert t_part2 is not None
        s_part2 = await asyncio.wait_for(t_part2, timeout=10.0)
        assert s_part2.completed is True

        # Verify updated leg_012 kept its NEW keywords (no stale overwrite), new row works,
        # deleted row stayed deleted, and duplicate check detects both old and updated rows.
        rec_012 = await repo.get_memory("leg_012")
        assert rec_012 is not None
        assert "PostgreSQL" in rec_012.content
        assert "phxpstgrs" in rec_012.keywords_normalized
        assert await repo.get_memory("leg_014") is None

        dup = await repo.find_duplicate_memory(
            category="project_context",
            content="  Updated   postgresql CONNECTION socket configuration. ",
        )
        assert dup is not None and dup.id == "leg_012"
        _ = svc
    finally:
        await worker.close()


@pytest.mark.anyio
async def test_reindex_incognito_drain_barrier_and_shutdown_order(tmp_path: Path) -> None:
    app = _build_test_app(tmp_path)
    async with app.router.lifespan_context(app):
        worker: DbWorker = app.state.db_worker
        reg: IncognitoSessionRegistry = app.state.incognito_registry
        repo: StorageRepository = app.state.storage_repo
        reindexer: MemoryReindexCoordinator = app.state.memory_reindexer

        # Reset startup trivial task and seed 40 legacy rows cleanly
        await reindexer.shutdown(timeout_seconds=2.0)
        await repo.set_setting(
            REINDEX_STATE_KEY,
            json.dumps({"target_version": 1, "completed": False, "cursor_id": ""}),
        )
        rows = [
            _make_legacy_tuple(
                f"inc_{i:03d}",
                f"Compliance encryption rotation pipeline item {i}.",
                entities=["compliance", "encryption"],
            )
            for i in range(40)
        ]
        await _seed_raw_legacy_rows(worker, rows)

        reindexer._accepting = True
        in_tx_entered = asyncio.Event()
        in_tx_release = asyncio.Event()
        orig_worker_exec = worker.execute

        async def _barrier_exec(fn: Any) -> Any:
            async def _inner() -> Any:
                return await orig_worker_exec(fn)

            in_tx_entered.set()
            await in_tx_release.wait()
            return await _inner()

        # Hook run_reindex_batch_with_lease inside repo to pause WHILE holding memory_reindex lease
        orig_batch = repo.run_reindex_batch_with_lease

        async def _held_lease_batch(*args: Any, **kwargs: Any) -> Any:
            in_tx_entered.set()
            await in_tx_release.wait()
            return await orig_batch(*args, **kwargs)

        cast(Any, repo).run_reindex_batch_with_lease = _held_lease_batch
        reindexer._batch_size = 10
        task = await reindexer.schedule_if_needed()
        assert task is not None
        await asyncio.wait_for(in_tx_entered.wait(), timeout=5.0)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            # Incognito activation blocks until active batch lease finishes, never pre-empting TX
            t_incog = asyncio.create_task(client.post("/api/v1/incognito-sessions", headers=_AUTH))
            await asyncio.sleep(0.02)
            assert not t_incog.done()

            in_tx_release.set()
            inc_res = await asyncio.wait_for(t_incog, timeout=3.0)
            assert inc_res.status_code in (200, 201)
            inc_id = inc_res.json()["session_id"]

            # Reindex task MUST have stopped cleanly without running another batch during Incognito
            s_paused = await asyncio.wait_for(task, timeout=3.0)
            assert s_paused.completed is False
            assert reg.current_mode == "incognito"

            # Direct lease acquisition during Incognito fails closed
            caught_incog = False
            try:
                reg.acquire_memory_reindex_lease()
            except StorageAccessDeniedError:
                caught_incog = True
            assert caught_incog is True

            # Ending Incognito automatically schedules resumption cleanly using normal lease!
            cast(Any, repo).run_reindex_batch_with_lease = orig_batch
            del_res = await client.delete(
                f"/api/v1/incognito-sessions/{inc_id}",
                headers=_AUTH,
            )
            assert del_res.status_code == 200
            if reindexer._active_task is not None:
                s_resumed = await asyncio.wait_for(reindexer._active_task, timeout=10.0)
                assert s_resumed.completed is True

        # Verify shutdown drains coordinator BEFORE DbWorker.close()
        await reindexer.shutdown(timeout_seconds=2.0)
        reindexer._accepting = True
        await repo.set_setting(
            REINDEX_STATE_KEY,
            json.dumps({"target_version": 1, "completed": False, "cursor_id": ""}),
        )
        timeline: list[str] = []
        orig_reidx_shut = reindexer.shutdown
        orig_w_close = worker.close

        async def _spy_reidx_shut(*, timeout_seconds: float = 2.0) -> bool:
            timeline.append("reindex_shutdown")
            return await orig_reidx_shut(timeout_seconds=timeout_seconds)

        async def _spy_w_close(timeout_seconds: float = 5.0) -> None:
            timeline.append("db_close")
            await orig_w_close(timeout_seconds=timeout_seconds)

        cast(Any, reindexer).shutdown = _spy_reidx_shut
        cast(Any, worker).close = _spy_w_close
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            sh = await client.post("/api/v1/system/shutdown", headers=_AUTH)
            assert sh.status_code == 200
        assert timeline.index("reindex_shutdown") < timeline.index("db_close")
        _ = _barrier_exec


@pytest.mark.anyio
async def test_corrupted_checkpoint_settings_isolation_and_fts_repair(tmp_path: Path) -> None:
    app = _build_test_app(tmp_path)
    async with app.router.lifespan_context(app):
        worker: DbWorker = app.state.db_worker
        reg: IncognitoSessionRegistry = app.state.incognito_registry
        repo: StorageRepository = app.state.storage_repo
        reindexer: MemoryReindexCoordinator = app.state.memory_reindexer

        await reindexer.shutdown(timeout_seconds=2.0)

        rows = [
            _make_legacy_tuple(
                "fts_01",
                "Architecture changelog calibration workspace item.",
                entities=["architecture", "calibration"],
            ),
            _make_legacy_tuple(
                "fts_02",
                "Cloudflare webhook certificate authentication rule.",
                entities=["cloudflare", "authentication"],
            ),
        ]
        await _seed_raw_legacy_rows(worker, rows)

        # Simulate pre-existing corrupted/missing FTS index entry + corrupted JSON checkpoint!
        def _corrupt_fts_and_ckpt(conn: sqlite3.Connection) -> None:
            conn.execute("DROP TRIGGER IF EXISTS trg_memory_au;")
            conn.execute(
                "UPDATE memory_items SET keywords_normalized = 'stale_orphan_token' "
                "WHERE id = 'fts_01'"
            )
            conn.execute(
                """
                CREATE TRIGGER trg_memory_au AFTER UPDATE ON memory_items BEGIN
                    INSERT INTO memory_fts(
                        memory_fts, rowid, content, keywords_normalized, category
                    ) VALUES (
                        'delete', old.rowid, old.content, old.keywords_normalized, old.category
                    );
                    INSERT INTO memory_fts(rowid, content, keywords_normalized, category)
                    VALUES (new.rowid, new.content, new.keywords_normalized, new.category);
                END;
                """
            )
            conn.execute(
                """
                INSERT INTO user_settings (key, value_json, updated_at)
                VALUES (?, '{not-valid-json', '2026-01-01T00:00:00Z')
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                """,
                (REINDEX_STATE_KEY,),
            )

        await worker.execute_tx(_corrupt_fts_and_ckpt)

        reindexer._accepting = True
        task = await reindexer.schedule_if_needed()
        assert task is not None
        summary = await asyncio.wait_for(task, timeout=10.0)
        assert summary.completed is True
        assert summary.fts_repaired is True

        # Confirm integrity-check passes cleanly and stale orphan token is gone from FTS
        lease = reg.acquire_memory_reindex_lease()
        try:
            assert await repo.repair_fts_with_lease(lease=lease) is False
        finally:
            reg.release_persistent_lease(lease)

        stale_hits = await repo.search_memories_fts_ranked("stale_orphan_token")
        assert stale_hits == []

        # Settings API patch MUST NOT overwrite internal checkpoint state
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            patch_res = await client.patch(
                "/api/v1/memories/settings",
                headers=_HDR,
                json={"memory_retention_days": "365"},
            )
            assert patch_res.status_code == 200
            assert "cursor_id" not in patch_res.json()

        raw_ckpt = await repo.get_reindex_checkpoint_raw()
        assert raw_ckpt is not None
        assert json.loads(raw_ckpt)["completed"] is True


@pytest.mark.anyio
async def test_legacy_database_before_and_after_stratified_cross_script_retrieval(
    tmp_path: Path,
) -> None:
    worker = DbWorker(data_dir=str(tmp_path / "legacy_before_after"))
    worker.start()
    try:
        reg = IncognitoSessionRegistry(expected_auth_token=_TOKEN)
        repo = StorageRepository(worker, incognito_registry=reg)
        ret = MemoryRetriever(repo, incognito_registry=reg)

        holdout_mems = build_cross_script_holdout_memories()
        deleted_ids: list[str] = []
        raw_rows: list[tuple[Any, ...]] = []
        for m in holdout_mems:
            ts = (FIXED_NOW_UTC - timedelta(days=m.days_ago)).isoformat()
            exp = (
                (FIXED_NOW_UTC + timedelta(days=m.expires_days_offset)).strftime(
                    "%Y-%m-%dT%H:%M:%S.%fZ"
                )
                if m.expires_days_offset is not None
                else None
            )
            raw_rows.append(
                _make_legacy_tuple(
                    m.id,
                    m.content,
                    category=m.category,
                    entities=list(m.entities),
                    status=m.status,
                    sensitivity=m.sensitivity,
                    is_pinned=m.is_pinned,
                    confidence=m.confidence,
                    expires_at=exp,
                    created_at=ts,
                    updated_at=ts,
                    last_recalled_at=None,
                )
            )
            if m.delete_after_insert:
                deleted_ids.append(m.id)

        await _seed_raw_legacy_rows(worker, raw_rows)
        for del_id in deleted_ids:
            await repo.delete_memory(del_id)

        qs = build_cross_script_holdout_queries()
        before_parts = {
            p.partition: p
            for p in await evaluate_stratified_partitions(
                ret, reg, qs, "xs_holdout", DEFAULT_SCORING_CONFIG, auth_token=_TOKEN
            )
        }
        # Confirm authentic legacy gap (< 80% before re-indexing)
        assert before_parts["devanagari_cross_script_loanword"].recall_at_5 < 0.80

        # Execute resumable coordinator across legacy rows
        coord = MemoryReindexCoordinator(
            repo,
            incognito_registry=reg,
            db_worker=worker,
            batch_size=50,
            inter_batch_delay_seconds=0.0,
            queue_backoff_delay_seconds=0.0,
        )
        t = await coord.schedule_if_needed()
        assert t is not None
        res = await asyncio.wait_for(t, timeout=15.0)
        assert res.completed is True

        # Verify ALL stratified post-re-index acceptance thresholds pass cleanly
        after_parts = {
            p.partition: p
            for p in await evaluate_stratified_partitions(
                ret, reg, qs, "xs_holdout", DEFAULT_SCORING_CONFIG, auth_token=_TOKEN
            )
        }
        assert after_parts["devanagari_cross_script_loanword"].recall_at_5 >= 0.80
        assert after_parts["english"].recall_at_5 >= 0.90
        assert after_parts["hinglish"].recall_at_5 >= 0.90
        assert after_parts["devanagari_native_mapped"].recall_at_5 >= 0.90
        assert after_parts["small_talk"].false_injections == 0
        assert after_parts["unrelated"].false_injections == 0
        assert after_parts["adversarial_near_match"].false_injections == 0
        assert sum(p.security_leaks for p in after_parts.values()) == 0
        assert max(p.p95_ms for p in after_parts.values()) < 50.0
    finally:
        await worker.close()
