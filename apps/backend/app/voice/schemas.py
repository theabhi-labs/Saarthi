"""Strict Pydantic contracts for Phase 5 Voice API endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

VoiceLanguage = Literal["auto", "hi", "en"]
SESSION_ID_REGEX = r"^[a-zA-Z0-9_-]{4,64}$"


class VoiceTranscribeRequest(BaseModel):
    """Validated STT transcription payload bounded strictly to 45s / 2 MB 16 kHz mono WAV."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(pattern=SESSION_ID_REGEX)
    audio_base64: str = Field(min_length=60, max_length=2_850_000)
    mime_type: Literal["audio/wav"] = "audio/wav"
    duration_ms: int = Field(ge=100, le=45_000)
    language: VoiceLanguage = "auto"


class VoiceTranscribeResponse(BaseModel):
    """Structured speech-to-text response returned for user review before chat submission."""

    session_id: str
    transcript: str
    language_detected: str
    provider: str
    model: str
    duration_ms: int


class VoiceOption(BaseModel):
    """Describes an available installed speech synthesis voice."""

    id: str
    name: str
    language: str
    gender: str
    is_default: bool = False


class VoiceCatalogResponse(BaseModel):
    """Honest catalog of available OS/provider voices and Hindi pack status."""

    provider: str
    voices: list[VoiceOption]
    hindi_available: bool
    fallback_notice: str | None = None


class VoiceSynthesizeRequest(BaseModel):
    """Validated bounded sentence synthesis request."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(pattern=SESSION_ID_REGEX)
    text: str = Field(min_length=1, max_length=300)
    voice_id: str | None = Field(default=None, max_length=256)
    language_hint: VoiceLanguage = "auto"
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


class VoiceSynthesizeResponse(BaseModel):
    """In-memory synthesized WAV buffer returned for Web Audio playback."""

    session_id: str
    audio_base64: str
    mime_type: Literal["audio/wav"] = "audio/wav"
    voice_id: str
    voice_name: str
    voice_language: str
    provider: str
    fallback_used: bool = False
    fallback_reason: str | None = None


class VoiceCancelResponse(BaseModel):
    """Acknowledgment of cooperative voice cancellation."""

    session_id: str
    cancelled: bool
