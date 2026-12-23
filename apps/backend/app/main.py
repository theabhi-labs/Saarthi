"""FastAPI application factory for Saarthi local AI sidecar (Phase 4)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from pydantic import BaseModel

from app.ai.base import AIProvider
from app.ai.provider_factory import create_ai_provider
from app.api.chat import router as chat_router
from app.api.incognito import router as incognito_router
from app.api.memories import router as memories_router
from app.api.voice import router as voice_router
from app.core.config import AppSettings, get_settings
from app.core.lifecycle import ActiveOperationTracker
from app.core.logging import configure_logging
from app.core.security import verify_bearer_auth, verify_loopback_host
from app.memory.extractor import MemoryExtractionOrchestrator
from app.memory.reindex import MemoryReindexCoordinator
from app.memory.retriever import MemoryRetriever
from app.memory.service import MemoryService
from app.storage.db_worker import DbWorker
from app.storage.incognito import IncognitoSessionRegistry
from app.storage.repository import StorageRepository
from app.voice.provider_factory import create_stt_provider, create_tts_provider
from app.voice.stt.base import STTProvider
from app.voice.tts.base import TTSProvider

logger = logging.getLogger("saarthi.backend")


class HealthResponse(BaseModel):
    """Minimal unauthenticated liveness check payload (DOC-07)."""

    status: str
    version: str


class ShutdownResponse(BaseModel):
    """Authenticated controlled shutdown acknowledgment payload."""

    status: str


async def _perform_shutdown(app: FastAPI, *, invoke_handler: bool) -> None:
    """
    Idempotent, race-safe shutdown coordinator:
    1. Fence new HTTP/AI/memory work and persistence immediately.
    2. Signal cancellation to active chat, stream, voice, and recall tasks.
    3. Await active operation drain and extraction shutdown within bounded timeout.
    4. Clean registries and close DbWorker only after tasks are drained or safely fenced.
    """
    shutdown_lock: asyncio.Lock = app.state.shutdown_lock
    async with shutdown_lock:
        if getattr(app.state, "shutdown_completed", False):
            return

        app.state.accepting_requests = False
        incog_reg: IncognitoSessionRegistry = app.state.incognito_registry
        incog_reg.begin_shutdown()

        extractor: MemoryExtractionOrchestrator | None = getattr(
            app.state, "memory_extractor", None
        )
        if extractor is not None:
            extractor.stop_accepting()

        reindexer: MemoryReindexCoordinator | None = getattr(app.state, "memory_reindexer", None)
        if reindexer is not None:
            reindexer.stop_accepting()

        active_reqs: dict[str, asyncio.Event] = app.state.active_requests
        for cancel_event in list(active_reqs.values()):
            cancel_event.set()
        active_voice: dict[str, asyncio.Event] = app.state.active_voice_sessions
        for cancel_event in list(active_voice.values()):
            cancel_event.set()

        tracker: ActiveOperationTracker | None = getattr(app.state, "active_operations", None)
        if tracker is not None:
            tracker.cancel_all()

        recall_tasks: set[asyncio.Task[int]] = getattr(app.state, "recall_tasks", set())
        pending_recall = [t for t in list(recall_tasks) if not t.done()]
        for rtask in pending_recall:
            rtask.cancel()

        drain_timeout = float(getattr(app.state, "shutdown_drain_timeout_seconds", 2.0))
        if tracker is not None:
            await tracker.drain(timeout_seconds=drain_timeout)

        if pending_recall:
            with contextlib.suppress(TimeoutError, Exception):
                await asyncio.wait_for(
                    asyncio.gather(*pending_recall, return_exceptions=True),
                    timeout=max(0.01, drain_timeout),
                )
        recall_tasks.clear()

        if extractor is not None:
            await extractor.shutdown(timeout_seconds=drain_timeout)

        if reindexer is not None:
            await reindexer.shutdown(timeout_seconds=drain_timeout)

        incog_reg.clear_all()
        active_reqs.clear()
        active_voice.clear()

        worker: DbWorker = app.state.db_worker
        await worker.close()

        app.state.shutdown_completed = True
        if invoke_handler:
            handler: Callable[[], None] | None = getattr(app.state, "shutdown_handler", None)
            if callable(handler):
                handler()


def create_app(
    *,
    settings: AppSettings | None = None,
    provider_override: AIProvider | None = None,
    stt_override: STTProvider | None = None,
    tts_override: TTSProvider | None = None,
    db_worker_override: DbWorker | None = None,
    auth_token_override: str | None = None,
    approval_secret_override: str | None = None,
    allow_testserver_host: bool = False,
) -> FastAPI:
    """Create the configured FastAPI sidecar application."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    # Initialize SQLite DbWorker and run forward-only migrations (fail closed on error)
    db_worker = db_worker_override or DbWorker(
        data_dir=resolved_settings.data_dir,
        db_path_override=resolved_settings.db_path_override,
        allow_db_path_override=resolved_settings.allow_db_path_override,
        max_queue_size=resolved_settings.db_queue_maxsize,
    )
    resolved_auth_token = (
        auth_token_override
        if auth_token_override is not None
        else resolved_settings.resolved_auth_token()
    )
    resolved_approval_secret = (
        approval_secret_override
        if approval_secret_override is not None
        else resolved_settings.resolved_approval_secret() or secrets.token_hex(32)
    )
    db_status = db_worker.start()
    incognito_registry = IncognitoSessionRegistry(expected_auth_token=resolved_auth_token)
    storage_repo = StorageRepository(db_worker, incognito_registry=incognito_registry)
    memory_service = MemoryService(
        storage_repo,
        approval_secret=resolved_approval_secret,
        max_approval_ttl_seconds=resolved_settings.memory_approval_ttl_seconds,
    )
    resolved_ai_provider = (
        provider_override
        if provider_override is not None
        else create_ai_provider(resolved_settings)
    )
    memory_extractor = MemoryExtractionOrchestrator(
        provider=resolved_ai_provider,
        memory_service=memory_service,
    )
    memory_retriever = MemoryRetriever(
        storage_repo,
        incognito_registry=incognito_registry,
        memory_service=memory_service,
    )
    active_operations = ActiveOperationTracker()
    memory_reindexer = MemoryReindexCoordinator(
        storage_repo,
        incognito_registry=incognito_registry,
        db_worker=db_worker,
        operation_tracker=active_operations,
    )
    recall_tasks: set[asyncio.Task[int]] = set()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            with contextlib.suppress(Exception):
                await memory_reindexer.schedule_if_needed()
            yield
        finally:
            await _perform_shutdown(app, invoke_handler=False)

    application = FastAPI(
        title="Saarthi Core Sidecar",
        version=resolved_settings.app_version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    application.state.settings = resolved_settings
    application.state.db_worker = db_worker
    application.state.storage_repo = storage_repo
    application.state.memory_service = memory_service
    application.state.memory_extractor = memory_extractor
    application.state.memory_retriever = memory_retriever
    application.state.memory_reindexer = memory_reindexer
    application.state.recall_tasks = recall_tasks
    application.state.approval_secret = resolved_approval_secret
    application.state.incognito_registry = incognito_registry
    application.state.auth_token = (
        auth_token_override
        if auth_token_override is not None
        else resolved_settings.resolved_auth_token()
    )
    application.state.allow_testserver_host = allow_testserver_host
    application.state.ai_provider = resolved_ai_provider
    application.state.stt_provider = (
        stt_override if stt_override is not None else create_stt_provider(resolved_settings)
    )
    application.state.tts_provider = (
        tts_override if tts_override is not None else create_tts_provider(resolved_settings)
    )
    application.state.active_requests = {}
    application.state.active_voice_sessions = {}
    application.state.active_operations = active_operations
    application.state.shutdown_lock = asyncio.Lock()
    application.state.shutdown_completed = False
    application.state.shutdown_drain_timeout_seconds = 2.0
    assert isinstance(application.state.active_requests, dict)
    _active_ref: dict[str, asyncio.Event] = application.state.active_requests
    _ = _active_ref
    application.state.accepting_requests = True
    application.state.shutdown_handler = None
    _shutdown_ref: Callable[[], None] | None = application.state.shutdown_handler
    _ = _shutdown_ref

    @application.get(
        "/api/v1/health",
        response_model=HealthResponse,
        tags=["system"],
        dependencies=[Depends(verify_loopback_host)],
    )
    async def health_check() -> HealthResponse:
        """Minimal liveness check confirming the FastAPI runtime starts cleanly."""
        return HealthResponse(status="ok", version=resolved_settings.app_version)

    @application.post(
        "/api/v1/system/shutdown",
        response_model=ShutdownResponse,
        tags=["system"],
        dependencies=[Depends(verify_loopback_host), Depends(verify_bearer_auth)],
    )
    async def initiate_shutdown(http_request: Request) -> ShutdownResponse:
        """Stop new AI requests, cancel & drain active work, close DB, and exit."""
        await _perform_shutdown(http_request.app, invoke_handler=True)
        logger.info("Authenticated sidecar shutdown initiated.")
        return ShutdownResponse(status="shutting_down")

    application.include_router(chat_router)
    application.include_router(incognito_router)
    application.include_router(memories_router)
    application.include_router(voice_router)

    logger.info(
        "Initialized FastAPI sidecar (%s v%s, provider=%s, db_schema=v%d, db_wal=%s)",
        resolved_settings.app_name,
        resolved_settings.app_version,
        application.state.ai_provider.provider_id,
        db_status.schema_version,
        db_status.journal_mode,
    )
    return application


app = create_app()
