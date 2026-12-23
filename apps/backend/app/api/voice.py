"""Authenticated Voice STT, TTS, Voice Catalog, and Cooperative Cancellation endpoints."""

from __future__ import annotations

import asyncio
import logging
import time

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.ai.exceptions import AIErrorCode, AIProviderError
from app.core.lifecycle import ActiveOperationTracker, TrackedOperation
from app.core.security import verify_bearer_auth, verify_loopback_host
from app.voice.audio_validation import VoiceAudioValidationError, decode_and_validate_wav
from app.voice.sanitizer import sanitize_for_speech
from app.voice.schemas import (
    VoiceCancelResponse,
    VoiceCatalogResponse,
    VoiceSynthesizeRequest,
    VoiceSynthesizeResponse,
    VoiceTranscribeRequest,
    VoiceTranscribeResponse,
)
from app.voice.stt.base import STTProvider
from app.voice.tts.base import TTSProvider

logger = logging.getLogger("saarthi.api.voice")

router = APIRouter(
    prefix="/api/v1/voice",
    tags=["voice"],
    dependencies=[Depends(verify_loopback_host), Depends(verify_bearer_auth)],
)


def _get_stt_provider(request: Request) -> STTProvider:
    return request.app.state.stt_provider  # type: ignore[no-any-return]


def _get_tts_provider(request: Request) -> TTSProvider:
    return request.app.state.tts_provider  # type: ignore[no-any-return]


def _get_active_voice_sessions(request: Request) -> dict[str, asyncio.Event]:
    return request.app.state.active_voice_sessions  # type: ignore[no-any-return]


def _get_operation_tracker(request: Request) -> ActiveOperationTracker | None:
    return getattr(request.app.state, "active_operations", None)


def _ensure_accepting_voice(request: Request, session_id: str) -> None:
    if not getattr(request.app.state, "accepting_requests", True):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": AIErrorCode.PROVIDER_UNAVAILABLE,
                "message": "Local AI sidecar is shutting down.",
                "retryable": True,
                "session_id": session_id,
            },
        )


@router.get("/voices", response_model=VoiceCatalogResponse)
async def get_available_voices(request: Request) -> VoiceCatalogResponse:
    """Return honest list of installed OS or mock TTS voices."""
    provider = _get_tts_provider(request)
    return provider.list_voices()


@router.post("/transcribe", response_model=VoiceTranscribeResponse)
async def transcribe_voice_clip(
    payload: VoiceTranscribeRequest,
    http_request: Request,
) -> VoiceTranscribeResponse:
    """Validate bounded 16 kHz WAV payload and transcribe via STTProvider."""
    _ensure_accepting_voice(http_request, payload.session_id)
    active_sessions = _get_active_voice_sessions(http_request)
    if payload.session_id in active_sessions:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "DUPLICATE_VOICE_SESSION",
                "message": "A voice request with this session_id is already active.",
            },
        )

    try:
        validated = decode_and_validate_wav(
            audio_base64=payload.audio_base64,
            claimed_duration_ms=payload.duration_ms,
        )
    except VoiceAudioValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": exc.code,
                "message": exc.message,
                "session_id": payload.session_id,
            },
        ) from exc

    stt = _get_stt_provider(http_request)
    cancel_event = asyncio.Event()
    active_sessions[payload.session_id] = cancel_event
    tracker = _get_operation_tracker(http_request)
    op: TrackedOperation | None = (
        tracker.register(
            op_id=f"voice_stt:{payload.session_id}",
            kind="voice_stt",
            cancel_event=cancel_event,
        )
        if tracker is not None
        else None
    )
    started = time.perf_counter()

    try:
        result = await stt.transcribe(
            validated.wav_bytes,
            session_id=payload.session_id,
            duration_ms=validated.computed_duration_ms,
            language=payload.language,
            cancel_event=cancel_event,
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "Voice transcription completed session=%s provider=%s duration_ms=%d elapsed_ms=%d",
            payload.session_id,
            result.provider,
            validated.computed_duration_ms,
            elapsed_ms,
        )
        return result
    except AIProviderError as exc:
        logger.warning(
            "Voice transcription failed session=%s provider=%s code=%s",
            payload.session_id,
            stt.provider_id,
            exc.code,
        )
        raise HTTPException(
            status_code=exc.http_status,
            detail={
                "code": exc.code,
                "message": exc.safe_message,
                "retryable": exc.retryable,
                "session_id": payload.session_id,
            },
        ) from exc
    finally:
        if tracker is not None:
            tracker.finish(op)
        if active_sessions.get(payload.session_id) is cancel_event:
            active_sessions.pop(payload.session_id, None)


@router.post("/synthesize", response_model=VoiceSynthesizeResponse)
async def synthesize_voice_chunk(
    payload: VoiceSynthesizeRequest,
    http_request: Request,
) -> VoiceSynthesizeResponse:
    """Sanitize bounded text chunk and synthesize spoken WAV audio via TTSProvider."""
    _ensure_accepting_voice(http_request, payload.session_id)
    cleaned_text = sanitize_for_speech(payload.text)
    if not cleaned_text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "EMPTY_SPEAKABLE_TEXT",
                "message": "Text contains no speakable content after sanitization.",
                "session_id": payload.session_id,
            },
        )

    active_sessions = _get_active_voice_sessions(http_request)
    cancel_key = f"{payload.session_id}:tts"
    if cancel_key in active_sessions:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "OVERLAPPING_TTS_REQUEST",
                "message": "A TTS synthesis request is already active for this session.",
            },
        )

    tts = _get_tts_provider(http_request)
    cancel_event = asyncio.Event()
    active_sessions[cancel_key] = cancel_event
    tracker = _get_operation_tracker(http_request)
    op: TrackedOperation | None = (
        tracker.register(
            op_id=f"voice_tts:{cancel_key}",
            kind="voice_tts",
            cancel_event=cancel_event,
        )
        if tracker is not None
        else None
    )
    sanitized_request = VoiceSynthesizeRequest(
        session_id=payload.session_id,
        text=cleaned_text[:300],
        voice_id=payload.voice_id,
        language_hint=payload.language_hint,
        speed=payload.speed,
    )

    try:
        return await tts.synthesize(sanitized_request, cancel_event=cancel_event)
    except AIProviderError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail={
                "code": exc.code,
                "message": exc.safe_message,
                "retryable": exc.retryable,
                "session_id": payload.session_id,
            },
        ) from exc
    finally:
        if tracker is not None:
            tracker.finish(op)
        if active_sessions.get(cancel_key) is cancel_event:
            active_sessions.pop(cancel_key, None)


@router.post("/{session_id}/cancel", response_model=VoiceCancelResponse)
async def cancel_voice_session(session_id: str, http_request: Request) -> VoiceCancelResponse:
    """Cooperatively cancel any active STT or TTS work for the given session_id."""
    active_sessions = _get_active_voice_sessions(http_request)
    cancelled = False
    for key in (session_id, f"{session_id}:tts"):
        ev = active_sessions.get(key)
        if ev is not None:
            ev.set()
            cancelled = True
    return VoiceCancelResponse(session_id=session_id, cancelled=cancelled)
