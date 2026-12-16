"""Deterministic Mock TTS provider producing valid silent 16kHz RIFF/WAVE audio."""

from __future__ import annotations

import asyncio
import base64
import struct

from app.ai.exceptions import AIErrorCode, AIProviderError
from app.voice.schemas import (
    VoiceCatalogResponse,
    VoiceOption,
    VoiceSynthesizeRequest,
    VoiceSynthesizeResponse,
)


def build_silent_wav_bytes(*, duration_ms: int = 200, sample_rate: int = 16000) -> bytes:
    """Build a valid canonical 16-bit mono PCM RIFF/WAVE silent buffer for tests."""
    num_samples = max(1, int((sample_rate * duration_ms) / 1000))
    data_size = num_samples * 2
    riff_size = 36 + data_size
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        riff_size,
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM
        1,  # mono
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + (b"\x00" * data_size)


_MOCK_VOICES: list[VoiceOption] = [
    VoiceOption(
        id="mock-en-in-heera",
        name="Mock Indian English (Test)",
        language="en-IN",
        gender="female",
        is_default=True,
    ),
    VoiceOption(
        id="mock-hi-in-kalpana",
        name="Mock Hindi (Test)",
        language="hi-IN",
        gender="female",
        is_default=False,
    ),
]


class MockTTSProvider:
    """Offline mock TTS provider for unit and controlled E2E integration tests."""

    def __init__(self, *, delay_seconds: float = 0.01, simulate_no_hindi: bool = False) -> None:
        self._delay_seconds = delay_seconds
        self._simulate_no_hindi = simulate_no_hindi

    @property
    def provider_id(self) -> str:
        return "mock-tts"

    def list_voices(self) -> VoiceCatalogResponse:
        voices = (
            [v for v in _MOCK_VOICES if not v.language.startswith("hi")]
            if self._simulate_no_hindi
            else list(_MOCK_VOICES)
        )
        hindi_ok = any(v.language.lower().startswith("hi") for v in voices)
        notice = (
            None
            if hindi_ok
            else "No Hindi (hi-IN) voice active in test simulation; using en-IN fallback."
        )
        return VoiceCatalogResponse(
            provider=self.provider_id,
            voices=voices,
            hindi_available=hindi_ok,
            fallback_notice=notice,
        )

    async def synthesize(
        self,
        request: VoiceSynthesizeRequest,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> VoiceSynthesizeResponse:
        if cancel_event is not None and cancel_event.is_set():
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message="Speech synthesis cancelled.",
                http_status=499,
                retryable=False,
            )

        await asyncio.sleep(self._delay_seconds)

        if cancel_event is not None and cancel_event.is_set():
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message="Speech synthesis cancelled.",
                http_status=499,
                retryable=False,
            )

        catalog = self.list_voices()
        chosen = catalog.voices[0]
        fallback_used = False
        fallback_reason: str | None = None

        if request.voice_id:
            match = next((v for v in catalog.voices if v.id == request.voice_id), None)
            if match is not None:
                chosen = match
            else:
                fallback_used = True
                fallback_reason = (
                    f"Requested voice '{request.voice_id}' unavailable; using {chosen.name}."
                )
        elif request.language_hint == "hi":
            hi_match = next(
                (v for v in catalog.voices if v.language.lower().startswith("hi")),
                None,
            )
            if hi_match is not None:
                chosen = hi_match
            else:
                fallback_used = True
                fallback_reason = "No Hindi (hi-IN) voice installed; using en-IN fallback voice."

        wav_b64 = base64.b64encode(build_silent_wav_bytes()).decode("ascii")
        return VoiceSynthesizeResponse(
            session_id=request.session_id,
            audio_base64=wav_b64,
            mime_type="audio/wav",
            voice_id=chosen.id,
            voice_name=chosen.name,
            voice_language=chosen.language,
            provider=self.provider_id,
            fallback_used=fallback_used,
            fallback_reason=fallback_reason,
        )
