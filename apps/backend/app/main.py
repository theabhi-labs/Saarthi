"""FastAPI application factory for Saarthi local AI sidecar (Phase 4)."""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from pydantic import BaseModel

from app.ai.base import AIProvider
from app.ai.provider_factory import create_ai_provider
from app.api.chat import router as chat_router
from app.api.memories import router as memories_router
from app.api.voice import router as voice_router
from app.core.config import AppSettings, get_settings
from app.core.logging import configure_logging
from app.core.security import verify_bearer_auth, verify_loopback_host
from app.memory.extractor import MemoryExtractionOrchestrator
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

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await memory_extractor.shutdown()
            await db_worker.close()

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
        """Stop new AI requests, cancel active streams, checkpoint/close DB, and exit."""
        http_request.app.state.accepting_requests = False
        active_reqs: dict[str, asyncio.Event] = http_request.app.state.active_requests
        for cancel_event in active_reqs.values():
            cancel_event.set()
        active_voice: dict[str, asyncio.Event] = http_request.app.state.active_voice_sessions
        for cancel_event in active_voice.values():
            cancel_event.set()
        incog_reg: IncognitoSessionRegistry = http_request.app.state.incognito_registry
        incog_reg.clear_all()
        extractor: MemoryExtractionOrchestrator | None = getattr(
            http_request.app.state, "memory_extractor", None
        )
        if extractor is not None:
            await extractor.shutdown()
        worker: DbWorker = http_request.app.state.db_worker
        await worker.close()
        handler: Callable[[], None] | None = getattr(
            http_request.app.state, "shutdown_handler", None
        )
        if callable(handler):
            handler()
        logger.info("Authenticated sidecar shutdown initiated.")
        return ShutdownResponse(status="shutting_down")

    application.include_router(chat_router)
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
