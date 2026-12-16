"""Abstract Speech-to-Text (STT) provider protocol."""

from __future__ import annotations

import asyncio
from typing import Protocol

from app.voice.schemas import VoiceLanguage, VoiceTranscribeResponse


class STTProvider(Protocol):
    """Provider-agnostic interface for speech recognition adapters."""

    @property
    def provider_id(self) -> str: ...

    async def transcribe(
        self,
        wav_bytes: bytes,
        *,
        session_id: str,
        duration_ms: int,
        language: VoiceLanguage = "auto",
        cancel_event: asyncio.Event | None = None,
    ) -> VoiceTranscribeResponse: ...
