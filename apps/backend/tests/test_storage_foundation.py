"""Comprehensive tests for Phase 6 Stage 3 SQLite persistence, DbWorker, migrations & security."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from app.core.config import AppSettings
from app.main import create_app
from app.storage.db_worker import DbWorker
from app.storage.exceptions import (
    SecretStorageRejectedError,
    StorageAccessDeniedError,
    StorageBusyError,
    StorageInitializationError,
    StorageMigrationError,
)
from app.storage.fts_safety import build_safe_fts5_match_query
from app.storage.incognito import IncognitoSessionRegistry, TrustedSessionContext
from app.storage.migrator import (
    MigrationScript,
    load_migration_scripts,
    run_migrations,
)
from app.storage.paths import resolve_database_paths
from app.storage.repository import StorageRepository


@pytest.mark.anyio
async def test_db_worker_thread_ownership_and_wal_fk_fts5_configuration(tmp_path: Path) -> None:
    caller_tid = threading.get_ident()
    worker = DbWorker(data_dir=str(tmp_path))
    status = worker.start()
    try:
        assert status.is_open is True
        assert status.is_memory is False
        assert status.journal_mode == "wal"
        assert status.foreign_keys_enabled is True
        assert status.fts5_verified is True
        assert status.schema_version == 3
        assert status.owning_thread_id is not None
        assert status.owning_thread_id != caller_tid

        def _check_inside_worker(conn: sqlite3.Connection) -> tuple[int, str, int, int]:
            tid = threading.get_ident()
            jmode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
            fk = int(conn.execute("PRAGMA foreign_keys;").fetchone()[0])
            busy = int(conn.execute("PRAGMA busy_timeout;").fetchone()[0])
            return tid, jmode, fk, busy

        worker_tid, jmode, fk, busy = await worker.execute(_check_inside_worker)
        assert worker_tid == status.owning_thread_id
        assert worker_tid != caller_tid
        assert jmode == "wal"
        assert fk == 1
        assert busy == 5000
    finally:
        await worker.close()


@pytest.mark.anyio
async def test_serialized_concurrent_operations_and_queue_limit(tmp_path: Path) -> None:
    # Part 1: 40 concurrent async operations serialize cleanly via single worker thread
    worker = DbWorker(data_dir=str(tmp_path / "concurrent"))
    worker.start()
    repo = StorageRepository(worker)
    try:
        conv = await repo.create_conversation(title="Concurrent Chat")
        tasks = [
            repo.append_message(conversation_id=conv.id, role="user", content_md=f"Msg {i}")
            for i in range(40)
        ]
        results = await asyncio.gather(*tasks)
        assert len(results) == 40
        stored = await repo.list_messages(conv.id)
        assert len(stored) == 40
    finally:
        await worker.close()

    # Part 2: Bounded queue rejects excess work when saturated
    bounded_worker = DbWorker(data_dir=str(tmp_path / "bounded"), max_queue_size=2)
    bounded_worker.start()
    gate = threading.Event()
    started = threading.Event()
    try:

        def _blocker(_conn: sqlite3.Connection) -> None:
            started.set()
            gate.wait(timeout=2.0)

        t_active = asyncio.create_task(bounded_worker.execute(_blocker))
        await asyncio.to_thread(started.wait, 1.0)
        t_q1 = asyncio.create_task(
            bounded_worker.execute(lambda c: c.execute("SELECT 1").fetchone())
        )
        t_q2 = asyncio.create_task(
            bounded_worker.execute(lambda c: c.execute("SELECT 2").fetchone())
        )
        # Yield briefly so q1 and q2 enter worker queue before overflow check
        await asyncio.sleep(0.01)

        with pytest.raises(StorageBusyError):
            await bounded_worker.execute(lambda c: c.execute("SELECT 3").fetchone())

        gate.set()
        await asyncio.gather(t_active, t_q1, t_q2)
    finally:
        gate.set()
        await bounded_worker.close()


@pytest.mark.anyio
async def test_worker_cancellation_and_clean_shutdown(tmp_path: Path) -> None:
    worker = DbWorker(data_dir=str(tmp_path))
    worker.start()
    gate = threading.Event()
    entered = threading.Event()
    cancelled_executed = False

    try:

        def _slow(_conn: sqlite3.Connection) -> None:
            entered.set()
            gate.wait(timeout=2.0)

        slow_task = asyncio.create_task(worker.execute(_slow))
        await asyncio.to_thread(entered.wait, 1.0)

        def _should_be_skipped(_conn: sqlite3.Connection) -> None:
            nonlocal cancelled_executed
            cancelled_executed = True

        queued_task = asyncio.create_task(worker.execute(_should_be_skipped))
        await asyncio.sleep(0.01)
        queued_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await queued_task

        gate.set()
        await slow_task

        # Cancellation WHILE SQLite job is actively executing must NOT cause InvalidStateError
        exec_entered = threading.Event()
        exec_release = threading.Event()
        inflight_committed = False

        def _inflight_commit(conn: sqlite3.Connection) -> str:
            nonlocal inflight_committed
            exec_entered.set()
            exec_release.wait(timeout=2.0)
            conn.execute("CREATE TABLE IF NOT EXISTS _cancel_probe (val INTEGER);")
            conn.execute("INSERT INTO _cancel_probe VALUES (99);")
            inflight_committed = True
            return "done"

        inflight_task = asyncio.create_task(worker.execute_tx(_inflight_commit))
        await asyncio.to_thread(exec_entered.wait, 1.0)
        inflight_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await inflight_task
        exec_release.set()
        # Allow worker thread to resolve future cleanly (no InvalidStateError)
        await asyncio.sleep(0.03)
        assert inflight_committed is True

        # Cancellation while worker raises after future cancel also handles cleanly
        err_entered = threading.Event()
        err_release = threading.Event()

        def _inflight_fail(_conn: sqlite3.Connection) -> None:
            err_entered.set()
            err_release.wait(timeout=2.0)
            raise RuntimeError("boom-after-cancel")

        err_task = asyncio.create_task(worker.execute(_inflight_fail))
        await asyncio.to_thread(err_entered.wait, 1.0)
        err_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await err_task
        err_release.set()
        await asyncio.sleep(0.03)

        # Subsequent transactions remain uncorrupted and previous commit survived cleanly
        val = await worker.execute(lambda c: c.execute("SELECT 42").fetchone()[0])
        assert val == 42
        probe_val = await worker.execute(
            lambda c: c.execute("SELECT val FROM _cancel_probe").fetchone()[0]
        )
        assert probe_val == 99
        assert cancelled_executed is False
    finally:
        gate.set()
        await worker.close()

    assert worker.status().is_open is False
    with pytest.raises(StorageBusyError):
        await worker.execute(lambda c: c.execute("SELECT 1").fetchone())


@pytest.mark.anyio
async def test_migrations_fresh_repeated_rollback_and_checksum_validation(tmp_path: Path) -> None:
    worker = DbWorker(data_dir=str(tmp_path))
    first = worker.start()
    assert first.schema_version == 3
    assert worker.migration_summary is not None
    assert worker.migration_summary.newly_applied == [1, 2, 3]

    repo = StorageRepository(worker)
    await repo.insert_memory(category="preference", content="Prefer Hinglish replies")
    await repo.insert_memory(category="goal", content="Launch Saarthi desktop MVP cleanly")
    await worker.close()

    # Repeated startup must not re-apply v1/v2/v3 and must keep existing records
    worker2 = DbWorker(data_dir=str(tmp_path))
    second = worker2.start()
    assert second.schema_version == 3
    assert worker2.migration_summary is not None
    assert worker2.migration_summary.newly_applied == []
    await worker2.close()

    # Migration failure rollback + pre-migration backup verification directly on file DB
    db_file = tmp_path / "saarthi.db"
    backups_dir = tmp_path / "backups"
    conn = sqlite3.connect(str(db_file), isolation_level=None)
    try:
        base_scripts = load_migration_scripts()
        bad_v4 = MigrationScript(
            version=4,
            name="0004_broken.sql",
            sql=(
                "CREATE TABLE temp_migration_probe (id TEXT PRIMARY KEY);\n"
                "INSERT INTO nonexistent_broken_table VALUES ('boom');\n"
            ),
            checksum_sha256="deadbeef",
        )
        with pytest.raises(StorageMigrationError):
            run_migrations(conn, backups_dir=backups_dir, scripts=[*base_scripts, bad_v4])

        # v4 must be rolled back (table absent, version still 3, backup made, prior data intact)
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='temp_migration_probe'"
        ).fetchone()
        assert exists is None
        existing_rows = conn.execute(
            "SELECT content FROM memory_items ORDER BY created_at"
        ).fetchall()
        assert ("Prefer Hinglish replies",) in existing_rows
        assert ("Launch Saarthi desktop MVP cleanly",) in existing_rows
        max_ver = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        assert max_ver == 3
        assert len(list(backups_dir.glob("saarthi.pre-v0003-*.bak.db"))) == 1

        # Retrying a fixed v4 migration after prior rollback succeeds cleanly
        import hashlib

        fixed_sql = "CREATE TABLE IF NOT EXISTS temp_retry_ok (id TEXT PRIMARY KEY);"
        good_v4 = MigrationScript(
            version=4,
            name="0004_retry_ok.sql",
            sql=fixed_sql,
            checksum_sha256=hashlib.sha256(fixed_sql.encode("utf-8")).hexdigest(),
        )
        retry_summary = run_migrations(
            conn, backups_dir=backups_dir, scripts=[*base_scripts, good_v4]
        )
        assert retry_summary.current_version == 4
        assert retry_summary.newly_applied == [4]
        assert (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='temp_retry_ok'"
            ).fetchone()
            is not None
        )

        # Unknown / altered migration checksum must fail closed
        tampered_v1 = MigrationScript(
            version=1,
            name="0001_initial_memory.sql",
            sql=base_scripts[0].sql + "\n-- tampered",
            checksum_sha256="0" * 64,
        )
        with pytest.raises(StorageMigrationError, match="checksum mismatch"):
            run_migrations(conn, backups_dir=backups_dir, scripts=[tampered_v1, base_scripts[1]])
    finally:
        conn.close()


def test_corrupt_database_and_missing_fts5_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "saarthi.db"
    db_file.write_bytes(b"THIS IS NOT A VALID SQLITE FILE HEADER" * 16)

    worker = DbWorker(data_dir=str(tmp_path))
    with pytest.raises(StorageInitializationError):
        worker.start()

    # App factory with corrupt SAARTHI_DATA_DIR fails closed cleanly
    with pytest.raises(StorageInitializationError):
        create_app(settings=AppSettings(ai_provider="mock", data_dir=str(tmp_path)))

    # Missing FTS5 probe fails closed cleanly
    def _fail_fts(conn: sqlite3.Connection, *, is_memory: bool) -> tuple[str, bool, bool]:
        raise StorageInitializationError("FTS5 missing")

    monkeypatch.setattr("app.storage.db_worker._verify_sqlite_pragmas_and_fts5", _fail_fts)
    clean_worker = DbWorker(data_dir=str(tmp_path / "no_fts5"))
    with pytest.raises(StorageInitializationError, match="FTS5"):
        clean_worker.start()


@pytest.mark.anyio
async def test_fts5_insert_update_delete_sync_and_safe_query_escaping(tmp_path: Path) -> None:
    worker = DbWorker(data_dir=str(tmp_path))
    worker.start()
    repo = StorageRepository(worker)
    try:
        mem = await repo.insert_memory(
            category="fact",
            content="User prefers quarterly laptop budget planning in Mumbai.",
            keywords_normalized="budget kharcha mumbai laptop",
        )
        assert len(await repo.search_memories_fts("Mumbai")) == 1
        assert len(await repo.search_memories_fts("kharcha")) == 1

        # Update must purge old FTS token ('Mumbai') and index new token ('Pune')
        assert await repo.update_memory(
            mem.id,
            content="User prefers quarterly laptop budget planning in Pune.",
            keywords_normalized="budget kharcha pune laptop",
        )
        assert len(await repo.search_memories_fts("Mumbai")) == 0
        assert len(await repo.search_memories_fts("Pune")) == 1

        # Adversarial FTS5 syntax, quotes, Hindi Devanagari Unicode, diacritics & Hinglish
        assert build_safe_fts5_match_query('AND OR NOT "" () * : ^ Pune?!') == '"pune"'
        assert len(await repo.search_memories_fts('(((Pune* "AND" NOT: ^)))')) == 1

        hi_mem = await repo.insert_memory(
            category="fact",
            content="कल सुबह café में project review meeting है।",
            keywords_normalized="kal subah cafe project review meeting",
        )
        assert len(await repo.search_memories_fts("कल")) == 1
        assert len(await repo.search_memories_fts("cafe")) == 1
        assert len(await repo.search_memories_fts("café")) == 1
        assert len(await repo.search_memories_fts('NEAR/2 content:"secret" OR *')) == 0
        await repo.delete_memory(hi_mem.id)
        assert len(await repo.search_memories_fts("कल")) == 0

        # Hard delete must purge memory_fts cleanly leaving zero stale hits
        assert await repo.delete_memory(mem.id) is True
        assert await repo.get_memory(mem.id) is None
        assert len(await repo.search_memories_fts("Pune")) == 0
        assert len(await repo.search_memories_fts("laptop")) == 0
    finally:
        await worker.close()


@pytest.mark.anyio
async def test_foreign_key_enforcement_and_conversation_deletion_propagation(
    tmp_path: Path,
) -> None:
    worker = DbWorker(data_dir=str(tmp_path))
    worker.start()
    repo = StorageRepository(worker)
    try:
        # FK violation: inserting message referencing missing conversation must fail
        with pytest.raises(sqlite3.IntegrityError):
            await repo.append_message(
                conversation_id="conv_nonexistent",
                role="user",
                content_md="Orphan test",
            )

        conv_keep_mem = await repo.create_conversation(title="Thread Keep Memory")
        await repo.append_message(
            conversation_id=conv_keep_mem.id,
            role="user",
            content_md="Remember my editor is VS Code",
        )
        mem_preserved = await repo.insert_memory(
            category="preference",
            content="Primary code editor is VS Code",
            source_conversation_id=conv_keep_mem.id,
        )

        # Default delete removes messages cascade and NULLs memory source reference
        assert await repo.delete_conversation(conv_keep_mem.id, delete_linked_memories=False)
        assert await repo.list_messages(conv_keep_mem.id) == []
        fetched_mem = await repo.get_memory(mem_preserved.id)
        assert fetched_mem is not None
        assert fetched_mem.source_conversation_id is None

        # Explicit cascade delete removes linked memories as well
        conv_cascade_mem = await repo.create_conversation(title="Thread Delete Linked")
        mem_linked = await repo.insert_memory(
            category="fact",
            content="Temporary project sprint ends Friday",
            source_conversation_id=conv_cascade_mem.id,
        )
        assert await repo.delete_conversation(conv_cascade_mem.id, delete_linked_memories=True)
        assert await repo.get_memory(mem_linked.id) is None
    finally:
        await worker.close()


def test_database_path_validation_rejects_traversal_and_unsafe_paths(tmp_path: Path) -> None:
    with pytest.raises(StorageInitializationError):
        resolve_database_paths(data_dir="")
    with pytest.raises(StorageInitializationError):
        resolve_database_paths(data_dir="relative/path")
    with pytest.raises(StorageInitializationError):
        resolve_database_paths(data_dir=f"{tmp_path}\\..\\escape")
    with pytest.raises(StorageInitializationError):
        resolve_database_paths(data_dir="C:\\Windows\\System32")
    with pytest.raises(StorageInitializationError):
        resolve_database_paths(data_dir=f"{tmp_path}\x00bad")

    # Production SAARTHI_DB_PATH override rejected without allow_db_path_override=True
    with pytest.raises(StorageInitializationError, match="blocked"):
        resolve_database_paths(
            data_dir=str(tmp_path / "SaarthiData"),
            db_path_override=str(tmp_path / "override.db"),
            allow_db_path_override=False,
        )

    # Spaces in valid Windows user-data path work cleanly
    spaced_dir = tmp_path / "Abhishek  Yadav" / "Saarthi Data"
    resolved = resolve_database_paths(data_dir=str(spaced_dir))
    assert resolved.is_memory is False
    assert resolved.db_file is not None
    assert resolved.db_file.name == "saarthi.db"
    assert resolved.data_dir is not None and resolved.data_dir.is_dir()
    assert resolved.backups_dir is not None and resolved.backups_dir.is_dir()

    # Windows NTFS junction point must be rejected cleanly
    import subprocess
    import sys

    if sys.platform == "win32":
        real_target = tmp_path / "real_target"
        real_target.mkdir()
        junction_path = tmp_path / "junction_data"
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction_path), str(real_target)],
            capture_output=True,
            check=False,
        )
        if res.returncode == 0:
            with pytest.raises(StorageInitializationError, match="junction"):
                resolve_database_paths(data_dir=str(junction_path))
            junction_path.rmdir()


@pytest.mark.anyio
async def test_incognito_security_boundary_and_secret_rejection(tmp_path: Path) -> None:
    worker = DbWorker(data_dir=str(tmp_path))
    worker.start()
    trusted_auth_token = "e" * 64
    registry = IncognitoSessionRegistry(expected_auth_token=trusted_auth_token)
    repo = StorageRepository(worker, incognito_registry=registry)
    try:
        # 1. Untrusted caller without matching Main auth token cannot register incognito session
        with pytest.raises(StorageAccessDeniedError):
            repo.incognito_registry.register_incognito_session(presented_auth_token=None)
        with pytest.raises(StorageAccessDeniedError):
            repo.incognito_registry.register_incognito_session(presented_auth_token="wrong_tok")

        # 2. Authenticated Incognito session denies all DB persistence and search
        trusted_incog = repo.incognito_registry.register_incognito_session(
            presented_auth_token=trusted_auth_token
        )
        with pytest.raises(StorageAccessDeniedError):
            await repo.create_conversation(title="Secret Chat", trusted_context=trusted_incog)
        with pytest.raises(StorageAccessDeniedError):
            await repo.insert_memory(
                category="fact",
                content="Should not persist",
                trusted_context=trusted_incog,
            )
        with pytest.raises(StorageAccessDeniedError):
            await repo.search_memories_fts("anything", trusted_context=trusted_incog)

        # 3. Spoofed 'incog_' prefix or manually forged TrustedSessionContext fails closed
        with pytest.raises(StorageAccessDeniedError):
            await repo.create_conversation(title="Fake", conversation_id="incog_spoofed_123")
        forged_ctx = TrustedSessionContext(
            session_id="conv_forged",
            is_incognito=False,
            registry_seal="0" * 64,
            created_at="2026-12-19T00:00:00Z",
        )
        with pytest.raises(StorageAccessDeniedError):
            await repo.create_conversation(title="Forged Boundary", trusted_context=forged_ctx)

        # Cross-registry context cannot be replayed against another registry instance
        other_registry = IncognitoSessionRegistry(expected_auth_token=trusted_auth_token)
        other_ctx = other_registry.register_incognito_session(
            presented_auth_token=trusted_auth_token
        )
        with pytest.raises(StorageAccessDeniedError):
            await repo.create_conversation(title="Cross Registry", trusted_context=other_ctx)

        # End Incognito before validating Normal-mode secret rejection
        assert repo.incognito_registry.end_incognito_session(trusted_incog.session_id) is True

        # 4. Secret guard blocks API keys, tokens, JWTs, passwords, and private keys
        dummy_gemini_key = "AIza" + "SyB9xMockSecretKeyValue123456"
        dummy_sk = "sk-" + "projSecretKeyValue1234567890"
        dummy_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NSJ9.signaturePartXYZ"
        dummy_pem = "-----BEGIN " + "RSA PRIVATE KEY-----"
        for dangerous in (
            f"My gemini key is {dummy_gemini_key}",
            f"OpenAI {dummy_sk}",
            f"Authorization: Bearer {'z' * 24}",
            dummy_jwt,
            "password = MySuperSecretPassword!",
            dummy_pem,
        ):
            with pytest.raises(SecretStorageRejectedError):
                await repo.insert_memory(category="fact", content=dangerous)

        # Verify zero records leaked into SQLite
        row_count = await worker.execute(
            lambda c: c.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0]
        )
        assert row_count == 0
    finally:
        await worker.close()


@pytest.mark.anyio
async def test_clear_all_data_internal_and_10k_fts5_benchmark(tmp_path: Path) -> None:
    t0 = time.perf_counter()
    worker = DbWorker(data_dir=str(tmp_path))
    status = worker.start()
    startup_ms = (time.perf_counter() - t0) * 1000.0
    repo = StorageRepository(worker)
    try:
        # Measure single insert latency
        ins_t0 = time.perf_counter()
        await repo.insert_memory(
            category="preference",
            content="Always respond succinctly in Hinglish for engineering updates.",
            keywords_normalized="hinglish concise engineering updates",
        )
        single_insert_ms = (time.perf_counter() - ins_t0) * 1000.0

        # Populate 10,000 rows cleanly in batch inside one transaction to benchmark FTS5 lookup
        def _bulk_insert_10k(conn: sqlite3.Connection) -> None:
            rows = [
                (
                    f"mem_bench_{i}",
                    "fact",
                    f"Milestone note {i} covering deployment telemetry and latency metrics.",
                    f"milestone note {i} telemetry metrics latency",
                    "[]",
                    None,
                    None,
                    0,
                    1.0,
                    "normal",
                    "active",
                    "manual",
                    None,
                    None,
                    "2026-12-19T00:00:00Z",
                    "2026-12-19T00:00:00Z",
                    None,
                )
                for i in range(9999)
            ]
            conn.executemany(
                "INSERT INTO memory_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )

        await worker.execute_tx(_bulk_insert_10k)

        query_t0 = time.perf_counter()
        hits = await repo.search_memories_fts("Hinglish telemetry metrics", limit=10)
        fts_10k_ms = (time.perf_counter() - query_t0) * 1000.0
        assert len(hits) == 10
        assert fts_10k_ms < 250.0  # Generous CI guard; exact ms printed below

        # Verify internal clear-all wipes rows + FTS + incognito + backups + VACUUMs cleanly
        repo.incognito_registry.bind_auth_token("bench-token")
        repo.incognito_registry.register_incognito_session(presented_auth_token="bench-token")
        wipe_counts = await repo.clear_all_data_internal(remove_backups=True)
        assert wipe_counts["memories_deleted"] == 10000
        assert wipe_counts["incognito_cleared"] == 1
        assert await repo.search_memories_fts("telemetry") == []

        close_t0 = time.perf_counter()
        await worker.close()
        shutdown_ms = (time.perf_counter() - close_t0) * 1000.0
        print(
            f"\n[STAGE3_BENCH] startup_ms={startup_ms:.2f}"
            f" worker_startup_ms={status.startup_ms:.2f}"
            f" single_insert_ms={single_insert_ms:.2f}"
            f" fts_10k_ms={fts_10k_ms:.2f}"
            f" shutdown_ms={shutdown_ms:.2f}"
        )
    finally:
        await worker.close()
