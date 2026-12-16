"""Tests for AI provider abstraction, context policy, and Gemini adapter behavior."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from app.ai.context_policy import build_bounded_context
from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.gemini.models import build_generate_config, to_gemini_contents
from app.ai.gemini.provider import GeminiProvider
from app.ai.gemini.streaming import map_gemini_exception, stream_gemini_response
from app.ai.schemas import (
    ChatGenerationRequest,
    ConversationTurnMessage,
    StreamCompleteEvent,
    StreamDeltaEvent,
)
from app.ai.system_prompt import SAARTHI_SYSTEM_INSTRUCTION
from google.genai import errors as genai_errors
from google.genai import types


class _FakeChunk:
    def __init__(self, text: str | None, *, finish_reason: str | None = None) -> None:
        self.text = text
        self.usage_metadata = None
        self.candidates = (
            [type("Cand", (), {"finish_reason": finish_reason})()] if finish_reason else []
        )


class _FakeAsyncModels:
    def __init__(self, behaviors: list[list[Any] | Exception]) -> None:
        self._behaviors = behaviors
        self.calls = 0

    async def generate_content_stream(
        self,
        *,
        model: str,
        contents: list[types.Content],
        config: types.GenerateContentConfig,
    ) -> AsyncIterator[types.GenerateContentResponse]:
        _ = (model, contents, config)
        idx = self.calls
        self.calls += 1
        outcome = self._behaviors[idx]
        if isinstance(outcome, Exception):
            raise outcome

        async def _gen() -> AsyncIterator[types.GenerateContentResponse]:
            for item in outcome:
                if isinstance(item, Exception):
                    raise item
                yield item

        return _gen()


def test_gemini_provider_reports_missing_credentials() -> None:
    provider = GeminiProvider(api_key=None)
    status = provider.get_status()
    assert status.configured is False
    assert status.ready is False
    assert status.status == "missing_credentials"


@pytest.mark.anyio
async def test_gemini_provider_raises_safe_error_when_key_missing() -> None:
    provider = GeminiProvider(api_key="")
    req = ChatGenerationRequest(request_id="req_1001", message="Hello")
    with pytest.raises(AIProviderError) as exc_info:
        await provider.generate(req)
    assert exc_info.value.code == AIErrorCode.MISSING_CREDENTIALS
    assert exc_info.value.http_status == 503


def test_context_policy_bounds_turns_and_chars() -> None:
    history = [
        ConversationTurnMessage(role="user", content="msg1 " * 20),
        ConversationTurnMessage(role="assistant", content="msg2 " * 20),
        ConversationTurnMessage(role="user", content="recent"),
    ]
    req = ChatGenerationRequest(request_id="req_ctx1", message="latest", history=history)
    bounded = build_bounded_context(
        req,
        max_history_turns=2,
        max_context_chars=50,
        max_message_chars=100,
    )
    assert bounded[-1].content == "latest"
    assert bounded[0].content == "recent"
    assert len(bounded) == 2


def test_gemini_role_mapping_and_system_instruction() -> None:
    turns = [
        ConversationTurnMessage(role="user", content="Namaste"),
        ConversationTurnMessage(role="assistant", content="Namaste!"),
    ]
    contents = to_gemini_contents(turns)
    assert [c.role for c in contents] == ["user", "model"]

    cfg = build_generate_config(0.4)
    assert cfg.system_instruction == SAARTHI_SYSTEM_INSTRUCTION
    assert "Saarthi" in SAARTHI_SYSTEM_INSTRUCTION


def test_gemini_exception_mapping_covers_rate_limit_auth_and_timeout() -> None:
    err_401 = genai_errors.APIError(401, {"error": {"message": "API_KEY_INVALID"}})
    assert map_gemini_exception(err_401).code == AIErrorCode.INVALID_CREDENTIALS

    err_400_key = genai_errors.APIError(
        400, {"error": {"message": "API key not valid. Please pass a valid API key."}}
    )
    assert map_gemini_exception(err_400_key).code == AIErrorCode.INVALID_CREDENTIALS

    err_429 = genai_errors.APIError(429, {"error": {"message": "Too many requests"}})
    mapped_429 = map_gemini_exception(err_429)
    assert mapped_429.code == AIErrorCode.RATE_LIMITED
    assert mapped_429.retryable is True

    err_quota = genai_errors.APIError(429, {"error": {"message": "Quota exceeded for project"}})
    mapped_quota = map_gemini_exception(err_quota)
    assert mapped_quota.code == AIErrorCode.QUOTA_EXCEEDED
    assert mapped_quota.retryable is False

    assert map_gemini_exception(TimeoutError()).code == AIErrorCode.NETWORK_TIMEOUT


@pytest.mark.anyio
async def test_gemini_stream_retries_transient_503_before_first_token() -> None:
    fake_models = _FakeAsyncModels(
        behaviors=[
            genai_errors.APIError(503, {"error": {"message": "Service unavailable"}}),
            [_FakeChunk("Hello "), _FakeChunk("Saarthi", finish_reason="STOP")],
        ]
    )
    events = []
    async for evt in stream_gemini_response(
        aio_models=fake_models,
        request_id="req_retry1",
        model="gemini-3.8-flash",
        contents=[],
        config=build_generate_config(),
        max_retries=2,
        timeout_seconds=5.0,
    ):
        events.append(evt)

    assert fake_models.calls == 2
    assert [e.delta for e in events if isinstance(e, StreamDeltaEvent)] == ["Hello ", "Saarthi"]
    assert isinstance(events[-1], StreamCompleteEvent)


@pytest.mark.anyio
async def test_gemini_stream_does_not_retry_rate_limit_or_midstream_failure() -> None:
    rate_limit_models = _FakeAsyncModels(
        behaviors=[genai_errors.APIError(429, {"error": {"message": "Rate limited"}})]
    )
    with pytest.raises(AIProviderError) as exc_rl:
        async for _ in stream_gemini_response(
            aio_models=rate_limit_models,
            request_id="req_rl1",
            model="gemini-3.8-flash",
            contents=[],
            config=build_generate_config(),
            max_retries=2,
            timeout_seconds=5.0,
        ):
            pass
    assert exc_rl.value.code == AIErrorCode.RATE_LIMITED
    assert rate_limit_models.calls == 1

    midstream_models = _FakeAsyncModels(
        behaviors=[[_FakeChunk("Part1 "), ConnectionError("Dropped")]]
    )
    seen: list[str] = []
    with pytest.raises(AIProviderError) as exc_mid:
        async for evt in stream_gemini_response(
            aio_models=midstream_models,
            request_id="req_mid1",
            model="gemini-3.8-flash",
            contents=[],
            config=build_generate_config(),
            max_retries=2,
            timeout_seconds=5.0,
        ):
            if isinstance(evt, StreamDeltaEvent):
                seen.append(evt.delta)
    assert seen == ["Part1 "]
    assert exc_mid.value.code == AIErrorCode.NETWORK_INTERRUPTED
    assert midstream_models.calls == 1


@pytest.mark.anyio
async def test_gemini_stream_respects_cancellation_and_timeout() -> None:
    cancel = asyncio.Event()
    cancel.set()
    fake_models = _FakeAsyncModels(behaviors=[[_FakeChunk("Should not emit")]])
    with pytest.raises(AIProviderError) as exc_cancel:
        async for _ in stream_gemini_response(
            aio_models=fake_models,
            request_id="req_can1",
            model="gemini-3.8-flash",
            contents=[],
            config=build_generate_config(),
            max_retries=1,
            timeout_seconds=5.0,
            cancel_event=cancel,
        ):
            pass
    assert exc_cancel.value.code == AIErrorCode.REQUEST_CANCELLED
