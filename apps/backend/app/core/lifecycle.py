"""Active request and background-task lifecycle tracking for clean bounded shutdown."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from typing import Literal

logger = logging.getLogger("saarthi.lifecycle")

OperationKind = Literal["chat", "stream", "voice_stt", "voice_tts", "memory"]


@dataclass
class TrackedOperation:
    """In-flight sidecar operation tracked until finally/unwind completes."""

    op_id: str
    kind: OperationKind
    cancel_event: asyncio.Event
    done_event: asyncio.Event
    task: asyncio.Task[object] | None = None


def _consume_task_exception(task: asyncio.Task[object]) -> None:
    if task.cancelled():
        return
    with contextlib.suppress(Exception):
        _ = task.exception()


class ActiveOperationTracker:
    """
    Tracks active HTTP/SSE/voice operations so shutdown can signal cancellation and
    await actual handler/task unwind within a bounded timeout before closing SQLite.
    """

    def __init__(self) -> None:
        self._ops: dict[str, TrackedOperation] = {}

    @property
    def active_count(self) -> int:
        return len(self._ops)

    def register(
        self,
        op_id: str,
        *,
        kind: OperationKind,
        cancel_event: asyncio.Event,
        task: asyncio.Task[object] | None = None,
    ) -> TrackedOperation:
        resolved_task = task if task is not None else asyncio.current_task()
        op = TrackedOperation(
            op_id=op_id,
            kind=kind,
            cancel_event=cancel_event,
            done_event=asyncio.Event(),
            task=resolved_task,
        )
        self._ops[op_id] = op
        return op

    def bind_current_task(self, op: TrackedOperation | None) -> None:
        """Re-bind the active asyncio Task (e.g. inside SSE event_generator)."""
        if op is None:
            return
        cur = asyncio.current_task()
        if cur is not None:
            op.task = cur

    def finish(self, op: TrackedOperation | None) -> None:
        """Mark an operation finished and remove it idempotently."""
        if op is None:
            return
        op.done_event.set()
        if self._ops.get(op.op_id) is op:
            self._ops.pop(op.op_id, None)

    def cancel_all(self) -> int:
        """Signal cooperative cancellation on all tracked operations."""
        count = 0
        for op in list(self._ops.values()):
            if not op.cancel_event.is_set():
                count += 1
            op.cancel_event.set()
        return count

    async def drain(self, *, timeout_seconds: float = 2.0) -> int:
        """
        Signal cancellation and await completion of tracked operations up to `timeout_seconds`.
        If a provider or handler remains stuck past timeout, attempt bounded task cancellation,
        attach exception-consuming callbacks, and clear remaining entries so shutdown proceeds.
        Returns the number of operations still unfinished after forced fallback.
        """
        current = asyncio.current_task()
        pending = [
            op
            for op in list(self._ops.values())
            if not op.done_event.is_set() and op.task is not current
        ]
        if not pending:
            return 0

        for op in pending:
            op.cancel_event.set()

        effective_timeout = max(0.01, float(timeout_seconds))
        try:
            await asyncio.wait_for(
                asyncio.gather(*(op.done_event.wait() for op in pending)),
                timeout=effective_timeout,
            )
            return 0
        except TimeoutError:
            still_running = [op for op in pending if not op.done_event.is_set()]
            logger.warning(
                "Shutdown drain timeout (%.2fs) reached with %d active operations; "
                "forcing task cancellation fallback.",
                effective_timeout,
                len(still_running),
            )
            for op in still_running:
                if op.task is not None and not op.task.done() and op.task is not current:
                    op.task.add_done_callback(_consume_task_exception)
                    op.task.cancel()

            grace = min(0.25, max(0.02, effective_timeout))
            with contextlib.suppress(TimeoutError, Exception):
                await asyncio.wait_for(
                    asyncio.gather(*(op.done_event.wait() for op in still_running)),
                    timeout=grace,
                )

            unfinished = [op for op in still_running if not op.done_event.is_set()]
            for op in still_running:
                if self._ops.get(op.op_id) is op:
                    self._ops.pop(op.op_id, None)
            return len(unfinished)
