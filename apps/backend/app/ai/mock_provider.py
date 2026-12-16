"""Deterministic mock AI provider for CI, offline tests, and controlled E2E validation."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from app.ai.base import AIProvider
from app.ai.context_policy import build_bounded_context
from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.schemas import (
    AIProviderStatus,
    ChatGenerationRequest,
    ChatGenerationResponse,
    StreamCompleteEvent,
    StreamDeltaEvent,
    StreamEvent,
    UsageMetadata,
)


class MockAIProvider(AIProvider):
    """Deterministic provider supporting streaming chunks, cancellation, and error simulation."""

    def __init__(
        self,
        *,
        default_model: str = "mock-saarthi-v1",
        chunk_delay_seconds: float = 0.01,
        max_history_turns: int = 20,
        max_context_chars: int = 48000,
        max_message_chars: int = 16000,
    ) -> None:
        self._default_model = default_model
        self._chunk_delay = chunk_delay_seconds
        self._max_history_turns = max_history_turns
        self._max_context_chars = max_context_chars
        self._max_message_chars = max_message_chars

    @property
    def provider_id(self) -> str:
        return "mock"

    def get_status(self) -> AIProviderStatus:
        return AIProviderStatus(
            provider=self.provider_id,
            configured=True,
            ready=True,
            default_model=self._default_model,
            status="mock_mode",
            message="Mock AI provider is active (offline/test mode; no Gemini calls).",
        )

    async def generate(
        self,
        request: ChatGenerationRequest,
        cancel_event: asyncio.Event | None = None,
    ) -> ChatGenerationResponse:
        chunks: list[str] = []
        usage: UsageMetadata | None = None
        model = request.model or self._default_model

        async for event in self.stream(request, cancel_event=cancel_event):
            if isinstance(event, StreamDeltaEvent):
                chunks.append(event.delta)
            elif isinstance(event, StreamCompleteEvent):
                usage = event.usage
                model = event.model

        return ChatGenerationResponse(
            request_id=request.request_id,
            content="".join(chunks),
            provider=self.provider_id,
            model=model,
            usage=usage,
            finish_reason="stop",
        )

    async def stream(
        self,
        request: ChatGenerationRequest,
        cancel_event: asyncio.Event | None = None,
    ) -> AsyncIterator[StreamEvent]:
        bounded = build_bounded_context(
            request,
            max_history_turns=self._max_history_turns,
            max_context_chars=self._max_context_chars,
            max_message_chars=self._max_message_chars,
        )

        lowered = request.message.lower()
        if lowered == "/mock-error-rate-limit":
            raise AIProviderError(
                code=AIErrorCode.RATE_LIMITED,
                safe_message="Mock rate limit reached. Please retry shortly.",
                http_status=429,
                retryable=True,
            )
        if lowered == "/mock-error-timeout":
            raise AIProviderError(
                code=AIErrorCode.NETWORK_TIMEOUT,
                safe_message="Mock upstream timeout occurred.",
                http_status=504,
                retryable=True,
            )

        model = request.model or self._default_model
        turns_count = len(bounded)
        reply_text = (
            f"Namaste! Main Saarthi hoon (Mock Provider, context turns: {turns_count}). "
            f'Aapne kaha: "{request.message}"'
        )
        words = reply_text.split(" ")

        for idx, word in enumerate(words):
            if cancel_event is not None and cancel_event.is_set():
                raise AIProviderError(
                    code=AIErrorCode.REQUEST_CANCELLED,
                    safe_message="Generation cancelled by user.",
                    http_status=499,
                    retryable=False,
                )
            token = word if idx == len(words) - 1 else f"{word} "
            yield StreamDeltaEvent(request_id=request.request_id, delta=token)
            if lowered == "/mock-midstream-fail" and idx == 2:
                raise AIProviderError(
                    code=AIErrorCode.NETWORK_INTERRUPTED,
                    safe_message="Simulated mid-stream connection drop.",
                    http_status=502,
                    retryable=True,
                )
            if self._chunk_delay > 0:
                await asyncio.sleep(self._chunk_delay)

        yield StreamCompleteEvent(
            request_id=request.request_id,
            provider=self.provider_id,
            model=model,
            usage=UsageMetadata(
                input_tokens=max(1, sum(len(t.content) for t in bounded) // 4),
                output_tokens=max(1, len(words)),
                total_tokens=max(2, sum(len(t.content) for t in bounded) // 4 + len(words)),
            ),
            finish_reason="stop",
        )
