"""Abstract AI provider interface decoupling routes and UI from concrete SDKs (ADR-003)."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable

from app.ai.schemas import (
    AIProviderStatus,
    ChatGenerationRequest,
    ChatGenerationResponse,
    MemoryExtractionPromptInput,
    StreamEvent,
)


class AIProvider(ABC):
    """Contract that all LLM provider adapters (Gemini, Mock, future OpenAI/etc.) implement."""

    @property
    @abstractmethod
    def provider_id(self) -> str:
        """Canonical provider identifier (e.g., 'gemini', 'mock')."""

    @abstractmethod
    def get_status(self) -> AIProviderStatus:
        """Return safe configuration/readiness status without leaking secrets."""

    @abstractmethod
    async def generate(
        self,
        request: ChatGenerationRequest,
        cancel_event: asyncio.Event | None = None,
        *,
        memory_context: str | None = None,
        dispatch_guard: Callable[[], bool] | None = None,
    ) -> ChatGenerationResponse:
        """Generate a complete text response."""

    @abstractmethod
    def stream(
        self,
        request: ChatGenerationRequest,
        cancel_event: asyncio.Event | None = None,
        *,
        memory_context: str | None = None,
        dispatch_guard: Callable[[], bool] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Yield incremental text deltas followed by a complete or error event."""

    @abstractmethod
    async def extract_memories(
        self,
        request: MemoryExtractionPromptInput,
        cancel_event: asyncio.Event | None = None,
    ) -> str:
        """
        Analyze a completed conversation turn as untrusted data and return a raw JSON
        string matching the backend's structured memory-candidate schema.
        """
