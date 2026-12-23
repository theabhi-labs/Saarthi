"""Gemini streaming adapter, exception mapper, and bounded pre-stream retry logic."""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator, Callable
from typing import Protocol

from google.genai import errors as genai_errors
from google.genai import types

from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.schemas import StreamCompleteEvent, StreamDeltaEvent, StreamEvent, UsageMetadata


class AsyncModelsClient(Protocol):
    """Minimal protocol for google.genai async models client (enables clean unit testing)."""

    async def generate_content_stream(
        self,
        *,
        model: str,
        contents: list[types.Content],
        config: types.GenerateContentConfig,
    ) -> AsyncIterator[types.GenerateContentResponse]: ...


def map_gemini_exception(exc: Exception) -> AIProviderError:
    """Translate upstream google-genai / network errors into safe application errors."""
    if isinstance(exc, AIProviderError):
        return exc

    if isinstance(exc, asyncio.CancelledError):
        return AIProviderError(
            code=AIErrorCode.REQUEST_CANCELLED,
            safe_message="Request was cancelled.",
            http_status=499,
            retryable=False,
        )

    if isinstance(exc, TimeoutError):
        return AIProviderError(
            code=AIErrorCode.NETWORK_TIMEOUT,
            safe_message="Gemini API request timed out. Please try again.",
            http_status=504,
            retryable=True,
        )

    if isinstance(exc, genai_errors.APIError):
        status_code = getattr(exc, "code", 500)
        raw_msg = str(exc).lower()
        is_key_error = (
            "api key not valid" in raw_msg
            or "api_key_invalid" in raw_msg
            or "invalid api key" in raw_msg
            or ("api key" in raw_msg and "invalid" in raw_msg)
        )
        if status_code in (401, 403) or (status_code == 400 and is_key_error):
            return AIProviderError(
                code=AIErrorCode.INVALID_CREDENTIALS,
                safe_message="Configured Gemini API credentials were rejected by the provider.",
                http_status=401,
                retryable=False,
            )
        if status_code == 429:
            if "quota" in raw_msg or "exhausted" in raw_msg:
                return AIProviderError(
                    code=AIErrorCode.QUOTA_EXCEEDED,
                    safe_message="Gemini API quota exceeded. Check your plan or quota limits.",
                    http_status=429,
                    retryable=False,
                )
            return AIProviderError(
                code=AIErrorCode.RATE_LIMITED,
                safe_message="Gemini API rate limit reached. Please wait briefly before retrying.",
                http_status=429,
                retryable=True,
            )
        if status_code == 400:
            if "context" in raw_msg or "token" in raw_msg or "too large" in raw_msg:
                return AIProviderError(
                    code=AIErrorCode.CONTEXT_TOO_LARGE,
                    safe_message="Conversation context exceeded Gemini model limits.",
                    http_status=422,
                    retryable=False,
                )
            return AIProviderError(
                code=AIErrorCode.INVALID_REQUEST,
                safe_message="Gemini rejected the request payload.",
                http_status=400,
                retryable=False,
            )
        if status_code in (408, 504):
            return AIProviderError(
                code=AIErrorCode.NETWORK_TIMEOUT,
                safe_message="Gemini service timed out.",
                http_status=504,
                retryable=True,
            )
        if status_code in (500, 502, 503):
            return AIProviderError(
                code=AIErrorCode.PROVIDER_UNAVAILABLE,
                safe_message="Gemini service is temporarily unavailable.",
                http_status=503,
                retryable=True,
            )
        return AIProviderError(
            code=AIErrorCode.PROVIDER_UNAVAILABLE,
            safe_message="Upstream Gemini provider returned an error.",
            http_status=502,
            retryable=False,
        )

    if isinstance(exc, OSError | ConnectionError):
        return AIProviderError(
            code=AIErrorCode.NETWORK_INTERRUPTED,
            safe_message="Network connection to Gemini was interrupted.",
            http_status=502,
            retryable=True,
        )

    return AIProviderError(
        code=AIErrorCode.INTERNAL_ERROR,
        safe_message="Unexpected error during Gemini response generation.",
        http_status=500,
        retryable=False,
    )


def _extract_usage(chunk: types.GenerateContentResponse) -> UsageMetadata | None:
    meta = getattr(chunk, "usage_metadata", None)
    if meta is None:
        return None
    return UsageMetadata(
        input_tokens=getattr(meta, "prompt_token_count", None),
        output_tokens=getattr(meta, "candidates_token_count", None),
        total_tokens=getattr(meta, "total_token_count", None),
    )


async def stream_gemini_response(
    *,
    aio_models: AsyncModelsClient,
    request_id: str,
    model: str,
    contents: list[types.Content],
    config: types.GenerateContentConfig,
    max_retries: int,
    timeout_seconds: float,
    cancel_event: asyncio.Event | None = None,
    dispatch_guard: Callable[[], bool] | None = None,
) -> AsyncIterator[StreamEvent]:
    """Stream Gemini chunks with bounded pre-first-token retry and cancellation checks."""
    attempt = 0
    loop = asyncio.get_running_loop()
    overall_deadline = loop.time() + timeout_seconds

    while True:
        if (cancel_event is not None and cancel_event.is_set()) or (
            dispatch_guard is not None and not dispatch_guard()
        ):
            raise AIProviderError(
                code=AIErrorCode.REQUEST_CANCELLED,
                safe_message="Generation cancelled by user or session mode transition.",
                http_status=499,
                retryable=False,
            )

        emitted_any_delta = False
        latest_usage: UsageMetadata | None = None
        finish_reason = "stop"

        remaining_seconds = overall_deadline - loop.time()
        if remaining_seconds <= 0:
            raise AIProviderError(
                code=AIErrorCode.NETWORK_TIMEOUT,
                safe_message="Gemini API request timed out. Please try again.",
                http_status=504,
                retryable=True,
            )

        try:
            async with asyncio.timeout(remaining_seconds):
                response_stream = await aio_models.generate_content_stream(
                    model=model,
                    contents=contents,
                    config=config,
                )
                async for chunk in response_stream:
                    if (cancel_event is not None and cancel_event.is_set()) or (
                        dispatch_guard is not None and not dispatch_guard()
                    ):
                        raise AIProviderError(
                            code=AIErrorCode.REQUEST_CANCELLED,
                            safe_message="Generation cancelled by user or session mode transition.",
                            http_status=499,
                            retryable=False,
                        )

                    usage = _extract_usage(chunk)
                    if usage is not None:
                        latest_usage = usage

                    candidates = getattr(chunk, "candidates", None)
                    if candidates:
                        cand_finish = getattr(candidates[0], "finish_reason", None)
                        if cand_finish is not None:
                            finish_reason = str(cand_finish).lower()

                    delta_text = getattr(chunk, "text", None)
                    if isinstance(delta_text, str) and delta_text:
                        emitted_any_delta = True
                        yield StreamDeltaEvent(request_id=request_id, delta=delta_text)

            yield StreamCompleteEvent(
                request_id=request_id,
                provider="gemini",
                model=model,
                usage=latest_usage,
                finish_reason=finish_reason,
            )
            return
        except Exception as exc:
            if (cancel_event is not None and cancel_event.is_set()) or (
                dispatch_guard is not None and not dispatch_guard()
            ):
                raise AIProviderError(
                    code=AIErrorCode.REQUEST_CANCELLED,
                    safe_message="Generation cancelled by user or session mode transition.",
                    http_status=499,
                    retryable=False,
                ) from exc
            mapped = map_gemini_exception(exc)
            # Never retry rate limits, cancellations, client errors, or mid-stream failures
            can_retry = (
                not emitted_any_delta
                and mapped.retryable
                and mapped.code
                in (
                    AIErrorCode.PROVIDER_UNAVAILABLE,
                    AIErrorCode.NETWORK_TIMEOUT,
                    AIErrorCode.NETWORK_INTERRUPTED,
                )
                and attempt < max_retries
            )
            if not can_retry:
                raise mapped from exc

            backoff = (0.5 * (2**attempt)) + random.uniform(0.05, 0.25)
            if loop.time() + backoff >= overall_deadline:
                raise mapped from exc
            attempt += 1
            await asyncio.sleep(backoff)
            if (cancel_event is not None and cancel_event.is_set()) or (
                dispatch_guard is not None and not dispatch_guard()
            ):
                raise AIProviderError(
                    code=AIErrorCode.REQUEST_CANCELLED,
                    safe_message="Retry aborted due to cancellation or session mode transition.",
                    http_status=499,
                    retryable=False,
                ) from exc
