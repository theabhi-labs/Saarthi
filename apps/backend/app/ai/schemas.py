"""Standardized, provider-agnostic AI request, response, and stream schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

ChatRole = Literal["user", "assistant"]


class ConversationTurnMessage(BaseModel):
    """Single historical user or assistant turn supplied as conversation context."""

    model_config = ConfigDict(extra="forbid")

    role: ChatRole
    content: str = Field(min_length=1, max_length=16000)

    @field_validator("content")
    @classmethod
    def strip_and_reject_blank(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Conversation history message content cannot be blank.")
        return trimmed


class ChatGenerationRequest(BaseModel):
    """Validated chat generation request (system instructions are never client-supplied)."""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=4, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    message: str = Field(min_length=1, max_length=16000)
    history: list[ConversationTurnMessage] = Field(default_factory=list, max_length=40)
    model: str | None = Field(default=None, min_length=3, max_length=80)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    use_memory: StrictBool = True

    @field_validator("message")
    @classmethod
    def validate_non_blank_message(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Message cannot be empty or whitespace only.")
        return trimmed


class UsageMetadata(BaseModel):
    """Token accounting metadata reported by the provider when available."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class StreamCitationItem(BaseModel):
    """Sanitized opaque memory citation exposed to Renderer (never includes memory_id or text)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    citation_id: str = Field(min_length=4, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    order_index: int = Field(ge=0, le=4)
    category: str = Field(min_length=1, max_length=32)
    label: str = Field(min_length=1, max_length=32)
    updated_at: str = Field(min_length=1, max_length=64)
    pinned: bool


class ChatGenerationResponse(BaseModel):
    """Non-streaming AI response envelope."""

    request_id: str
    content: str
    provider: str
    model: str
    usage: UsageMetadata | None = None
    finish_reason: str = "stop"
    attribution_mode: Literal["context_provided"] | None = None
    citations: list[StreamCitationItem] = Field(default_factory=list, max_length=5)


class StreamDeltaEvent(BaseModel):
    """Incremental text token delta emitted during SSE streaming."""

    event_type: Literal["delta"] = "delta"
    request_id: str
    delta: str


class StreamCitationsEvent(BaseModel):
    """SSE event emitted once after delta streaming and immediately before complete."""

    event_type: Literal["citations"] = "citations"
    request_id: str
    schema_version: Literal[1] = 1
    attribution_mode: Literal["context_provided"] = "context_provided"
    citations: list[StreamCitationItem] = Field(min_length=1, max_length=5)


class StreamCompleteEvent(BaseModel):
    """Terminal completion event emitted after all chunks are flushed."""

    event_type: Literal["complete"] = "complete"
    request_id: str
    provider: str
    model: str
    usage: UsageMetadata | None = None
    finish_reason: str = "stop"


class StreamErrorEvent(BaseModel):
    """Safe standardized error event emitted over SSE."""

    event_type: Literal["error"] = "error"
    request_id: str
    code: str
    message: str
    retryable: bool


StreamEvent = StreamDeltaEvent | StreamCitationsEvent | StreamCompleteEvent | StreamErrorEvent


class AIProviderStatus(BaseModel):
    """Safe runtime readiness report for the configured AI provider (never exposes keys)."""

    provider: str
    configured: bool
    ready: bool
    default_model: str
    status: Literal["ready", "missing_credentials", "misconfigured", "mock_mode"]
    message: str


class MemoryExtractionPromptInput(BaseModel):
    """Bounded turn payload passed to AIProvider for structured memory extraction."""

    model_config = ConfigDict(extra="forbid")

    turn_id: str = Field(min_length=4, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    user_message: str = Field(min_length=1, max_length=4000)
    assistant_reply: str = Field(default="", max_length=2000)
    language_mode: Literal["auto", "en", "hi", "hinglish"] = "auto"

    @field_validator("user_message")
    @classmethod
    def _clean_user_message(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("user_message cannot be blank.")
        return trimmed[:4000]

    @field_validator("assistant_reply")
    @classmethod
    def _clean_assistant_reply(cls, value: str) -> str:
        return value.strip()[:2000]
