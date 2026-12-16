"""FastAPI application factory for Saarthi local AI sidecar (Phase 4)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from fastapi import Depends, FastAPI, Request
from pydantic import BaseModel

from app.ai.base import AIProvider
from app.ai.provider_factory import create_ai_provider
from app.api.chat import router as chat_router
from app.api.voice import router as voice_router
from app.core.config import AppSettings, get_settings
from app.core.logging import configure_logging
from app.core.security import verify_bearer_auth, verify_loopback_host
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
    auth_token_override: str | None = None,
    allow_testserver_host: bool = False,
) -> FastAPI:
    """Create the configured FastAPI sidecar application."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    application = FastAPI(
        title="Saarthi Core Sidecar",
        version=resolved_settings.app_version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    application.state.settings = resolved_settings
    application.state.auth_token = (
        auth_token_override
        if auth_token_override is not None
        else resolved_settings.resolved_auth_token()
    )
    application.state.allow_testserver_host = allow_testserver_host
    application.state.ai_provider = (
        provider_override
        if provider_override is not None
        else create_ai_provider(resolved_settings)
    )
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
        """Stop new AI requests, cancel active streams, and trigger clean exit."""
        http_request.app.state.accepting_requests = False
        active_reqs: dict[str, asyncio.Event] = http_request.app.state.active_requests
        for cancel_event in active_reqs.values():
            cancel_event.set()
        active_voice: dict[str, asyncio.Event] = http_request.app.state.active_voice_sessions
        for cancel_event in active_voice.values():
            cancel_event.set()
        handler: Callable[[], None] | None = getattr(
            http_request.app.state, "shutdown_handler", None
        )
        if callable(handler):
            handler()
        logger.info("Authenticated sidecar shutdown initiated.")
        return ShutdownResponse(status="shutting_down")

    application.include_router(chat_router)
    application.include_router(voice_router)

    logger.info(
        "Initialized Phase 4 FastAPI sidecar (%s v%s, provider=%s)",
        resolved_settings.app_name,
        resolved_settings.app_version,
        application.state.ai_provider.provider_id,
    )
    return application


app = create_app()
