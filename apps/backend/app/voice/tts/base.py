"""Abstract Text-to-Speech (TTS) provider protocol."""

from __future__ import annotations

import asyncio
from typing import Protocol

from app.voice.schemas import (
    VoiceCatalogResponse,
    VoiceSynthesizeRequest,
    VoiceSynthesizeResponse,
)


class TTSProvider(Protocol):
    """Provider-agnostic interface for speech synthesis adapters."""

    @property
    def provider_id(self) -> str: ...

    def list_voices(self) -> VoiceCatalogResponse: ...

    async def synthesize(
        self,
        request: VoiceSynthesizeRequest,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> VoiceSynthesizeResponse: ...
