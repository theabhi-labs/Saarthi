"""Concrete GeminiProvider implementing the AIProvider abstraction (ADR-003)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Protocol, cast

from google import genai
from google.genai import types

from app.ai.base import AIProvider
from app.ai.context_policy import fit_memory_and_bounded_context
from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.gemini.client import create_gemini_client
from app.ai.gemini.models import (
    DEFAULT_GEMINI_MODEL,
    build_extraction_config,
    build_extraction_contents,
    build_generate_config,
    resolve_gemini_model,
    to_gemini_contents,
)
from app.ai.gemini.streaming import AsyncModelsClient, map_gemini_exception, stream_gemini_response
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


class _AsyncExtractionModelsClient(Protocol):
    async def generate_content(
        self,
        *,
        model: str,
        contents: list[types.Content],
        config: types.GenerateContentConfig,
    ) -> types.GenerateContentResponse: ...


class GeminiProvider(AIProvider):
    """Google Gemini API provider using the official google-genai SDK."""

    def __init__(
        self,
        *,
        api_key: str | None,
        default_model: str = DEFAULT_GEMINI_MODEL,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        max_history_turns: int = 20,
        max_context_chars: int = 48000,
        max_message_chars: int = 16000,
        client_override: genai.Client | None = None,
    ) -> None:
        self._api_key = api_key.strip() if api_key else None
        self._default_model = default_model.strip() or DEFAULT_GEMINI_MODEL
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._max_history_turns = max_history_turns
        self._max_context_chars = max_context_chars
        self._max_message_chars = max_message_chars
        self._client: genai.Client | None = client_override

    @property
    def provider_id(self) -> str:
        return "gemini"

    def get_status(self) -> AIProviderStatus:
        if not self._api_key and self._client is None:
            return AIProviderStatus(
                provider=self.provider_id,
                configured=False,
                ready=False,
                default_model=self._default_model,
                status="missing_credentials",
                message=(
                    "Gemini API credentials are not configured. Set GEMINI_API_KEY in a local "
                    "ignored .env file or runtime environment to enable live AI responses."
                ),
            )
        return AIProviderStatus(
            provider=self.provider_id,
            configured=True,
            ready=True,
            default_model=self._default_model,
            status="ready",
            message=f"Gemini provider is configured (default model: {self._default_model}).",
        )

    def _ensure_client(self) -> genai.Client:
        if self._client is not None:
            return self._client
        if not self._api_key:
            raise AIProviderError(
                code=AIErrorCode.MISSING_CREDENTIALS,
                safe_message=(
                    "Gemini API key is missing. Configure GEMINI_API_KEY in a local ignored .env "
                    "file before sending live chat requests."
                ),
                http_status=503,
                retryable=False,
            )
        self._client = create_gemini_client(
            api_key=self._api_key,
            timeout_seconds=self._timeout_seconds,
        )
        return self._client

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
        model = self._default_model
        finish_reason = "stop"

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
                finish_reason = event.finish_reason

        return ChatGenerationResponse(
            request_id=request.request_id,
            content="".join(chunks),
            provider=self.provider_id,
            model=model,
            usage=usage,
            finish_reason=finish_reason,
        )

    async def stream(
        self,
        request: ChatGenerationRequest,
        cancel_event: asyncio.Event | None = None,
        *,
        memory_context: str | None = None,
        dispatch_guard: Callable[[], bool] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        client = self._ensure_client()

        try:
            resolved_model = resolve_gemini_model(request.model, self._default_model)
        except ValueError as exc:
            raise AIProviderError(
                code=AIErrorCode.INVALID_REQUEST,
                safe_message=str(exc),
                http_status=422,
                retryable=False,
            ) from exc

        fitted_memory, bounded_turns = fit_memory_and_bounded_context(
            request,
            memory_context=memory_context,
            max_history_turns=self._max_history_turns,
            max_context_chars=self._max_context_chars,
            max_message_chars=self._max_message_chars,
        )
        contents = to_gemini_contents(bounded_turns)
        config = build_generate_config(
            request.temperature,
            memory_context=fitted_memory,
        )
        aio_models = cast(AsyncModelsClient, client.aio.models)

        async for event in stream_gemini_response(
            aio_models=aio_models,
            request_id=request.request_id,
            model=resolved_model,
            contents=contents,
            config=config,
            max_retries=self._max_retries,
            timeout_seconds=self._timeout_seconds,
            cancel_event=cancel_event,
            dispatch_guard=dispatch_guard,
        ):
            yield event

    async def extract_memories(
        self,
        request: MemoryExtractionPromptInput,
        cancel_event: asyncio.Event | None = None,
    ) -> str:
        """
        Invoke configured Gemini model with strict JSON schema & bounded retry
        (only transient timeout/503 errors retry once; auth/quota/invalid never retry).
        """
        if cancel_event is not None and cancel_event.is_set():
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message="Memory extraction cancelled.",
                http_status=499,
                retryable=False,
            )

        client = self._ensure_client()
        resolved_model = resolve_gemini_model(None, self._default_model)
        contents = build_extraction_contents(request)
        config = build_extraction_config()
        aio_models = cast(_AsyncExtractionModelsClient, client.aio.models)
        timeout = min(max(self._timeout_seconds, 2.0), 10.0)
        attempts_allowed = 2 if self._max_retries >= 1 else 1

        for attempt in range(attempts_allowed):
            if cancel_event is not None and cancel_event.is_set():
                raise AIProviderError(
                    code=AIErrorCode.REQUEST_CANCELLED,
                    safe_message="Memory extraction cancelled.",
                    http_status=499,
                    retryable=False,
                )
            try:
                response = await asyncio.wait_for(
                    aio_models.generate_content(
                        model=resolved_model,
                        contents=contents,
                        config=config,
                    ),
                    timeout=timeout,
                )
                return str(getattr(response, "text", None) or '{"candidates":[]}')
            except Exception as exc:
                mapped = map_gemini_exception(exc)
                transient = mapped.code in (
                    AIErrorCode.NETWORK_TIMEOUT,
                    AIErrorCode.PROVIDER_UNAVAILABLE,
                    AIErrorCode.NETWORK_INTERRUPTED,
                )
                if transient and attempt + 1 < attempts_allowed:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue
                raise mapped from exc

        return '{"candidates":[]}'
