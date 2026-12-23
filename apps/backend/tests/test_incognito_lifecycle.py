"""
Stage 6.4.2 comprehensive integration & adversarial security tests for Incognito lifecycle,
atomic activation/termination, provider-dispatch race protection, and retry cancellation.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.gemini.provider import GeminiProvider
from app.ai.mock_provider import MockAIProvider
from app.ai.schemas import (
    ChatGenerationRequest,
    ChatGenerationResponse,
    StreamEvent,
)
from app.core.config import AppSettings
from app.main import create_app
from app.memory.approval import canonical_create_payload_hash, issue_approval_header
from app.memory.extractor import (
    ExtractionTriggerRequest,
    MemoryExtractionOrchestrator,
    MemoryProposal,
)
from app.memory.normalizer import build_normalized_keywords
from app.memory.retriever import MemoryRetriever, RetrievalRequest, RetrievalResult, ScoringConfig
from app.memory.schemas import (
    MemoryConsentAuthorization,
    MemoryCreateRequest,
)
from app.storage.exceptions import StorageAccessDeniedError
from app.storage.incognito import (
    IncognitoSessionRegistry,
    PersistentOperationLease,
    is_valid_incognito_session_id_format,
)
from app.storage.repository import StorageRepository
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google import genai

_TOKEN = "e" * 64
_APPROVAL_SECRET = "f" * 64
_NORM_SID = "main_incog_lifecycle_01"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}
_NORM_HDR = {**_AUTH, "X-Saarthi-Session-Id": _NORM_SID}


class _TrackingSpyProvider(MockAIProvider):
    """Spy provider capturing invocations, memory_context, and dispatch gating."""

    def __init__(self, *, response_delay_seconds: float = 0.0) -> None:
        super().__init__(chunk_delay_seconds=response_delay_seconds)
        self._response_delay = response_delay_seconds
        self.generate_calls: list[tuple[str, str | None]] = []
        self.stream_calls: list[tuple[str, str | None]] = []

    async def generate(
        self,
        request: ChatGenerationRequest,
        cancel_event: asyncio.Event | None = None,
        *,
        memory_context: str | None = None,
        dispatch_guard: Callable[[], bool] | None = None,
    ) -> ChatGenerationResponse:
        self.generate_calls.append((request.request_id, memory_context))
        if self._response_delay > 0:
            await asyncio.sleep(self._response_delay)
        return await super().generate(
            request,
            cancel_event=cancel_event,
            memory_context=memory_context,
            dispatch_guard=dispatch_guard,
        )

    async def stream(
        self,
        request: ChatGenerationRequest,
        cancel_event: asyncio.Event | None = None,
        *,
        memory_context: str | None = None,
        dispatch_guard: Callable[[], bool] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        self.stream_calls.append((request.request_id, memory_context))
        async for ev in super().stream(
            request,
            cancel_event=cancel_event,
            memory_context=memory_context,
            dispatch_guard=dispatch_guard,
        ):
            yield ev


def _build_app(
    tmp_path: Path,
    *,
    provider: Any | None = None,
    allow_testserver_host: bool = True,
) -> FastAPI:
    settings = AppSettings(ai_provider="mock", data_dir=str(tmp_path))
    return create_app(
        settings=settings,
        provider_override=provider if provider is not None else _TrackingSpyProvider(),
        auth_token_override=_TOKEN,
        approval_secret_override=_APPROVAL_SECRET,
        allow_testserver_host=allow_testserver_host,
    )


async def _seed_memory_async(app: FastAPI, *, content: str, sensitivity: str = "normal") -> str:
    repo: StorageRepository = app.state.storage_repo
    rec = await repo.insert_memory(
        category="preference",
        content=content,
        keywords_normalized=build_normalized_keywords(content, ["editor", "theme", "python"]),
        entities=["python", "editor"],
        is_pinned=False,
        confidence=0.95,
        sensitivity=sensitivity,
    )
    return str(rec.id)


# ---------------------------------------------------------------------------
# 9.1 Registry & Generation Lifecycle Tests
# ---------------------------------------------------------------------------


def test_registry_generation_lifecycle_and_unsealed_rejection() -> None:
    registry = IncognitoSessionRegistry(expected_auth_token=_TOKEN)
    assert registry.current_mode == "normal"
    assert registry.current_generation == 0
    assert registry.active_session_id is None

    norm_snap = registry.capture_session_snapshot(session_id=_NORM_SID)
    assert norm_snap.mode == "normal"
    assert norm_snap.generation == 0
    assert registry.is_snapshot_valid_for_persistence(norm_snap) is True

    # Forged or unsealed incog_ IDs fail closed
    assert is_valid_incognito_session_id_format("incog_invalid") is False
    assert is_valid_incognito_session_id_format(f"incog_{'a' * 32}") is True
    with pytest.raises(StorageAccessDeniedError):
        registry.capture_session_snapshot(session_id=f"incog_{'a' * 32}")

    # Activate Incognito -> generation bumps, old normal snapshot invalidates
    act1 = registry.activate_incognito_session(presented_auth_token=_TOKEN, idempotent=True)
    assert act1.created is True
    assert act1.mode == "incognito"
    assert act1.generation == 1
    assert is_valid_incognito_session_id_format(act1.context.session_id) is True
    assert registry.is_snapshot_valid_for_persistence(norm_snap) is False

    # Normal dispatch fails against invalidated snapshot
    ev = asyncio.Event()
    with pytest.raises(StorageAccessDeniedError):
        registry.admit_provider_dispatch(
            request_id="req_stale_norm",
            snapshot=norm_snap,
            cancel_event=ev,
        )

    incog_snap = registry.capture_session_snapshot(
        session_id=act1.context.session_id,
        trusted_context=act1.context,
    )
    assert incog_snap.mode == "incognito"
    assert incog_snap.generation == 1
    assert registry.is_snapshot_valid_for_persistence(incog_snap) is False

    # End Incognito -> generation bumps to 2, ended incog snapshot permanently rejected
    term = registry.end_incognito_session_checked(act1.context.session_id)
    assert term.ended is True
    assert term.mode == "normal"
    assert term.generation == 2
    assert term.active is False
    with pytest.raises(StorageAccessDeniedError):
        registry.admit_provider_dispatch(
            request_id="req_stale_incog",
            snapshot=incog_snap,
            cancel_event=asyncio.Event(),
        )
    with pytest.raises(StorageAccessDeniedError):
        registry.capture_session_snapshot(
            session_id=act1.context.session_id,
            trusted_context=act1.context,
        )


def test_registry_concurrent_activation_dedup_and_invariants() -> None:
    registry = IncognitoSessionRegistry(expected_auth_token=_TOKEN)

    def _activate() -> tuple[str, bool, int]:
        res = registry.activate_incognito_session(presented_auth_token=_TOKEN, idempotent=True)
        return res.context.session_id, res.created, res.generation

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _i: _activate(), range(16)))

    created_count = sum(1 for _, created, _ in results if created)
    session_ids = {sid for sid, _, _ in results}
    assert created_count == 1
    assert len(session_ids) == 1
    active_sid = next(iter(session_ids))

    # Concurrent capture and terminate/activate never produces torn state
    def _mix(idx: int) -> None:
        if idx % 3 == 0:
            registry.activate_incognito_session(presented_auth_token=_TOKEN, idempotent=True)
        elif idx % 3 == 1:
            registry.end_incognito_session_checked(active_sid)
        else:
            snap = registry.capture_session_snapshot(session_id=_NORM_SID)
            assert snap.mode in ("normal", "incognito")

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(_mix, range(30)))

    mode = registry.current_mode
    cur_sid = registry.active_session_id
    assert (mode == "incognito") == (cur_sid is not None)


# ---------------------------------------------------------------------------
# 9.2 Provider Dispatch Admission & Retry Prevention Tests
# ---------------------------------------------------------------------------


def test_retrieval_to_dispatch_race_blocked_on_chat_and_stream(tmp_path: Path) -> None:
    async def _run() -> None:
        spy = _TrackingSpyProvider()
        app = _build_app(tmp_path, provider=spy)
        async with app.router.lifespan_context(app):
            await _seed_memory_async(
                app, content="User prefers dark editor theme in Python projects."
            )

            base_retriever: MemoryRetriever = app.state.memory_retriever
            in_retrieval = asyncio.Event()
            release_retrieval = asyncio.Event()

            class _BarrierRetriever(MemoryRetriever):
                async def retrieve(
                    self,
                    request: RetrievalRequest,
                    *,
                    scoring_config: ScoringConfig | None = None,
                    now_utc: datetime | None = None,
                ) -> RetrievalResult:
                    in_retrieval.set()
                    await release_retrieval.wait()
                    return await base_retriever.retrieve(
                        request,
                        scoring_config=scoring_config,
                        now_utc=now_utc,
                    )

            app.state.memory_retriever = _BarrierRetriever(
                app.state.storage_repo,
                incognito_registry=app.state.incognito_registry,
                memory_service=app.state.memory_service,
            )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                for idx, endpoint in enumerate(("/api/v1/chat", "/api/v1/chat/stream")):
                    cur_sid = app.state.incognito_registry.active_session_id
                    if cur_sid is not None:
                        del_resp = await client.delete(
                            f"/api/v1/incognito-sessions/{cur_sid}", headers=_AUTH
                        )
                        assert del_resp.status_code == 200

                    in_retrieval.clear()
                    release_retrieval.clear()

                    req_id = f"req_barrier_{idx}"
                    chat_task = asyncio.create_task(
                        client.post(
                            endpoint,
                            headers=_NORM_HDR,
                            json={
                                "request_id": req_id,
                                "message": "What dark editor theme do I prefer?",
                                "use_memory": True,
                            },
                        )
                    )
                    await asyncio.wait_for(in_retrieval.wait(), timeout=2.0)

                    # Activate Incognito WHILE Normal request is paused in retrieval
                    act_resp = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                    assert act_resp.status_code == 201
                    release_retrieval.set()

                    chat_resp = await asyncio.wait_for(chat_task, timeout=2.0)
                    if endpoint == "/api/v1/chat":
                        assert chat_resp.status_code == 499
                        assert chat_resp.json()["detail"]["code"] == "REQUEST_CANCELLED"
                    else:
                        assert chat_resp.status_code == 200
                        assert "REQUEST_CANCELLED" in chat_resp.text

            # Provider was NEVER invoked for either stalled Normal request; zero memory leaked
            assert spy.generate_calls == []
            assert spy.stream_calls == []
            assert app.state.incognito_registry.active_request_count == 0
            assert len(app.state.active_requests) == 0

    asyncio.run(_run())


def test_retry_attempt_denied_after_incognito_activation(tmp_path: Path) -> None:
    async def _run() -> None:
        attempts_total = 0
        attempt_entered = asyncio.Event()
        allow_fail = asyncio.Event()

        class _EmptyStream:
            def __aiter__(self) -> AsyncIterator[Any]:
                return self

            async def __anext__(self) -> Any:
                raise StopAsyncIteration

        class _FakeModels:
            async def generate_content_stream(self, **_kwargs: Any) -> AsyncIterator[Any]:
                nonlocal attempts_total
                attempts_total += 1
                if attempts_total in (1, 2):
                    attempt_entered.set()
                    await allow_fail.wait()
                    raise TimeoutError("transient upstream blip")
                return _EmptyStream()

        class _FakeAio:
            models = _FakeModels()

        class _FakeGenAIClient:
            aio = _FakeAio()

        gemini = GeminiProvider(
            api_key="test-key-placeholder",
            timeout_seconds=2.0,
            max_retries=2,
            client_override=cast(genai.Client, _FakeGenAIClient()),
        )
        app = _build_app(tmp_path, provider=gemini)

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # 1) Non-streaming /chat retry blocked when Incognito activates before attempt 2
                attempt_entered.clear()
                allow_fail.clear()
                gen_task = asyncio.create_task(
                    client.post(
                        "/api/v1/chat",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_retry_gen",
                            "message": "Hello",
                            "use_memory": True,
                        },
                    )
                )
                await asyncio.wait_for(attempt_entered.wait(), timeout=2.0)
                act_resp = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert act_resp.status_code == 201
                incog_sid = act_resp.json()["session_id"]
                allow_fail.set()
                gen_resp = await asyncio.wait_for(gen_task, timeout=5.0)
                assert gen_resp.status_code == 499
                assert attempts_total == 1

                # Reset back to Normal for /chat/stream retry test
                del_resp = await client.delete(
                    f"/api/v1/incognito-sessions/{incog_sid}", headers=_AUTH
                )
                assert del_resp.status_code == 200

                # 2) Streaming /chat/stream retry blocked when Incognito activates before attempt 2
                attempt_entered.clear()
                allow_fail.clear()
                stream_task = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_retry_stream",
                            "message": "Hello",
                            "use_memory": True,
                        },
                    )
                )
                await asyncio.wait_for(attempt_entered.wait(), timeout=2.0)
                act_resp2 = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert act_resp2.status_code == 201
                allow_fail.set()
                stream_resp = await asyncio.wait_for(stream_task, timeout=5.0)
                assert stream_resp.status_code == 200
                assert "REQUEST_CANCELLED" in stream_resp.text
                assert attempts_total == 2

            assert app.state.incognito_registry.active_request_count == 0
            assert len(app.state.active_requests) == 0

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 9.3 Active Request Cancellation & Cleanup Tests
# ---------------------------------------------------------------------------


def test_incognito_cancels_active_normal_but_not_incognito_and_cleans_up(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        norm_started = asyncio.Event()
        norm_release = asyncio.Event()
        incog_started = asyncio.Event()
        incog_release = asyncio.Event()

        class _ControlledStreamProvider(MockAIProvider):
            async def stream(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> AsyncIterator[StreamEvent]:
                if request.request_id == "req_active_norm":
                    norm_started.set()
                    await norm_release.wait()
                elif request.request_id == "req_active_incog":
                    incog_started.set()
                    await incog_release.wait()
                async for ev in super().stream(
                    request,
                    cancel_event=cancel_event,
                    memory_context=memory_context,
                    dispatch_guard=dispatch_guard,
                ):
                    yield ev

        app = _build_app(tmp_path, provider=_ControlledStreamProvider())
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # Completed normal request beforehand stays successful
                done_resp = await client.post(
                    "/api/v1/chat",
                    headers=_NORM_HDR,
                    json={"request_id": "req_done_norm", "message": "Hi"},
                )
                assert done_resp.status_code == 200

                # Start active normal stream
                norm_task = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers=_NORM_HDR,
                        json={"request_id": "req_active_norm", "message": "Hold"},
                    )
                )
                await asyncio.wait_for(norm_started.wait(), timeout=2.0)

                # Activate Incognito -> active normal cancelled immediately
                act_resp = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert act_resp.status_code == 201
                incog_sid = act_resp.json()["session_id"]
                norm_release.set()
                norm_resp = await asyncio.wait_for(norm_task, timeout=2.0)
                assert "REQUEST_CANCELLED" in norm_resp.text

                # Start active Incognito stream; idempotent POST must NOT cancel it
                incog_task = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers={**_AUTH, "X-Saarthi-Session-Id": incog_sid},
                        json={"request_id": "req_active_incog", "message": "Private"},
                    )
                )
                await asyncio.wait_for(incog_started.wait(), timeout=2.0)
                repeat_post = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert repeat_post.status_code == 200
                assert repeat_post.json()["created"] is False
                assert repeat_post.json()["session_id"] == incog_sid
                incog_release.set()
                incog_resp = await asyncio.wait_for(incog_task, timeout=2.0)
                assert incog_resp.status_code == 200
                assert '"event_type": "complete"' in incog_resp.text

                assert app.state.incognito_registry.active_request_count == 0
                assert len(app.state.active_requests) == 0

                # Shutdown cancels remaining requests & clears registry idempotently
                shutdown1 = await client.post("/api/v1/system/shutdown", headers=_AUTH)
                assert shutdown1.status_code == 200
                assert app.state.incognito_registry.active_session_id is None
                app.state.incognito_registry.clear_all()

    asyncio.run(_run())


def test_incognito_to_normal_and_error_cancel_cleanup(tmp_path: Path) -> None:
    async def _run() -> None:
        incog_started = asyncio.Event()
        incog_release = asyncio.Event()

        class _FailingOrControlledProvider(MockAIProvider):
            async def generate(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> ChatGenerationResponse:
                if request.request_id == "req_err_gen":
                    raise AIProviderError(
                        code=AIErrorCode.PROVIDER_UNAVAILABLE,
                        safe_message="Simulated error",
                        http_status=503,
                        retryable=True,
                    )
                return await super().generate(
                    request,
                    cancel_event=cancel_event,
                    memory_context=memory_context,
                    dispatch_guard=dispatch_guard,
                )

            async def stream(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> AsyncIterator[StreamEvent]:
                if request.request_id == "req_incog_end_race":
                    incog_started.set()
                    await incog_release.wait()
                async for ev in super().stream(
                    request,
                    cancel_event=cancel_event,
                    memory_context=memory_context,
                    dispatch_guard=dispatch_guard,
                ):
                    yield ev

        app = _build_app(tmp_path, provider=_FailingOrControlledProvider())
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # 1) Provider exception cleans up request tracking
                err_resp = await client.post(
                    "/api/v1/chat",
                    headers=_NORM_HDR,
                    json={"request_id": "req_err_gen", "message": "Boom"},
                )
                assert err_resp.status_code == 503
                assert app.state.incognito_registry.active_request_count == 0
                assert len(app.state.active_requests) == 0

                # 2) Incognito -> Normal: DELETE cancels active request of that Incognito session
                act = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert act.status_code == 201
                incog_sid = act.json()["session_id"]

                incog_task = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers={**_AUTH, "X-Saarthi-Session-Id": incog_sid},
                        json={"request_id": "req_incog_end_race", "message": "Run"},
                    )
                )
                await asyncio.wait_for(incog_started.wait(), timeout=2.0)

                del_resp = await client.delete(
                    f"/api/v1/incognito-sessions/{incog_sid}", headers=_AUTH
                )
                assert del_resp.status_code == 200
                assert del_resp.json()["ended"] is True
                incog_release.set()

                incog_resp = await asyncio.wait_for(incog_task, timeout=2.0)
                assert "REQUEST_CANCELLED" in incog_resp.text
                assert app.state.incognito_registry.active_request_count == 0
                assert len(app.state.active_requests) == 0

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 9.4 HTTP API & Security Tests
# ---------------------------------------------------------------------------


def test_http_incognito_endpoints_security_and_stale_delete_protection(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = _build_app(tmp_path, allow_testserver_host=False)
    caplog.set_level(logging.INFO)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        # Auth & loopback checks
        assert client.post("/api/v1/incognito-sessions").status_code == 401
        assert (
            client.post(
                "/api/v1/incognito-sessions",
                headers={"Authorization": "Bearer wrong"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v1/incognito-sessions",
                headers={**_AUTH, "Host": "evil.example.com"},
            ).status_code
            == 403
        )

        # Malformed session ID -> 422
        bad_del = client.delete("/api/v1/incognito-sessions/not_valid", headers=_AUTH)
        assert bad_del.status_code == 422
        assert bad_del.json()["detail"]["code"] == "INVALID_SESSION_ID"

        # Create A -> idempotent repeat -> End A
        r_a1 = client.post("/api/v1/incognito-sessions", headers=_AUTH)
        assert r_a1.status_code == 201
        data_a = r_a1.json()
        sid_a = data_a["session_id"]
        assert data_a["active"] is True
        assert data_a["mode"] == "incognito"
        assert data_a["created"] is True
        assert set(data_a.keys()) == {"session_id", "active", "mode", "generation", "created"}

        r_a2 = client.post("/api/v1/incognito-sessions", headers=_AUTH)
        assert r_a2.status_code == 200
        assert r_a2.json()["session_id"] == sid_a
        assert r_a2.json()["created"] is False

        del_a = client.delete(f"/api/v1/incognito-sessions/{sid_a}", headers=_AUTH)
        assert del_a.status_code == 200
        assert del_a.json()["ended"] is True
        assert del_a.json()["active"] is False
        assert del_a.json()["mode"] == "normal"

        # Duplicate DELETE(A) does not mutate state or double-bump generation
        gen_after_end_a = del_a.json()["generation"]
        del_a2 = client.delete(f"/api/v1/incognito-sessions/{sid_a}", headers=_AUTH)
        assert del_a2.status_code == 200
        assert del_a2.json()["ended"] is False
        assert del_a2.json()["generation"] == gen_after_end_a

        # Create B, then stale DELETE(A) MUST NOT terminate B
        r_b = client.post("/api/v1/incognito-sessions", headers=_AUTH)
        assert r_b.status_code == 201
        sid_b = r_b.json()["session_id"]
        assert sid_b != sid_a

        stale_del_a = client.delete(f"/api/v1/incognito-sessions/{sid_a}", headers=_AUTH)
        assert stale_del_a.status_code == 200
        assert stale_del_a.json()["ended"] is False
        assert stale_del_a.json()["active"] is True
        assert app.state.incognito_registry.active_session_id == sid_b

        # Unknown well-formed DELETE leaves B intact
        unknown_sid = f"incog_{'0' * 32}"
        unk_del = client.delete(f"/api/v1/incognito-sessions/{unknown_sid}", headers=_AUTH)
        assert unk_del.status_code == 200
        assert unk_del.json()["ended"] is False
        assert app.state.incognito_registry.active_session_id == sid_b

    # Verify zero secrets or HMAC keys appear in responses or logs
    combined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert _TOKEN not in combined_logs
    assert _APPROVAL_SECRET not in combined_logs
    assert "registry_seal" not in json.dumps(data_a)
    assert "admission_seal" not in json.dumps(data_a)


def test_concurrent_http_post_and_delete(tmp_path: Path) -> None:
    async def _run() -> None:
        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                posts = await asyncio.gather(
                    *[client.post("/api/v1/incognito-sessions", headers=_AUTH) for _ in range(6)]
                )
                assert sum(1 for r in posts if r.status_code == 201) == 1
                assert all(r.status_code in (200, 201) for r in posts)
                sid = posts[0].json()["session_id"]

                dels = await asyncio.gather(
                    *[
                        client.delete(f"/api/v1/incognito-sessions/{sid}", headers=_AUTH)
                        for _ in range(4)
                    ]
                )
                assert sum(1 for r in dels if r.json()["ended"]) == 1
                assert app.state.incognito_registry.current_mode == "normal"

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 9.5 Memory, Proposal & Bookkeeping Isolation Tests
# ---------------------------------------------------------------------------


def test_incognito_transition_purges_only_incognito_proposals_and_isolates_bookkeeping(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        spy = _TrackingSpyProvider()
        app = _build_app(tmp_path, provider=spy)
        async with app.router.lifespan_context(app):
            mem_id = await _seed_memory_async(
                app, content="User prefers concise TypeScript code reviews."
            )

            extractor: MemoryExtractionOrchestrator = app.state.memory_extractor
            repo: StorageRepository = app.state.storage_repo

            # Create a legitimate pending proposal in Normal session
            norm_proposal = MemoryProposal(
                proposal_id="prop_norm_keep_01",
                owner_session_id=_NORM_SID,
                category="preference",
                content="Keep normal session proposal alive across Incognito.",
                entities=[],
                confidence=0.92,
                reason="Test preservation",
                source_turn_id="turn_norm_keep",
                created_at=datetime.now(UTC).isoformat(),
            )
            extractor.proposal_store.add(norm_proposal)

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                before_rec = await repo.get_memory(mem_id)
                assert before_rec is not None
                before_recalled = before_rec.last_recalled_at

                # Activate Incognito
                act_resp = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert act_resp.status_code == 201
                incog_sid = act_resp.json()["session_id"]

                # Incognito chat performs zero retrieval, zero extraction, zero recall bookkeeping
                incog_chat = await client.post(
                    "/api/v1/chat",
                    headers={**_AUTH, "X-Saarthi-Session-Id": incog_sid},
                    json={
                        "request_id": "req_incog_chat",
                        "message": "Remember my TypeScript preference",
                        "use_memory": True,
                    },
                )
                assert incog_chat.status_code == 200
                assert spy.generate_calls[-1] == ("req_incog_chat", None)

                # Ending Incognito purges ONLY Incognito proposals & leaves Normal intact
                incog_prop = MemoryProposal(
                    proposal_id="prop_incog_tmp_01",
                    owner_session_id=incog_sid,
                    category="fact",
                    content="Temporary volatile item under incog session.",
                    entities=[],
                    confidence=0.9,
                    reason="Test purge",
                    source_turn_id="turn_incog_tmp",
                    created_at=datetime.now(UTC).isoformat(),
                )
                extractor.proposal_store.add(incog_prop)
                assert (
                    extractor.proposal_store.get(incog_prop.proposal_id, owner_session_id=incog_sid)
                    is not None
                )

                end_resp = await client.delete(
                    f"/api/v1/incognito-sessions/{incog_sid}", headers=_AUTH
                )
                assert end_resp.status_code == 200
                assert end_resp.json()["ended"] is True

                after_rec = await repo.get_memory(mem_id)
                assert after_rec is not None
                assert after_rec.last_recalled_at == before_recalled

                assert (
                    extractor.proposal_store.get(incog_prop.proposal_id, owner_session_id=incog_sid)
                    is None
                )
                assert (
                    extractor.proposal_store.get(
                        norm_proposal.proposal_id, owner_session_id=_NORM_SID
                    )
                    is not None
                )

                # Attempting to commit via stale Incognito session fails closed (403)
                req_payload = MemoryCreateRequest(
                    category="preference",
                    content="Should never commit using stale incog session.",
                    authorization=MemoryConsentAuthorization(
                        approval_source="user_confirmed",
                        explicit_user_confirmed=True,
                    ),
                )
                payload_hash = canonical_create_payload_hash(req_payload)
                stale_token = issue_approval_header(
                    approval_secret=_APPROVAL_SECRET,
                    operation="create",
                    memory_id=None,
                    payload_hash=payload_hash,
                    session_id=incog_sid,
                )
                forged_create = await client.post(
                    "/api/v1/memories",
                    headers={
                        **_AUTH,
                        "X-Saarthi-Session-Id": incog_sid,
                        "X-Saarthi-Approval-Token": stale_token,
                    },
                    json=req_payload.model_dump(mode="json"),
                )
                assert forged_create.status_code == 403

                # Legitimate Normal-mode one-time approval still succeeds
                norm_token = issue_approval_header(
                    approval_secret=_APPROVAL_SECRET,
                    operation="create",
                    memory_id=None,
                    payload_hash=payload_hash,
                    session_id=_NORM_SID,
                )
                ok_create = await client.post(
                    "/api/v1/memories",
                    headers={
                        **_AUTH,
                        "X-Saarthi-Session-Id": _NORM_SID,
                        "X-Saarthi-Approval-Token": norm_token,
                    },
                    json=req_payload.model_dump(mode="json"),
                )
                assert ok_create.status_code == 201

                # Verify extraction attempt under Incognito skips cleanly
                res = await extractor.extract_from_completed_turn(
                    ExtractionTriggerRequest(
                        turn_id="turn_incog_direct",
                        user_message="My name is Aarav and I live in Pune.",
                        assistant_reply="Got it.",
                        turn_completed=True,
                    ),
                    session_id=incog_sid,
                    claimed_incognito=True,
                )
                assert res.status == "skipped_incognito"

    asyncio.run(_run())


def test_registry_persistent_operation_lease_forging_idempotency_and_guards() -> None:
    registry = IncognitoSessionRegistry(expected_auth_token=_TOKEN)
    snap = registry.capture_session_snapshot(session_id=_NORM_SID)

    lease = registry.acquire_persistent_lease(
        snapshot=snap,
        operation_type="settings_write",
        operation_id="op_test_01",
    )
    assert registry.active_lease_count == 1
    registry.assert_persistent_lease_valid(lease)

    # Forged lease fails closed
    forged = PersistentOperationLease(
        lease_id=lease.lease_id,
        session_id=_NORM_SID,
        generation=lease.generation,
        operation_type="settings_write",
        operation_id="op_test_01",
        lease_seal="0" * 64,
    )
    with pytest.raises(StorageAccessDeniedError):
        registry.assert_persistent_lease_valid(forged)
    assert registry.release_persistent_lease(forged) is False

    # Exactly-once idempotent release
    assert registry.release_persistent_lease(lease) is True
    assert registry.release_persistent_lease(lease) is False
    assert registry.active_lease_count == 0
    assert registry.released_lease_count == 1
    with pytest.raises(StorageAccessDeniedError):
        registry.assert_persistent_lease_valid(lease)

    # Active Incognito rejects Normal session persistence & lease acquisition
    act = registry.activate_incognito_session(presented_auth_token=_TOKEN, idempotent=True)
    with pytest.raises(StorageAccessDeniedError):
        registry.assert_persistence_allowed(session_id=_NORM_SID)
    with pytest.raises(StorageAccessDeniedError):
        registry.acquire_persistent_lease(snapshot=snap, operation_type="settings_read")

    # Shutdown rejects persistence & activation
    registry.end_incognito_session_checked(act.context.session_id)
    registry.begin_shutdown()
    with pytest.raises(StorageAccessDeniedError):
        registry.assert_persistence_allowed(session_id=_NORM_SID)
    with pytest.raises(StorageAccessDeniedError):
        registry.acquire_persistent_lease(snapshot=snap, operation_type="settings_read")
    with pytest.raises(StorageAccessDeniedError):
        registry.activate_incognito_session(presented_auth_token=_TOKEN, idempotent=True)
