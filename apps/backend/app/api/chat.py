"""Authenticated Chat, SSE Streaming, Cancellation, and AI Status endpoints."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.ai.base import AIProvider
from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.schemas import (
    AIProviderStatus,
    ChatGenerationRequest,
    ChatGenerationResponse,
    StreamCompleteEvent,
    StreamDeltaEvent,
    StreamErrorEvent,
)
from app.core.security import verify_bearer_auth

logger = logging.getLogger("saarthi.api.chat")

router = APIRouter(prefix="/api/v1", tags=["ai"], dependencies=[Depends(verify_bearer_auth)])


class CancelResponse(BaseModel):
    """Cancellation acknowledgment payload."""

    request_id: str
    cancelled: bool


def _get_provider(request: Request) -> AIProvider:
    return request.app.state.ai_provider  # type: ignore[no-any-return]


def _get_active_requests(request: Request) -> dict[str, asyncio.Event]:
    return request.app.state.active_requests  # type: ignore[no-any-return]


def _format_sse(event_name: str, payload: BaseModel) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload.model_dump())}\n\n"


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

    cancel_event = asyncio.Event()
    active_requests[payload.request_id] = cancel_event
    started = time.perf_counter()

    try:
        response = await provider.generate(payload, cancel_event=cancel_event)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "Chat completion succeeded req=%s provider=%s model=%s duration_ms=%d",
            payload.request_id,
            response.provider,
            response.model,
            elapsed_ms,
        )
        return response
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
        active_requests.pop(payload.request_id, None)


@router.post("/chat/stream")
async def stream_chat_completion(
    payload: ChatGenerationRequest,
    http_request: Request,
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

    cancel_event = asyncio.Event()
    active_requests[payload.request_id] = cancel_event
    started = time.perf_counter()

    async def event_generator() -> AsyncIterator[str]:
        try:
            async for event in provider.stream(payload, cancel_event=cancel_event):
                if await http_request.is_disconnected():
                    cancel_event.set()
                    logger.info("Client disconnected during SSE stream req=%s", payload.request_id)
                    break

                if isinstance(event, StreamDeltaEvent):
                    yield _format_sse("delta", event)
                elif isinstance(event, StreamCompleteEvent):
                    elapsed_ms = int((time.perf_counter() - started) * 1000)
                    logger.info(
                        "SSE stream completed req=%s provider=%s model=%s duration_ms=%d",
                        payload.request_id,
                        event.provider,
                        event.model,
                        elapsed_ms,
                    )
                    yield _format_sse("complete", event)
                else:
                    yield _format_sse("error", event)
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
            active_requests.pop(payload.request_id, None)

    return StreamingResponse(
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
    cancel_event.set()
    logger.info("Cancellation requested req=%s", request_id)
    return CancelResponse(request_id=request_id, cancelled=True)
