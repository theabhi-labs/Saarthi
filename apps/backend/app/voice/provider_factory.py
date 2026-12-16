"""Voice STT and TTS provider factories."""

from __future__ import annotations

from app.core.config import AppSettings
from app.voice.stt.base import STTProvider
from app.voice.stt.gemini_stt import GeminiSTTProvider
from app.voice.stt.mock_stt import MockSTTProvider
from app.voice.tts.base import TTSProvider
from app.voice.tts.mock_tts import MockTTSProvider
from app.voice.tts.windows_oncore import WindowsOneCoreTTSProvider


def create_stt_provider(settings: AppSettings) -> STTProvider:
    """Create configured STT provider (follows ai_provider if voice override is unset)."""
    selected = settings.voice_stt_provider or (
        "mock" if settings.ai_provider == "mock" else "gemini"
    )
    if selected == "mock":
        return MockSTTProvider()
    return GeminiSTTProvider(settings=settings)


def create_tts_provider(settings: AppSettings) -> TTSProvider:
    """Create configured TTS provider (follows ai_provider if voice override is unset)."""
    selected = settings.voice_tts_provider or (
        "mock" if settings.ai_provider == "mock" else "windows"
    )
    if selected == "mock":
        return MockTTSProvider()
    return WindowsOneCoreTTSProvider()
