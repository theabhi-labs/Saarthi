"""Dedicated single-thread serialized SQLite DbWorker (ADR-P6-01)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import queue
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from app.storage.exceptions import (
    StorageBusyError,
    StorageInitializationError,
)
from app.storage.migrator import MigrationSummary, run_migrations
from app.storage.paths import ResolvedDatabasePaths, resolve_database_paths

logger = logging.getLogger("saarthi.storage.worker")

T = TypeVar("T")

_DEFAULT_QUEUE_MAXSIZE = 128


@dataclass
class _WorkItem:
    fn: Callable[[sqlite3.Connection], object]
    loop: asyncio.AbstractEventLoop | None
    future: asyncio.Future[object] | None
    sync_done: threading.Event | None = None
    sync_result: object = None
    sync_error: BaseException | None = None


@dataclass(frozen=True)
class DbStatus:
    """Safe internal runtime diagnostics (never reveals raw file contents or secrets)."""

    is_open: bool
    is_memory: bool
    journal_mode: str
    foreign_keys_enabled: bool
    fts5_verified: bool
    schema_version: int
    owning_thread_id: int | None
    pending_queue_size: int
    startup_ms: float


def _verify_sqlite_pragmas_and_fts5(
    conn: sqlite3.Connection,
    *,
    is_memory: bool,
) -> tuple[str, bool, bool]:
    """Configure mandatory WAL/FK PRAGMAs and fail closed if FTS5 is absent."""
    row_journal = conn.execute("PRAGMA journal_mode=WAL;").fetchone()
    journal_mode = str(row_journal[0]).lower() if row_journal else "unknown"
    if not is_memory and journal_mode != "wal":
        raise StorageInitializationError(
            f"SQLite WAL mode could not be enabled (observed journal_mode={journal_mode!r})."
        )

    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA temp_store=MEMORY;")

    fk_row = conn.execute("PRAGMA foreign_keys;").fetchone()
    fk_enabled = bool(fk_row and int(fk_row[0]) == 1)
    if not fk_enabled:
        raise StorageInitializationError("SQLite foreign_keys=ON enforcement failed.")

    try:
        conn.execute("CREATE VIRTUAL TABLE temp._saarthi_fts5_probe USING fts5(_probe_col);")
        conn.execute("DROP TABLE temp._saarthi_fts5_probe;")
    except sqlite3.DatabaseError as exc:
        raise StorageInitializationError(
            f"SQLite FTS5 extension is unavailable in this Python runtime: {exc}"
        ) from exc

    return journal_mode, fk_enabled, True


class DbWorker:
    """
    Single-owner SQLite execution worker.
    Strictly maintains one sqlite3.Connection opened, used, checkpointed, and closed
    solely on its dedicated daemon thread (check_same_thread=True).
    """

    def __init__(
        self,
        paths: ResolvedDatabasePaths | None = None,
        *,
        data_dir: str | None = None,
        db_path_override: str | None = None,
        allow_db_path_override: bool = False,
        max_queue_size: int = _DEFAULT_QUEUE_MAXSIZE,
    ) -> None:
        self._paths = paths or resolve_database_paths(
            data_dir=data_dir,
            db_path_override=db_path_override,
            allow_db_path_override=allow_db_path_override,
        )
        self._max_queue_size = max(1, max_queue_size)
        # Reserve 1 extra internal slot so shutdown sentinel always enqueues after _closing=True.
        self._queue: queue.Queue[_WorkItem | None] = queue.Queue(maxsize=self._max_queue_size + 1)
        self._state_lock = threading.Lock()
        self._started = False
        self._closing = False
        self._closed = False
        self._ready_event = threading.Event()
        self._init_error: BaseException | None = None
        self._thread: threading.Thread | None = None
        self._owning_thread_id: int | None = None
        self._journal_mode = "unknown"
        self._foreign_keys_enabled = False
        self._fts5_verified = False
        self._schema_version = 0
        self._startup_ms = 0.0
        self._migration_summary: MigrationSummary | None = None

    @property
    def paths(self) -> ResolvedDatabasePaths:
        return self._paths

    @property
    def migration_summary(self) -> MigrationSummary | None:
        return self._migration_summary

    def status(self) -> DbStatus:
        with self._state_lock:
            is_open = self._started and not self._closed
        return DbStatus(
            is_open=is_open,
            is_memory=self._paths.is_memory,
            journal_mode=self._journal_mode,
            foreign_keys_enabled=self._foreign_keys_enabled,
            fts5_verified=self._fts5_verified,
            schema_version=self._schema_version,
            owning_thread_id=self._owning_thread_id,
            pending_queue_size=self._queue.qsize(),
            startup_ms=self._startup_ms,
        )

    def start(self) -> DbStatus:
        """Start the dedicated DB thread, configure PRAGMAs/FTS5, and run pending migrations."""
        with self._state_lock:
            if self._started:
                if self._init_error is not None:
                    raise StorageInitializationError(str(self._init_error))
                return self.status()
            if self._closed:
                raise StorageInitializationError("Cannot restart a closed DbWorker instance.")
            self._started = True
            thread = threading.Thread(
                target=self._thread_main,
                name="saarthi-db-worker",
                daemon=True,
            )
            self._thread = thread
            thread.start()

        self._ready_event.wait(timeout=15.0)
        if not self._ready_event.is_set():
            raise StorageInitializationError("Timed out initializing SQLite DbWorker thread.")
        if self._init_error is not None:
            if isinstance(self._init_error, StorageInitializationError):
                raise self._init_error
            raise StorageInitializationError(
                f"SQLite initialization failed: {self._init_error}"
            ) from self._init_error
        return self.status()

    def _thread_main(self) -> None:
        started_t = time.perf_counter()
        self._owning_thread_id = threading.get_ident()
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(
                self._paths.sqlite_target,
                check_same_thread=True,
                isolation_level=None,
                timeout=5.0,
            )
            journal, fk_ok, fts_ok = _verify_sqlite_pragmas_and_fts5(
                conn,
                is_memory=self._paths.is_memory,
            )
            summary = run_migrations(conn, backups_dir=self._paths.backups_dir)
            self._journal_mode = journal
            self._foreign_keys_enabled = fk_ok
            self._fts5_verified = fts_ok
            self._schema_version = summary.current_version
            self._migration_summary = summary
            self._startup_ms = round((time.perf_counter() - started_t) * 1000.0, 2)
        except BaseException as exc:
            self._init_error = exc
            if conn is not None:
                with contextlib.suppress(sqlite3.Error):
                    conn.close()
                conn = None
            self._ready_event.set()
            return

        self._ready_event.set()

        try:
            while True:
                item = self._queue.get()
                if item is None:
                    self._queue.task_done()
                    break
                try:
                    if item.future is not None and item.future.cancelled():
                        continue
                    result = item.fn(conn)
                    self._resolve_item(item, result=result)
                except BaseException as exc:
                    if conn.in_transaction:
                        with contextlib.suppress(sqlite3.Error):
                            conn.execute("ROLLBACK;")
                    self._resolve_item(item, error=exc)
                finally:
                    self._queue.task_done()
        finally:
            try:
                if not self._paths.is_memory:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except sqlite3.Error as exc:
                logger.warning("WAL checkpoint during DB close reported issue: %s", exc)
            try:
                conn.close()
            except sqlite3.Error as exc:
                logger.warning("SQLite close reported issue: %s", exc)
            with self._state_lock:
                self._closed = True

    @staticmethod
    def _resolve_item(
        item: _WorkItem,
        *,
        result: object = None,
        error: BaseException | None = None,
    ) -> None:
        if item.sync_done is not None:
            item.sync_result = result
            item.sync_error = error
            item.sync_done.set()
            return

        if item.loop is None or item.future is None:
            return

        fut = item.future

        def _complete() -> None:
            if fut.done():
                return
            if error is not None:
                fut.set_exception(error)
            else:
                fut.set_result(result)

        with contextlib.suppress(RuntimeError):
            item.loop.call_soon_threadsafe(_complete)

    async def execute(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """
        Submit a SQLite operation to execute on the single owning DbWorker thread.
        Awaiting caller cancellation leaves any already-started SQLite transaction atomic.
        """
        loop = asyncio.get_running_loop()
        future: asyncio.Future[object] = loop.create_future()
        item = _WorkItem(fn=fn, loop=loop, future=future)

        with self._state_lock:
            if not self._started:
                raise StorageInitializationError("DbWorker has not been started.")
            if self._closing or self._closed:
                raise StorageBusyError("Database worker is shutting down and rejects new work.")
            if self._queue.qsize() >= self._max_queue_size:
                raise StorageBusyError("Database operation queue limit reached.")
            try:
                self._queue.put_nowait(item)
            except queue.Full as exc:
                raise StorageBusyError("Database operation queue is full.") from exc

        result = await future
        return result  # type: ignore[return-value]

    async def execute_tx(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """Run a callable inside an explicit BEGIN IMMEDIATE ... COMMIT/ROLLBACK transaction."""

        def _wrapped(conn: sqlite3.Connection) -> T:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                out = fn(conn)
                conn.execute("COMMIT;")
                return out
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

        return await self.execute(_wrapped)

    def execute_sync(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """Synchronous submission helper for startup/teardown lifecycle callers."""
        done = threading.Event()
        item = _WorkItem(fn=fn, loop=None, future=None, sync_done=done)
        with self._state_lock:
            if not self._started:
                raise StorageInitializationError("DbWorker has not been started.")
            if self._closing or self._closed:
                raise StorageBusyError("Database worker is shutting down.")
            if self._queue.qsize() >= self._max_queue_size:
                raise StorageBusyError("Database operation queue limit reached.")
            try:
                self._queue.put_nowait(item)
            except queue.Full as exc:
                raise StorageBusyError("Database operation queue is full.") from exc
        done.wait(timeout=30.0)
        if not done.is_set():
            raise StorageBusyError("Timed out awaiting synchronous DB operation.")
        if item.sync_error is not None:
            raise item.sync_error
        return item.sync_result  # type: ignore[return-value]

    def close_sync(self, timeout_seconds: float = 5.0) -> None:
        """Drain queued work, checkpoint WAL, and close connection on owning thread."""
        with self._state_lock:
            if not self._started or self._closed:
                self._closed = True
                return
            if self._closing:
                thread_ref = self._thread
            else:
                self._closing = True
                self._queue.put(None)
                thread_ref = self._thread

        if thread_ref is not None and thread_ref.is_alive():
            thread_ref.join(timeout=timeout_seconds)

    async def close(self, timeout_seconds: float = 5.0) -> None:
        """Async wrapper stopping DbWorker cleanly without blocking the event loop."""
        await asyncio.to_thread(self.close_sync, timeout_seconds)
