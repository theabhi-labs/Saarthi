"""Deterministic Mock STT provider for CI and offline automated integration tests."""

from __future__ import annotations

import asyncio

from app.ai.exceptions import AIErrorCode, AIProviderError
from app.voice.schemas import VoiceLanguage, VoiceTranscribeResponse


class MockSTTProvider:
    """Offline Speech-to-Text provider returning deterministic Hindi/English transcripts."""

    def __init__(self, delay_seconds: float = 0.01) -> None:
        self._delay_seconds = delay_seconds

    @property
    def provider_id(self) -> str:
        return "mock-stt"

    async def transcribe(
        self,
        wav_bytes: bytes,
        *,
        session_id: str,
        duration_ms: int,
        language: VoiceLanguage = "auto",
        cancel_event: asyncio.Event | None = None,
    ) -> VoiceTranscribeResponse:
        if cancel_event is not None and cancel_event.is_set():
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message="Voice transcription cancelled.",
                http_status=499,
                retryable=False,
            )

        await asyncio.sleep(self._delay_seconds)

        if cancel_event is not None and cancel_event.is_set():
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message="Voice transcription cancelled.",
                http_status=499,
                retryable=False,
            )

        _ = len(wav_bytes)
        transcript = (
            "Namaste Saarthi, aaj ka status batao."
            if language in ("hi", "auto")
            else "Hello Saarthi, check today's workspace status."
        )
        return VoiceTranscribeResponse(
            session_id=session_id,
            transcript=transcript,
            language_detected=language,
            provider=self.provider_id,
            model="mock-stt-v1",
            duration_ms=duration_ms,
        )
