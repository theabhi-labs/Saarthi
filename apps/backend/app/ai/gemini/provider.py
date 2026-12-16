"""Concrete GeminiProvider implementing the AIProvider abstraction (ADR-003)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import cast

from google import genai

from app.ai.base import AIProvider
from app.ai.context_policy import build_bounded_context
from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.gemini.client import create_gemini_client
from app.ai.gemini.models import (
    DEFAULT_GEMINI_MODEL,
    build_generate_config,
    resolve_gemini_model,
    to_gemini_contents,
)
from app.ai.gemini.streaming import AsyncModelsClient, stream_gemini_response
from app.ai.schemas import (
    AIProviderStatus,
    ChatGenerationRequest,
    ChatGenerationResponse,
    StreamCompleteEvent,
    StreamDeltaEvent,
    StreamEvent,
    UsageMetadata,
)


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
    ) -> ChatGenerationResponse:
        chunks: list[str] = []
        usage: UsageMetadata | None = None
        model = self._default_model
        finish_reason = "stop"

        async for event in self.stream(request, cancel_event=cancel_event):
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

        bounded_turns = build_bounded_context(
            request,
            max_history_turns=self._max_history_turns,
            max_context_chars=self._max_context_chars,
            max_message_chars=self._max_message_chars,
        )
        contents = to_gemini_contents(bounded_turns)
        config = build_generate_config(request.temperature)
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
        ):
            yield event
