"""Authenticated Chat, SSE Streaming, Cancellation, and AI Status endpoints."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import anyio
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.types import Send

from app.ai.base import AIProvider
from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.schemas import (
    AIProviderStatus,
    ChatGenerationRequest,
    ChatGenerationResponse,
    StreamCitationItem,
    StreamCitationsEvent,
    StreamCompleteEvent,
    StreamDeltaEvent,
    StreamErrorEvent,
)
from app.core.lifecycle import ActiveOperationTracker, TrackedOperation
from app.core.security import verify_bearer_auth
from app.memory.exceptions import (
    MemoryAuthorizationError,
    MemoryPolicyUnavailableError,
    MemoryServiceError,
)
from app.memory.extractor import ExtractionTriggerRequest, MemoryExtractionOrchestrator
from app.memory.retriever import (
    MemoryRetriever,
    RetrievalRequest,
    RetrievalResult,
    build_stream_citation_item,
)
from app.storage.exceptions import (
    CitationEligibilityStaleError,
    StorageAccessDeniedError,
    StorageBusyError,
    StorageError,
)
from app.storage.incognito import (
    ExtractionAdmission,
    IncognitoSessionRegistry,
    PersistentOperationLease,
    ProviderDispatchAdmission,
    SessionModeSnapshot,
)
from app.storage.repository import StorageRepository

logger = logging.getLogger("saarthi.api.chat")

router = APIRouter(prefix="/api/v1", tags=["ai"], dependencies=[Depends(verify_bearer_auth)])


class CancelResponse(BaseModel):
    """Cancellation acknowledgment payload."""

    request_id: str
    cancelled: bool


@dataclass(frozen=True)
class _PreparedChatMemory:
    """Internal per-turn snapshot and retrieval result prepared before provider invocation."""

    snapshot: SessionModeSnapshot | None
    retrieval: RetrievalResult | None
    memory_context: str | None


def _get_provider(request: Request) -> AIProvider:
    return request.app.state.ai_provider  # type: ignore[no-any-return]


def _get_active_requests(request: Request) -> dict[str, asyncio.Event]:
    return request.app.state.active_requests  # type: ignore[no-any-return]


def _get_incognito_registry(request: Request) -> IncognitoSessionRegistry | None:
    return getattr(request.app.state, "incognito_registry", None)


def _get_operation_tracker(request: Request) -> ActiveOperationTracker | None:
    return getattr(request.app.state, "active_operations", None)


def _get_memory_retriever(request: Request) -> MemoryRetriever | None:
    return getattr(request.app.state, "memory_retriever", None)


def _get_storage_repository(request: Request) -> StorageRepository | None:
    repo: StorageRepository | None = getattr(request.app.state, "storage_repository", None)
    if repo is not None:
        return repo
    retriever = _get_memory_retriever(request)
    if retriever is not None:
        return getattr(retriever, "_repo", None)
    return None


def _format_sse(event_name: str, payload: BaseModel) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload.model_dump())}\n\n"


class _AutoClosingStreamingResponse(StreamingResponse):
    """
    Guarantees the SSE async generator is explicitly `aclose()`d on ASGI client
    disconnect even when Starlette cancels `stream_response` while suspended on `send()`.
    """

    async def stream_response(self, send: Send) -> None:
        try:
            await super().stream_response(send)
        finally:
            aclose: Any = getattr(self.body_iterator, "aclose", None)
            if callable(aclose):
                with anyio.CancelScope(shield=True), contextlib.suppress(BaseException):
                    await aclose()


def _record_extraction_diag(http_request: Request, key: str) -> None:
    stats: dict[str, int] | None = getattr(
        http_request.app.state, "extraction_schedule_stats", None
    )
    if stats is None:
        stats = {}
        http_request.app.state.extraction_schedule_stats = stats
    stats[key] = stats.get(key, 0) + 1


def _parse_chat_session_headers(
    x_saarthi_session_id: str | None,
    x_saarthi_incognito: str | None,
) -> tuple[bool, str | None, bool]:
    header_present = x_saarthi_session_id is not None
    sid = x_saarthi_session_id.strip() if x_saarthi_session_id else None
    claimed_incog = bool(
        x_saarthi_incognito is not None and x_saarthi_incognito.strip().lower() in ("1", "true")
    )
    return header_present, sid, claimed_incog


async def _prepare_chat_memory_context(
    payload: ChatGenerationRequest,
    http_request: Request,
    *,
    session_header_present: bool,
    session_id: str | None,
    claimed_incognito: bool,
    cancel_event: asyncio.Event | None = None,
) -> _PreparedChatMemory:
    """
    Shared retrieval preparation pipeline used identically by /chat and /chat/stream.
    Enforces session identity, Incognito, per-turn use_memory pause (Decision D2), and
    corrupted policy fail-closed 503 behavior (Decision D3).
    """
    registry = _get_incognito_registry(http_request)
    if session_header_present and not session_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "SESSION_ID_REQUIRED",
                "message": "Valid session identity is required when session header is provided.",
                "retryable": False,
                "request_id": payload.request_id,
            },
        )

    # Missing session ID (legacy/test callers) -> preserve backward compatibility with zero memory.
    if session_id is None:
        if cancel_event is not None and registry is not None:
            registry.track_pending_request(
                request_id=payload.request_id,
                snapshot=None,
                cancel_event=cancel_event,
                loop=asyncio.get_running_loop(),
            )
        if claimed_incognito or (registry is not None and registry.current_mode == "incognito"):
            return _PreparedChatMemory(snapshot=None, retrieval=None, memory_context=None)
        return _PreparedChatMemory(snapshot=None, retrieval=None, memory_context=None)

    if registry is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "MEMORY_POLICY_UNAVAILABLE",
                "message": "Session trust registry is unavailable.",
                "retryable": False,
                "request_id": payload.request_id,
            },
        )

    try:
        snapshot = registry.capture_session_snapshot(
            session_id=session_id,
            claimed_incognito=claimed_incognito,
        )
    except StorageAccessDeniedError as exc:
        logger.warning(
            "Chat session rejected req=%s code=SESSION_OR_INCOGNITO_REJECTED",
            payload.request_id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "SESSION_OR_INCOGNITO_REJECTED",
                "message": str(exc),
                "retryable": False,
                "request_id": payload.request_id,
            },
        ) from exc

    if cancel_event is not None:
        registry.track_pending_request(
            request_id=payload.request_id,
            snapshot=snapshot,
            cancel_event=cancel_event,
            loop=asyncio.get_running_loop(),
        )

    if snapshot.mode == "incognito" or registry.current_mode == "incognito":
        return _PreparedChatMemory(snapshot=snapshot, retrieval=None, memory_context=None)

    # Decision D2: use_memory=False pauses ALL memory participation for this entire turn.
    if not getattr(http_request.app.state, "accepting_requests", True) or not payload.use_memory:
        return _PreparedChatMemory(snapshot=snapshot, retrieval=None, memory_context=None)

    retriever = _get_memory_retriever(http_request)
    if retriever is None:
        logger.warning(
            "Chat memory retriever unavailable req=%s code=MEMORY_POLICY_UNAVAILABLE",
            payload.request_id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "MEMORY_POLICY_UNAVAILABLE",
                "message": "Memory retrieval policy verifier is unavailable.",
                "retryable": False,
                "request_id": payload.request_id,
            },
        )

    try:
        retrieval = await retriever.retrieve(
            RetrievalRequest(
                request_id=payload.request_id,
                user_message=payload.message,
                recent_turns=payload.history,
                session_snapshot=snapshot,
                client_use_memory=bool(payload.use_memory),
            )
        )
    except MemoryPolicyUnavailableError as exc:
        logger.warning(
            "Chat rejected due to unavailable/corrupted memory policy req=%s code=%s",
            payload.request_id,
            exc.code,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": exc.code,
                "message": exc.message,
                "retryable": False,
                "request_id": payload.request_id,
            },
        ) from exc
    except MemoryAuthorizationError as exc:
        if cancel_event is not None and cancel_event.is_set():
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message="Generation cancelled by user or sidecar shutdown.",
                http_status=499,
                retryable=False,
            ) from exc
        logger.warning(
            "Chat memory gate rejected req=%s code=%s",
            payload.request_id,
            exc.code,
        )
        raise HTTPException(
            status_code=exc.http_status,
            detail={
                "code": exc.code,
                "message": exc.message,
                "retryable": False,
                "request_id": payload.request_id,
            },
        ) from exc

    mem_ctx = retrieval.prompt_block if retrieval.status == "ok" else None
    return _PreparedChatMemory(snapshot=snapshot, retrieval=retrieval, memory_context=mem_ctx)


def _admit_chat_provider_dispatch(
    http_request: Request,
    payload: ChatGenerationRequest,
    prepared: _PreparedChatMemory,
    cancel_event: asyncio.Event,
) -> tuple[str | None, Callable[[], bool]]:
    """
    Atomically verify provider-dispatch eligibility under IncognitoSessionRegistry._lock.
    Prevents invalidated Normal-mode requests or stale memory context from reaching Gemini
    (initial call or retry) if Incognito activated before dispatch.
    """
    if cancel_event.is_set() or not getattr(http_request.app.state, "accepting_requests", True):
        cancel_event.set()
        raise AIProviderError(
            code=AIErrorCode.REQUEST_CANCELLED,
            safe_message="Generation cancelled by user or sidecar shutdown.",
            http_status=499,
            retryable=False,
        )

    registry = _get_incognito_registry(http_request)
    if registry is None:
        return None, lambda: not cancel_event.is_set()

    try:
        admission: ProviderDispatchAdmission = registry.admit_provider_dispatch(
            request_id=payload.request_id,
            snapshot=prepared.snapshot,
            cancel_event=cancel_event,
            loop=asyncio.get_running_loop(),
        )
    except StorageAccessDeniedError as exc:
        _record_extraction_diag(http_request, "suppressed_stale_snapshot")
        cancel_event.set()
        raise AIProviderError(
            code=AIErrorCode.REQUEST_CANCELLED,
            safe_message=(
                "Generation cancelled because session mode changed before provider dispatch."
            ),
            http_status=499,
            retryable=False,
        ) from exc

    effective_memory: str | None = None
    if (
        payload.use_memory
        and admission.memory_allowed
        and prepared.snapshot is not None
        and prepared.snapshot.mode == "normal"
        and registry.is_snapshot_policy_current(prepared.snapshot)
    ):
        effective_memory = prepared.memory_context

    def _dispatch_guard() -> bool:
        return (not cancel_event.is_set()) and registry.is_admission_valid(admission)

    return effective_memory, _dispatch_guard


def _schedule_post_turn_extraction(
    http_request: Request,
    payload: ChatGenerationRequest,
    assistant_reply: str,
    *,
    session_id: str | None,
    claimed_incognito: bool,
    prepared: _PreparedChatMemory,
) -> None:
    """
    Trigger decoupled non-blocking post-turn extraction and recall bookkeeping ONLY when
    use_memory=True, an authoritative normal-mode snapshot exists with unchanged policy &
    generation, and Incognito is inactive. Runs admission under active terminal delivery
    lease so no gap exists before releasing terminal delivery.
    """
    if not getattr(http_request.app.state, "accepting_requests", True):
        _record_extraction_diag(http_request, "skipped_shutting_down")
        return

    if not payload.use_memory:
        _record_extraction_diag(http_request, "skipped_use_memory_false")
        return

    registry = _get_incognito_registry(http_request)
    if prepared.snapshot is None or session_id is None:
        if claimed_incognito or (registry is not None and registry.current_mode == "incognito"):
            _record_extraction_diag(http_request, "skipped_stale_or_incognito_snapshot")
            return
        _record_extraction_diag(http_request, "rejected_session_id_required")
        logger.warning(
            "Post-turn memory extraction rejected req=%s code=SESSION_ID_REQUIRED",
            payload.request_id,
        )
        return

    if registry is None or not registry.is_snapshot_valid_for_persistence(prepared.snapshot):
        _record_extraction_diag(http_request, "skipped_stale_or_incognito_snapshot")
        return

    if not registry.is_snapshot_policy_current(prepared.snapshot):
        _record_extraction_diag(http_request, "skipped_policy_changed")
        return

    try:
        extractor: MemoryExtractionOrchestrator | None = getattr(
            http_request.app.state, "memory_extractor", None
        )
        if extractor is None:
            _record_extraction_diag(http_request, "extractor_unavailable")
        else:
            ext_adm: ExtractionAdmission | None = None
            try:
                ext_adm = registry.admit_background_extraction(
                    snapshot=prepared.snapshot,
                    turn_id=payload.request_id,
                    loop=asyncio.get_running_loop(),
                )
            except StorageAccessDeniedError:
                _record_extraction_diag(http_request, "skipped_stale_or_incognito_snapshot")
                ext_adm = None

            if ext_adm is not None:
                task = extractor.schedule_turn_extraction(
                    ExtractionTriggerRequest(
                        turn_id=payload.request_id,
                        user_message=payload.message[:8000],
                        assistant_reply=assistant_reply[:8000],
                        turn_completed=True,
                        turn_cancelled=False,
                        turn_failed=False,
                    ),
                    session_id=session_id,
                    claimed_incognito=claimed_incognito,
                    extraction_admission=ext_adm,
                )
                if task is None:
                    _record_extraction_diag(http_request, "skipped")
                else:
                    _record_extraction_diag(http_request, "scheduled")

                    def _on_done(done_task: asyncio.Task[object]) -> None:
                        if done_task.cancelled():
                            _record_extraction_diag(http_request, "task_cancelled")
                            return
                        exc = done_task.exception()
                        if exc is not None:
                            _record_extraction_diag(http_request, "task_failed")
                            logger.warning(
                                "Post-turn memory extraction task failed req=%s error_type=%s",
                                payload.request_id,
                                type(exc).__name__,
                            )

                    task.add_done_callback(_on_done)
    except MemoryServiceError as exc:
        _record_extraction_diag(http_request, f"rejected_{exc.code.lower()}")
        logger.warning(
            "Post-turn memory extraction rejected req=%s code=%s",
            payload.request_id,
            exc.code,
        )
    except Exception as exc:
        _record_extraction_diag(http_request, "schedule_error")
        logger.warning(
            "Post-turn memory extraction scheduling failed req=%s error_type=%s",
            payload.request_id,
            type(exc).__name__,
        )

    # Non-blocking last_recalled_at bookkeeping for recalled memories (unchanged mode/policy only)
    retriever = _get_memory_retriever(http_request)
    retrieval = prepared.retrieval
    if (
        retriever is not None
        and retrieval is not None
        and retrieval.status == "ok"
        and retrieval.retrieved_ids
        and registry.is_snapshot_valid_for_persistence(prepared.snapshot)
        and registry.is_snapshot_policy_current(prepared.snapshot)
    ):
        recall_tasks: set[asyncio.Task[int]] | None = getattr(
            http_request.app.state, "recall_tasks", None
        )
        recall_task = asyncio.create_task(
            retriever.record_recall(list(retrieval.retrieved_ids), snapshot=prepared.snapshot)
        )
        if recall_tasks is not None:
            recall_tasks.add(recall_task)

        def _on_recall_done(done: asyncio.Task[int]) -> None:
            if recall_tasks is not None:
                recall_tasks.discard(done)
            if done.cancelled():
                return
            exc = done.exception()
            if exc is not None and not isinstance(exc, StorageAccessDeniedError | StorageError):
                logger.warning(
                    "Memory recall bookkeeping failed req=%s error_type=%s",
                    payload.request_id,
                    type(exc).__name__,
                )

        recall_task.add_done_callback(_on_recall_done)


@asynccontextmanager
async def _terminal_delivery_transaction(
    *,
    http_request: Request,
    payload: ChatGenerationRequest,
    prepared: _PreparedChatMemory,
    assistant_reply: str,
    session_id: str | None,
    claimed_incognito: bool,
    cancel_event: asyncio.Event,
    allow_shutdown_degraded: bool = False,
) -> AsyncIterator[list[StreamCitationItem]]:
    """
    Universal terminal-delivery admission, bounded citation freshness validation,
    irrevocable `committed_complete` linearization, post-turn extraction/recall admission,
    and guaranteed lease cleanup on every normal, cancel, error, or disconnect exit.
    """
    if not getattr(http_request.app.state, "accepting_requests", True):
        if allow_shutdown_degraded:
            yield []
            return
        cancel_event.set()
        raise AIProviderError(
            code=AIErrorCode.REQUEST_CANCELLED,
            safe_message="Generation cancelled by user or sidecar shutdown.",
            http_status=499,
            retryable=False,
        )

    if cancel_event.is_set():
        cancel_event.set()
        raise AIProviderError(
            code=AIErrorCode.REQUEST_CANCELLED,
            safe_message="Generation cancelled by user or sidecar shutdown.",
            http_status=499,
            retryable=False,
        )

    registry = _get_incognito_registry(http_request)
    if registry is None:
        yield []
        return

    candidate_items = (
        list(prepared.retrieval.items[:5])
        if (
            payload.use_memory
            and bool(assistant_reply.strip())
            and prepared.snapshot is not None
            and prepared.snapshot.mode == "normal"
            and prepared.retrieval is not None
            and prepared.retrieval.status == "ok"
            and prepared.retrieval.items
        )
        else []
    )
    has_citations = bool(candidate_items)

    lease: PersistentOperationLease | None = None
    try:
        try:
            lease = registry.acquire_terminal_delivery_lease(
                request_id=payload.request_id,
                snapshot=prepared.snapshot,
                has_citations=has_citations,
                cancel_event=cancel_event,
            )
        except CitationEligibilityStaleError:
            has_citations = False
            candidate_items = []
            try:
                lease = registry.acquire_terminal_delivery_lease(
                    request_id=payload.request_id,
                    snapshot=prepared.snapshot,
                    has_citations=False,
                    cancel_event=cancel_event,
                )
            except StorageAccessDeniedError as exc:
                cancel_event.set()
                raise AIProviderError(
                    code=AIErrorCode.REQUEST_CANCELLED,
                    safe_message=str(exc),
                    http_status=499,
                    retryable=False,
                ) from exc
        except StorageAccessDeniedError as exc:
            cancel_event.set()
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message=str(exc),
                http_status=499,
                retryable=False,
            ) from exc

        sanitized_citations: list[StreamCitationItem] = []
        if has_citations and candidate_items and prepared.snapshot is not None:
            repo = _get_storage_repository(http_request)
            if repo is not None:
                try:
                    fresh_map = await repo.revalidate_citations(
                        [
                            (item.memory_id, item.category, item.updated_at)
                            for item in candidate_items
                        ],
                        lease=lease,
                    )
                    if (
                        registry.is_snapshot_policy_current(prepared.snapshot)
                        and prepared.snapshot.mutation_version == registry.current_mutation_version
                    ):
                        for item in candidate_items:
                            fresh = fresh_map.get(item.memory_id)
                            if fresh is None:
                                continue
                            if (
                                fresh.category != item.category
                                or fresh.updated_at != item.updated_at
                            ):
                                continue
                            sanitized_citations.append(
                                build_stream_citation_item(
                                    category=fresh.category,
                                    updated_at=fresh.updated_at,
                                    pinned=fresh.pinned,
                                    order_index=len(sanitized_citations),
                                )
                            )
                except StorageAccessDeniedError as exc:
                    cancel_event.set()
                    raise AIProviderError(
                        code=AIErrorCode.REQUEST_CANCELLED,
                        safe_message=str(exc),
                        http_status=499,
                        retryable=False,
                    ) from exc
                except (StorageBusyError, StorageError, TimeoutError) as exc:
                    logger.warning(
                        "Citation freshness revalidation failed open req=%s error_type=%s",
                        payload.request_id,
                        type(exc).__name__,
                    )
                    sanitized_citations = []

        try:
            registry.commit_terminal_delivery(
                request_id=payload.request_id,
                lease=lease,
                cancel_event=cancel_event,
            )
        except StorageAccessDeniedError as exc:
            cancel_event.set()
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message=str(exc),
                http_status=499,
                retryable=False,
            ) from exc

        _schedule_post_turn_extraction(
            http_request,
            payload,
            assistant_reply,
            session_id=session_id,
            claimed_incognito=claimed_incognito,
            prepared=prepared,
        )
        yield sanitized_citations
    finally:
        registry.release_persistent_lease(lease)


def _ensure_accepting_requests(request: Request, request_id: str) -> None:
    if not getattr(request.app.state, "accepting_requests", True):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": AIErrorCode.PROVIDER_UNAVAILABLE,
                "message": "Local AI sidecar is shutting down.",
                "retryable": True,
                "request_id": request_id,
            },
        )


@router.get("/ai/status", response_model=AIProviderStatus)
async def get_ai_status(request: Request) -> AIProviderStatus:
    """Return safe readiness and configuration status of the active AI provider."""
    provider = _get_provider(request)
    return provider.get_status()


@router.post("/chat", response_model=ChatGenerationResponse)
async def generate_chat_completion(
    payload: ChatGenerationRequest,
    http_request: Request,
    x_saarthi_session_id: str | None = Header(default=None),
    x_saarthi_incognito: str | None = Header(default=None),
) -> ChatGenerationResponse:
    """Synchronous authenticated chat generation endpoint."""
    _ensure_accepting_requests(http_request, payload.request_id)
    provider = _get_provider(http_request)
    active_requests = _get_active_requests(http_request)
    if payload.request_id in active_requests:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "DUPLICATE_REQUEST_ID",
                "message": "A request with this request_id is already active.",
            },
        )

    header_present, sid, incog = _parse_chat_session_headers(
        x_saarthi_session_id,
        x_saarthi_incognito,
    )
    cancel_event = asyncio.Event()
    active_requests[payload.request_id] = cancel_event
    started = time.perf_counter()
    registry = _get_incognito_registry(http_request)
    tracker = _get_operation_tracker(http_request)
    op: TrackedOperation | None = (
        tracker.register(
            op_id=payload.request_id,
            kind="chat",
            cancel_event=cancel_event,
        )
        if tracker is not None
        else None
    )

    try:
        prepared = await _prepare_chat_memory_context(
            payload,
            http_request,
            session_header_present=header_present,
            session_id=sid,
            claimed_incognito=incog,
            cancel_event=cancel_event,
        )
        effective_memory, dispatch_guard = _admit_chat_provider_dispatch(
            http_request,
            payload,
            prepared,
            cancel_event,
        )
        response = await provider.generate(
            payload,
            cancel_event=cancel_event,
            memory_context=effective_memory,
            dispatch_guard=dispatch_guard,
        )
        async with _terminal_delivery_transaction(
            http_request=http_request,
            payload=payload,
            prepared=prepared,
            assistant_reply=response.content,
            session_id=sid,
            claimed_incognito=incog,
            cancel_event=cancel_event,
            allow_shutdown_degraded=True,
        ) as sanitized_citations:
            final_response = (
                response.model_copy(
                    update={
                        "attribution_mode": "context_provided",
                        "citations": sanitized_citations,
                    }
                )
                if sanitized_citations
                else response.model_copy(
                    update={
                        "attribution_mode": None,
                        "citations": [],
                    }
                )
            )
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.info(
                "Chat completion succeeded req=%s provider=%s model=%s duration_ms=%d",
                payload.request_id,
                final_response.provider,
                final_response.model,
                elapsed_ms,
            )
            return final_response
    except HTTPException:
        raise
    except AIProviderError as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.warning(
            "Chat completion failed req=%s provider=%s code=%s duration_ms=%d",
            payload.request_id,
            provider.provider_id,
            exc.code,
            elapsed_ms,
        )
        raise HTTPException(
            status_code=exc.http_status,
            detail={
                "code": exc.code,
                "message": exc.safe_message,
                "retryable": exc.retryable,
                "request_id": payload.request_id,
            },
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error during chat completion req=%s", payload.request_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "code": AIErrorCode.INTERNAL_ERROR,
                "message": "An unexpected internal error occurred.",
                "retryable": False,
                "request_id": payload.request_id,
            },
        ) from exc
    finally:
        if tracker is not None:
            tracker.finish(op)
        if active_requests.get(payload.request_id) is cancel_event:
            active_requests.pop(payload.request_id, None)
        if registry is not None:
            registry.release_active_request(payload.request_id, cancel_event=cancel_event)


@router.post("/chat/stream")
async def stream_chat_completion(
    payload: ChatGenerationRequest,
    http_request: Request,
    x_saarthi_session_id: str | None = Header(default=None),
    x_saarthi_incognito: str | None = Header(default=None),
) -> StreamingResponse:
    """Genuine Server-Sent Events (SSE) streaming chat endpoint."""
    _ensure_accepting_requests(http_request, payload.request_id)
    provider = _get_provider(http_request)
    active_requests = _get_active_requests(http_request)
    if payload.request_id in active_requests:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "DUPLICATE_REQUEST_ID",
                "message": "A request with this request_id is already active.",
            },
        )

    header_present, sid, incog = _parse_chat_session_headers(
        x_saarthi_session_id,
        x_saarthi_incognito,
    )
    cancel_event = asyncio.Event()
    active_requests[payload.request_id] = cancel_event
    started = time.perf_counter()
    registry = _get_incognito_registry(http_request)
    tracker = _get_operation_tracker(http_request)
    op_stream: TrackedOperation | None = (
        tracker.register(
            op_id=f"stream:{payload.request_id}",
            kind="stream",
            cancel_event=cancel_event,
        )
        if tracker is not None
        else None
    )

    try:
        prepared = await _prepare_chat_memory_context(
            payload,
            http_request,
            session_header_present=header_present,
            session_id=sid,
            claimed_incognito=incog,
            cancel_event=cancel_event,
        )
    except AIProviderError as exc:
        if tracker is not None:
            tracker.finish(op_stream)
        if active_requests.get(payload.request_id) is cancel_event:
            active_requests.pop(payload.request_id, None)
        if registry is not None:
            registry.release_active_request(payload.request_id, cancel_event=cancel_event)
        raise HTTPException(
            status_code=exc.http_status,
            detail={
                "code": exc.code,
                "message": exc.safe_message,
                "retryable": exc.retryable,
                "request_id": payload.request_id,
            },
        ) from exc
    except Exception:
        if tracker is not None:
            tracker.finish(op_stream)
        if active_requests.get(payload.request_id) is cancel_event:
            active_requests.pop(payload.request_id, None)
        if registry is not None:
            registry.release_active_request(payload.request_id, cancel_event=cancel_event)
        raise

    async def event_generator() -> AsyncIterator[str]:
        collected_chunks: list[str] = []
        if tracker is not None:
            tracker.bind_current_task(op_stream)
        try:
            effective_memory, dispatch_guard = _admit_chat_provider_dispatch(
                http_request,
                payload,
                prepared,
                cancel_event,
            )
            async for event in provider.stream(
                payload,
                cancel_event=cancel_event,
                memory_context=effective_memory,
                dispatch_guard=dispatch_guard,
            ):
                if await http_request.is_disconnected():
                    cancel_event.set()
                    logger.info("Client disconnected during SSE stream req=%s", payload.request_id)
                    break

                if isinstance(event, StreamDeltaEvent):
                    collected_chunks.append(event.delta)
                    yield _format_sse("delta", event)
                elif isinstance(event, StreamCompleteEvent):
                    if await http_request.is_disconnected():
                        cancel_event.set()
                        logger.info(
                            "Client disconnected before terminal SSE commit req=%s",
                            payload.request_id,
                        )
                        break
                    async with _terminal_delivery_transaction(
                        http_request=http_request,
                        payload=payload,
                        prepared=prepared,
                        assistant_reply="".join(collected_chunks),
                        session_id=sid,
                        claimed_incognito=incog,
                        cancel_event=cancel_event,
                    ) as sanitized_citations:
                        if sanitized_citations:
                            yield _format_sse(
                                "citations",
                                StreamCitationsEvent(
                                    request_id=payload.request_id,
                                    schema_version=1,
                                    attribution_mode="context_provided",
                                    citations=sanitized_citations,
                                ),
                            )
                        yield _format_sse("complete", event)
                        elapsed_ms = int((time.perf_counter() - started) * 1000)
                        logger.info(
                            "SSE stream completed req=%s provider=%s model=%s duration_ms=%d",
                            payload.request_id,
                            event.provider,
                            event.model,
                            elapsed_ms,
                        )
                    break
                else:
                    yield _format_sse("error", event)
                    break
        except AIProviderError as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.warning(
                "SSE stream error req=%s provider=%s code=%s duration_ms=%d",
                payload.request_id,
                provider.provider_id,
                exc.code,
                elapsed_ms,
            )
            err_evt = StreamErrorEvent(
                request_id=payload.request_id,
                code=exc.code,
                message=exc.safe_message,
                retryable=exc.retryable,
            )
            yield _format_sse("error", err_evt)
        except Exception:
            logger.exception("Unexpected error during SSE stream req=%s", payload.request_id)
            err_evt = StreamErrorEvent(
                request_id=payload.request_id,
                code=AIErrorCode.INTERNAL_ERROR,
                message="An unexpected internal error occurred.",
                retryable=False,
            )
            yield _format_sse("error", err_evt)
        finally:
            if tracker is not None:
                tracker.finish(op_stream)
            if active_requests.get(payload.request_id) is cancel_event:
                active_requests.pop(payload.request_id, None)
            if registry is not None:
                registry.release_active_request(payload.request_id, cancel_event=cancel_event)

    return _AutoClosingStreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/chat/{request_id}/cancel", response_model=CancelResponse)
async def cancel_chat_request(request_id: str, http_request: Request) -> CancelResponse:
    """Cancel an active chat generation or SSE stream by request_id."""
    active_requests = _get_active_requests(http_request)
    cancel_event = active_requests.get(request_id)
    if cancel_event is None:
        return CancelResponse(request_id=request_id, cancelled=False)
    registry = _get_incognito_registry(http_request)
    if registry is not None:
        if registry.try_cancel_request(request_id):
            logger.info("Cancellation requested req=%s", request_id)
            return CancelResponse(request_id=request_id, cancelled=True)
        if registry.is_request_committed_complete(request_id):
            return CancelResponse(request_id=request_id, cancelled=False)
    cancel_event.set()
    logger.info("Cancellation requested req=%s", request_id)
    return CancelResponse(request_id=request_id, cancelled=True)
