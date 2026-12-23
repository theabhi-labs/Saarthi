"""Deterministic mock AI provider for CI, offline tests, and controlled E2E validation."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Callable

from app.ai.base import AIProvider
from app.ai.context_policy import fit_memory_and_bounded_context
from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.schemas import (
    AIProviderStatus,
    ChatGenerationRequest,
    ChatGenerationResponse,
    MemoryExtractionPromptInput,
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
        extraction_override: Callable[[MemoryExtractionPromptInput], str] | None = None,
    ) -> None:
        self._default_model = default_model
        self._chunk_delay = chunk_delay_seconds
        self._max_history_turns = max_history_turns
        self._max_context_chars = max_context_chars
        self._max_message_chars = max_message_chars
        self._extraction_override = extraction_override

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
        *,
        memory_context: str | None = None,
        dispatch_guard: Callable[[], bool] | None = None,
    ) -> ChatGenerationResponse:
        chunks: list[str] = []
        usage: UsageMetadata | None = None
        model = request.model or self._default_model

        async for event in self.stream(
            request,
            cancel_event=cancel_event,
            memory_context=memory_context,
            dispatch_guard=dispatch_guard,
        ):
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
        *,
        memory_context: str | None = None,
        dispatch_guard: Callable[[], bool] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        _fitted_memory, bounded = fit_memory_and_bounded_context(
            request,
            memory_context=memory_context,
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
            if (cancel_event is not None and cancel_event.is_set()) or (
                dispatch_guard is not None and not dispatch_guard()
            ):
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

    def set_extraction_override(
        self,
        override: Callable[[MemoryExtractionPromptInput], str] | None,
    ) -> None:
        """Test hook allowing deterministic injection of valid/malformed/failing responses."""
        self._extraction_override = override

    async def extract_memories(
        self,
        request: MemoryExtractionPromptInput,
        cancel_event: asyncio.Event | None = None,
    ) -> str:
        """Deterministic rule-based offline memory candidate extractor for CI & tests."""
        if cancel_event is not None and cancel_event.is_set():
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message="Memory extraction cancelled.",
                http_status=499,
                retryable=False,
            )

        if self._extraction_override is not None:
            return self._extraction_override(request)

        text = request.user_message.strip()
        lower = text.lower()
        candidates: list[dict[str, object]] = []

        rule_specs: tuple[tuple[str, re.Pattern[str], str, list[str]], ...] = (
            (
                "preference",
                re.compile(
                    r"\b(?:i\s+prefer|always\s+reply|mujhe\s+.*\s+pasand|prefer\s+short)\b",
                    re.IGNORECASE,
                ),
                "User stated a persistent communication or workflow preference.",
                ["preference"],
            ),
            (
                "personal_context",
                re.compile(r"\b(?:i\s+live\s+in|my\s+name\s+is|mera\s+naam)\b", re.IGNORECASE),
                "User shared personal background context.",
                ["personal"],
            ),
            (
                "project_context",
                re.compile(
                    r"\b(?:building\s+saarthi|working\s+on\s+project|mera\s+project)\b",
                    re.IGNORECASE,
                ),
                "User described an active engineering project.",
                ["project"],
            ),
            (
                "goal",
                re.compile(r"\b(?:my\s+goal\s+is|i\s+want\s+to\s+ship|lakshya)\b", re.IGNORECASE),
                "User expressed a medium- or long-term goal.",
                ["goal"],
            ),
            (
                "workflow",
                re.compile(
                    r"\b(?:my\s+workflow|every\s+morning\s+i|always\s+run)\b", re.IGNORECASE
                ),
                "User shared a recurring workflow habit.",
                ["workflow"],
            ),
            (
                "alias",
                re.compile(r"\b(?:call\s+my\s+.*\s+alias|shortcut\s+for)\b", re.IGNORECASE),
                "User defined a custom alias or shortcut.",
                ["alias"],
            ),
            (
                "fact",
                re.compile(
                    r"\b(?:my\s+laptop\s+has|i\s+use\s+windows|remember\s+that)\b", re.IGNORECASE
                ),
                "User shared a factual reference detail.",
                ["fact"],
            ),
        )

        for cat, pat, reason, ents in rule_specs:
            if pat.search(lower):
                candidates.append(
                    {
                        "category": cat,
                        "content": text[:300],
                        "confidence": 0.9,
                        "reason": reason,
                        "entities": ents,
                    }
                )
                if len(candidates) >= 3:
                    break

        return json.dumps({"candidates": candidates})
