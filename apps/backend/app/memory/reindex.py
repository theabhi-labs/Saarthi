"""
Non-blocking, resumable, Incognito-aware SQLite memory keyword re-index coordinator
(Phase 6 Stage 6.4.4 backward-compatibility gate).

Guarantees:
- Re-indexes every existing `memory_items` row across all statuses & sensitivities.
- Updates ONLY `keywords_normalized` (preserving IDs, content, sensitivity, status,
  pinned state, timestamps, provenance, and retention metadata).
- Runs each batch atomically in SQLite `BEGIN IMMEDIATE` under an Incognito-coordinated
  `PersistentOperationLease` (`memory_reindex`) alongside the `user_settings` checkpoint.
- Yields between batches based on `DbWorker` queue depth so interactive retrieval P95
  remains < 50 ms even on 50,000-row databases.
- Detects and repairs pre-existing FTS5 desynchronization cleanly off startup critical path.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from app.core.lifecycle import ActiveOperationTracker, TrackedOperation
from app.memory.normalizer import KEYWORD_NORMALIZER_VERSION, build_normalized_keywords
from app.storage.db_worker import DbWorker
from app.storage.exceptions import StorageAccessDeniedError, StorageError
from app.storage.incognito import IncognitoSessionRegistry, PersistentOperationLease
from app.storage.repository import ReindexBatchOutcome, StorageRepository

logger = logging.getLogger("saarthi.memory.reindex")

DEFAULT_REINDEX_BATCH_SIZE = 12
DEFAULT_INTER_BATCH_DELAY_SECONDS = 0.020
DEFAULT_QUEUE_BACKOFF_DELAY_SECONDS = 0.050


class ReindexCheckpointState(BaseModel):
    """Strict persisted checkpoint contract stored inside user_settings."""

    model_config = ConfigDict(extra="forbid")

    target_version: int = Field(ge=1)
    completed: bool
    cursor_id: str = Field(max_length=128)
    processed_rows: int = Field(default=0, ge=0)
    updated_at: str | None = None


@dataclass(frozen=True)
class ReindexRunSummary:
    """Deterministic diagnostic summary for tests and lifecycle reporting."""

    status: str
    target_version: int
    batches_executed: int
    rows_scanned: int
    rows_updated: int
    fts_repaired: bool
    completed: bool


def parse_reindex_checkpoint(
    raw_json: str | None,
    *,
    expected_version: int = KEYWORD_NORMALIZER_VERSION,
) -> tuple[ReindexCheckpointState, bool]:
    """
    Parse checkpoint safely. Missing, corrupted, malformed, or older-version checkpoints
    reset safely to a fresh uncompleted scan (`cursor_id=""`) rather than skipping rows.
    Returns `(state, was_reset_due_to_corruption)`.
    """
    if raw_json is None:
        return (
            ReindexCheckpointState(
                target_version=expected_version,
                completed=False,
                cursor_id="",
                processed_rows=0,
            ),
            False,
        )
    try:
        parsed = ReindexCheckpointState.model_validate_json(raw_json)
    except Exception:
        logger.warning(
            "Corrupted memory re-index checkpoint detected; resetting to safe full re-scan."
        )
        return (
            ReindexCheckpointState(
                target_version=expected_version,
                completed=False,
                cursor_id="",
                processed_rows=0,
            ),
            True,
        )

    if parsed.target_version != expected_version:
        return (
            ReindexCheckpointState(
                target_version=expected_version,
                completed=False,
                cursor_id="",
                processed_rows=0,
            ),
            False,
        )
    return parsed, False


class MemoryReindexCoordinator:
    """
    Resumable background coordinator synchronizing legacy `memory_items.keywords_normalized`
    to `KEYWORD_NORMALIZER_VERSION` without blocking startup or violating Incognito/shutdown.
    """

    def __init__(
        self,
        repository: StorageRepository,
        *,
        incognito_registry: IncognitoSessionRegistry | None = None,
        db_worker: DbWorker | None = None,
        operation_tracker: ActiveOperationTracker | None = None,
        batch_size: int = DEFAULT_REINDEX_BATCH_SIZE,
        inter_batch_delay_seconds: float = DEFAULT_INTER_BATCH_DELAY_SECONDS,
        queue_backoff_delay_seconds: float = DEFAULT_QUEUE_BACKOFF_DELAY_SECONDS,
        target_version: int = KEYWORD_NORMALIZER_VERSION,
    ) -> None:
        self._repo = repository
        self._incognito = incognito_registry or repository.incognito_registry
        self._worker = db_worker
        self._tracker = operation_tracker
        self._batch_size = max(1, min(int(batch_size), 500))
        self._inter_batch_delay = max(0.0, float(inter_batch_delay_seconds))
        self._queue_backoff_delay = max(self._inter_batch_delay, float(queue_backoff_delay_seconds))
        self._target_version = max(1, int(target_version))
        self._lifecycle_lock = asyncio.Lock()
        self._accepting = True
        self._active_task: asyncio.Task[ReindexRunSummary] | None = None
        self._active_cancel_event: asyncio.Event | None = None
        self._last_summary: ReindexRunSummary | None = None

    @property
    def last_summary(self) -> ReindexRunSummary | None:
        return self._last_summary

    def is_running(self) -> bool:
        return self._active_task is not None and not self._active_task.done()

    def is_completed_for_current_version(self) -> bool:
        """Return True once this coordinator has verified completion for its target version."""
        summary = self._last_summary
        return (
            summary is not None
            and summary.completed
            and summary.target_version == self._target_version
        )

    def stop_accepting(self) -> None:
        """Prevent new background scheduling and signal cancellation on active batch loop."""
        self._accepting = False
        if self._active_cancel_event is not None:
            self._active_cancel_event.set()

    async def schedule_if_needed(self) -> asyncio.Task[ReindexRunSummary] | None:
        """
        Inspect checkpoint without blocking startup and launch background coordinator only
        when Normal mode is active and re-indexing for `target_version` is incomplete.
        """
        async with self._lifecycle_lock:
            if not self._accepting or not self._incognito.is_normal_mode_active():
                return None
            if self._active_task is not None and not self._active_task.done():
                return self._active_task

            raw_ckpt = await self._repo.get_reindex_checkpoint_raw()
            state, _corrupted = parse_reindex_checkpoint(
                raw_ckpt,
                expected_version=self._target_version,
            )
            if state.completed and state.target_version == self._target_version:
                self._last_summary = ReindexRunSummary(
                    status="already_complete",
                    target_version=self._target_version,
                    batches_executed=0,
                    rows_scanned=0,
                    rows_updated=0,
                    fts_repaired=False,
                    completed=True,
                )
                return None

            # Fast O(1) short-circuit on empty databases so no background task or lease
            # lingers when there are zero existing memory rows to re-index.
            if not await self._repo.has_any_memory_items():
                lease = self._incognito.acquire_memory_reindex_lease(
                    operation_id=f"reindex_v{self._target_version}_empty",
                )
                try:
                    outcome = await self._repo.run_reindex_batch_with_lease(
                        cursor_id=state.cursor_id,
                        batch_size=self._batch_size,
                        target_version=self._target_version,
                        prior_processed_rows=state.processed_rows,
                        lease=lease,
                        build_keywords_fn=build_normalized_keywords,
                        verify_fts_on_complete=True,
                    )
                finally:
                    self._incognito.release_persistent_lease(lease)
                self._last_summary = ReindexRunSummary(
                    status="completed",
                    target_version=self._target_version,
                    batches_executed=1,
                    rows_scanned=outcome.scanned_rows,
                    rows_updated=outcome.updated_rows,
                    fts_repaired=outcome.fts_repaired,
                    completed=outcome.completed,
                )
                return None

            cancel_ev = asyncio.Event()
            loop = asyncio.get_running_loop()
            self._active_cancel_event = cancel_ev
            self._incognito.register_reindex_handle(cancel_ev, loop)

            task = asyncio.create_task(
                self._run_loop(initial_state=state, cancel_event=cancel_ev),
                name="saarthi_memory_reindex",
            )
            self._active_task = task
            if self._tracker is not None:
                tracked: TrackedOperation = self._tracker.register(
                    op_id=f"memory_reindex:v{self._target_version}",
                    kind="memory",
                    cancel_event=cancel_ev,
                    task=task,
                )
            else:
                tracked = None  # type: ignore[assignment]

            def _cleanup(done: asyncio.Task[ReindexRunSummary]) -> None:
                self._incognito.unregister_reindex_handle(cancel_ev)
                if self._tracker is not None and tracked is not None:
                    self._tracker.finish(tracked)
                if self._active_task is done:
                    self._active_task = None
                if self._active_cancel_event is cancel_ev:
                    self._active_cancel_event = None
                with contextlib.suppress(BaseException):
                    if not done.cancelled():
                        _ = done.exception()

            task.add_done_callback(_cleanup)
            return task

    async def _sleep_interruptible(self, delay_seconds: float, cancel_event: asyncio.Event) -> bool:
        if delay_seconds <= 0.0:
            return not cancel_event.is_set()
        try:
            await asyncio.wait_for(cancel_event.wait(), timeout=delay_seconds)
            return False
        except TimeoutError:
            return not cancel_event.is_set()

    async def _run_loop(
        self,
        *,
        initial_state: ReindexCheckpointState,
        cancel_event: asyncio.Event,
    ) -> ReindexRunSummary:
        cursor_id = initial_state.cursor_id
        processed_rows = initial_state.processed_rows
        batches = 0
        total_scanned = 0
        total_updated = 0
        any_repaired = False
        completed = False
        status_label = "completed"

        while True:
            if cancel_event.is_set() or not self._accepting:
                status_label = "cancelled"
                break
            if not self._incognito.is_normal_mode_active():
                status_label = "paused_incognito"
                break

            lease: PersistentOperationLease | None = None
            try:
                lease = self._incognito.acquire_memory_reindex_lease(
                    operation_id=f"reindex_v{self._target_version}_b{batches}",
                )
                outcome: ReindexBatchOutcome = await self._repo.run_reindex_batch_with_lease(
                    cursor_id=cursor_id,
                    batch_size=self._batch_size,
                    target_version=self._target_version,
                    prior_processed_rows=processed_rows,
                    lease=lease,
                    build_keywords_fn=build_normalized_keywords,
                    verify_fts_on_complete=True,
                )
            except asyncio.CancelledError:
                status_label = "cancelled"
                break
            except StorageAccessDeniedError:
                status_label = "paused_incognito"
                break
            except (StorageError, Exception) as exc:
                logger.warning(
                    "Memory re-index batch interrupted cleanly error_type=%s",
                    type(exc).__name__,
                )
                status_label = "failed"
                break
            finally:
                if lease is not None:
                    self._incognito.release_persistent_lease(lease)

            batches += 1
            total_scanned += outcome.scanned_rows
            total_updated += outcome.updated_rows
            any_repaired = any_repaired or outcome.fts_repaired
            cursor_id = outcome.next_cursor_id
            processed_rows = outcome.processed_total

            if outcome.completed:
                completed = True
                status_label = "completed"
                break

            pending_q = self._worker.status().pending_queue_size if self._worker is not None else 0
            delay = self._queue_backoff_delay if pending_q > 0 else self._inter_batch_delay
            if not await self._sleep_interruptible(delay, cancel_event):
                status_label = (
                    "paused_incognito"
                    if not self._incognito.is_normal_mode_active()
                    else "cancelled"
                )
                break

        summary = ReindexRunSummary(
            status=status_label,
            target_version=self._target_version,
            batches_executed=batches,
            rows_scanned=total_scanned,
            rows_updated=total_updated,
            fts_repaired=any_repaired,
            completed=completed,
        )
        self._last_summary = summary
        if completed:
            logger.info(
                "Memory keyword re-index completed v=%d batches=%d scanned=%d "
                "updated=%d fts_repaired=%s",
                self._target_version,
                batches,
                total_scanned,
                total_updated,
                any_repaired,
            )
        return summary

    async def shutdown(self, *, timeout_seconds: float = 2.0) -> bool:
        """
        Cooperatively cancel and drain the active re-index task within a bounded timeout
        before DbWorker closes. Returns True if cleanly drained, False on timeout.
        """
        self.stop_accepting()
        task = self._active_task
        if task is None or task.done():
            return True

        task.cancel()
        done, _pending = await asyncio.wait(
            {task},
            timeout=max(0.01, float(timeout_seconds)),
        )
        if not done:
            logger.warning(
                "Memory re-index task did not finish within %.2fs shutdown drain.", timeout_seconds
            )
            return False
        with contextlib.suppress(BaseException):
            if not task.cancelled():
                _ = task.exception()
        return True
