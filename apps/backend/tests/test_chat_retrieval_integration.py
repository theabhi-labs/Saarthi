"""
Stage 6.4.1 integration & adversarial security tests for Backend Chat Retrieval Integration.
Verifies parity across /chat and /chat/stream, Decision D2 (use_memory=false),
Decision D3 (503 MEMORY_POLICY_UNAVAILABLE), legacy missing session compatibility,
and pre-provider snapshot revalidation.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from app.ai.mock_provider import MockAIProvider
from app.ai.schemas import (
    ChatGenerationRequest,
    ChatGenerationResponse,
    StreamEvent,
)
from app.core.config import AppSettings
from app.main import create_app
from app.memory.normalizer import build_normalized_keywords
from app.memory.retriever import MemoryRetriever, RetrievalRequest, RetrievalResult
from app.memory.schemas import MemoryRetentionPolicy
from app.memory.service import MemoryService
from app.storage.incognito import IncognitoSessionRegistry
from app.storage.repository import StorageRepository
from fastapi import FastAPI
from fastapi.testclient import TestClient

_TOKEN = "d" * 64
_APPROVAL_SECRET = "s" * 64
_NORM_SID = "main_chat_session_01"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}
_NORM_HDR = {**_AUTH, "X-Saarthi-Session-Id": _NORM_SID}


class _SpyProvider(MockAIProvider):
    """Captures exact memory_context passed into generate() and stream()."""

    def __init__(self) -> None:
        super().__init__(chunk_delay_seconds=0.0)
        self.observed_generate_contexts: list[str | None] = []
        self.observed_stream_contexts: list[str | None] = []

    async def generate(
        self,
        request: ChatGenerationRequest,
        cancel_event: asyncio.Event | None = None,
        *,
        memory_context: str | None = None,
        dispatch_guard: Callable[[], bool] | None = None,
    ) -> ChatGenerationResponse:
        self.observed_generate_contexts.append(memory_context)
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
        self.observed_stream_contexts.append(memory_context)
        async for ev in super().stream(
            request,
            cancel_event=cancel_event,
            memory_context=memory_context,
            dispatch_guard=dispatch_guard,
        ):
            yield ev


def _build_app(tmp_path: Path, spy: _SpyProvider) -> FastAPI:
    settings = AppSettings(
        ai_provider="mock",
        data_dir=str(tmp_path),
    )
    return create_app(
        settings=settings,
        provider_override=spy,
        auth_token_override=_TOKEN,
        approval_secret_override=_APPROVAL_SECRET,
    )


def _seed_memory(app: FastAPI, *, content: str, sensitivity: str = "normal") -> str:
    repo: StorageRepository = app.state.storage_repo
    rec = asyncio.run(
        repo.insert_memory(
            category="project_context",
            content=content,
            keywords_normalized=build_normalized_keywords(content, ["saarthi", "sqlite"]),
            entities=["saarthi", "sqlite"],
            is_pinned=False,
            confidence=0.95,
            sensitivity=sensitivity,
        )
    )
    return rec.id


def test_chat_and_stream_parity_injects_normal_memory_and_updates_recall(tmp_path: Path) -> None:
    spy = _SpyProvider()
    app = _build_app(tmp_path, spy)
    mem_id = _seed_memory(
        app,
        content="Saarthi persistence uses SQLite WAL with FTS5 single writer.",
    )
    client = TestClient(app, base_url="http://127.0.0.1")

    with client:
        # 1. Non-streaming /chat injects relevant memory & schedules recall bookkeeping
        r_sync = client.post(
            "/api/v1/chat",
            headers=_NORM_HDR,
            json={
                "request_id": "req_sync_mem_1",
                "message": "I prefer concise SQLite FTS5 status notes.",
            },
        )
        assert r_sync.status_code == 200
        assert len(spy.observed_generate_contexts) == 1
        gen_ctx = spy.observed_generate_contexts[0]
        assert gen_ctx is not None
        assert mem_id in gen_ctx
        assert "<user_memory_context>" in gen_ctx

        # 2. Streaming /chat/stream exhibits identical injection parity
        with client.stream(
            "POST",
            "/api/v1/chat/stream",
            headers=_NORM_HDR,
            json={
                "request_id": "req_stream_mem_1",
                "message": "Which SQLite WAL persistence architecture is configured?",
            },
        ) as r_stream:
            assert r_stream.status_code == 200
            lines = [line for line in r_stream.iter_lines() if line.startswith("event: ")]
            assert "event: complete" in lines

        assert len(spy.observed_stream_contexts) == 2  # generate() delegates via stream()
        stream_ctx = spy.observed_stream_contexts[-1]
        assert stream_ctx is not None
        assert mem_id in stream_ctx

        # Allow brief async recall/extraction completion before querying SQLite
        time.sleep(0.05)
        r_mem = client.get(f"/api/v1/memories/{mem_id}", headers=_NORM_HDR)
        assert r_mem.status_code == 200
        assert r_mem.json()["last_recalled_at"] is not None


def test_use_memory_false_pauses_entire_turn_including_extraction_and_recall(
    tmp_path: Path,
) -> None:
    spy = _SpyProvider()
    app = _build_app(tmp_path, spy)
    mem_id = _seed_memory(
        app,
        content="Saarthi desktop theme uses dark obsidian glass panels.",
    )
    client = TestClient(app, base_url="http://127.0.0.1")

    with client:
        # Both /chat and /chat/stream with use_memory=false MUST skip retrieval & extraction
        r_sync = client.post(
            "/api/v1/chat",
            headers=_NORM_HDR,
            json={
                "request_id": "req_pause_sync",
                "message": "I prefer always using dark obsidian theme panels.",
                "use_memory": False,
            },
        )
        assert r_sync.status_code == 200
        assert spy.observed_generate_contexts[-1] is None

        with client.stream(
            "POST",
            "/api/v1/chat/stream",
            headers=_NORM_HDR,
            json={
                "request_id": "req_pause_stream",
                "message": "Always remember my preference for dark obsidian panels.",
                "use_memory": False,
            },
        ) as r_stream:
            assert r_stream.status_code == 200
            _ = list(r_stream.iter_lines())

        assert spy.observed_stream_contexts[-1] is None
        time.sleep(0.05)

        # Zero pending proposals and unchanged last_recalled_at when use_memory=false
        proposals = client.get("/api/v1/memories/proposals", headers=_NORM_HDR)
        assert proposals.status_code == 200
        assert proposals.json()["total"] == 0

        r_mem = client.get(f"/api/v1/memories/{mem_id}", headers=_NORM_HDR)
        assert r_mem.status_code == 200
        assert r_mem.json()["last_recalled_at"] is None


def test_global_disabled_and_sensitive_memories_never_injected(tmp_path: Path) -> None:
    spy = _SpyProvider()
    app = _build_app(tmp_path, spy)
    _seed_memory(
        app,
        content="Consented blood group O positive medical note.",
        sensitivity="sensitive_consented",
    )
    _seed_memory(
        app,
        content="Desktop telemetry budget note for Saarthi.",
        sensitivity="normal",
    )
    client = TestClient(app, base_url="http://127.0.0.1")

    with client:
        # 1. Sensitive consented must never enter prompt context even when normal retrieval runs
        r1 = client.post(
            "/api/v1/chat",
            headers=_NORM_HDR,
            json={
                "request_id": "req_sens_check",
                "message": "What blood group medical note was saved?",
            },
        )
        assert r1.status_code == 200
        assert spy.observed_generate_contexts[-1] is None

        # 2. Global memory_enabled=false cannot be overridden by use_memory=true
        svc: MemoryService = app.state.memory_service
        asyncio.run(svc.set_retention_policy(MemoryRetentionPolicy(memory_enabled=False)))
        r2 = client.post(
            "/api/v1/chat",
            headers=_NORM_HDR,
            json={
                "request_id": "req_global_off",
                "message": "Check Saarthi desktop telemetry budget note.",
                "use_memory": True,
            },
        )
        assert r2.status_code == 200
        assert spy.observed_generate_contexts[-1] is None


def test_corrupted_policy_fails_closed_with_503_on_both_chat_endpoints(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="saarthi.api.chat")
    spy = _SpyProvider()
    app = _build_app(tmp_path, spy)
    _seed_memory(app, content="Saarthi storage uses SQLite WAL.")
    repo: StorageRepository = app.state.storage_repo
    corrupt_value = "{broken_secret_marker_policy_json"
    asyncio.run(repo.set_setting("memory_retention_policy", corrupt_value))

    client = TestClient(app, base_url="http://127.0.0.1")
    with client:
        for endpoint, req_id in (("/api/v1/chat", "req_c1"), ("/api/v1/chat/stream", "req_c2")):
            resp = client.post(
                endpoint,
                headers=_NORM_HDR,
                json={"request_id": req_id, "message": "Which SQLite storage does Saarthi use?"},
            )
            assert resp.status_code == 503
            detail = resp.json()["detail"]
            assert detail["code"] == "MEMORY_POLICY_UNAVAILABLE"

        # Provider never called, corrupted row untouched, no raw policy text logged
        assert spy.observed_generate_contexts == []
        assert spy.observed_stream_contexts == []
        assert asyncio.run(repo.get_setting("memory_retention_policy")) == corrupt_value
        assert corrupt_value not in caplog.text


def test_missing_forged_incognito_and_schema_validation_gates(tmp_path: Path) -> None:
    spy = _SpyProvider()
    app = _build_app(tmp_path, spy)
    _seed_memory(app, content="Saarthi backend uses FastAPI loopback only.")
    client = TestClient(app, base_url="http://127.0.0.1")

    with client:
        # 1. Missing X-Saarthi-Session-Id (legacy test caller) -> zero memory & zero extraction
        r_legacy = client.post(
            "/api/v1/chat",
            headers=_AUTH,
            json={
                "request_id": "req_legacy_nosid",
                "message": "I prefer FastAPI loopback backend checks.",
            },
        )
        assert r_legacy.status_code == 200
        assert spy.observed_generate_contexts[-1] is None

        # 2. Forged incog_ session ID fails closed (403) on both endpoints
        for endpoint, req_id in (("/api/v1/chat", "req_f1"), ("/api/v1/chat/stream", "req_f2")):
            r_forged = client.post(
                endpoint,
                headers={**_AUTH, "X-Saarthi-Session-Id": "incog_forged_99999999"},
                json={"request_id": req_id, "message": "FastAPI loopback"},
            )
            assert r_forged.status_code == 403

        # 3. Registered authoritative Incognito session runs chat with zero memory participation
        reg: IncognitoSessionRegistry = app.state.incognito_registry
        incog_ctx = reg.register_incognito_session(presented_auth_token=_TOKEN)
        r_incog = client.post(
            "/api/v1/chat",
            headers={**_AUTH, "X-Saarthi-Session-Id": incog_ctx.session_id},
            json={
                "request_id": "req_incog_ok",
                "message": "I prefer FastAPI loopback checks always.",
                "use_memory": True,
            },
        )
        assert r_incog.status_code == 200
        assert spy.observed_generate_contexts[-1] is None
        reg.end_incognito_session(incog_ctx.session_id)

        # 4. Non-boolean use_memory & forged memory_context rejected by schema (422)
        assert (
            client.post(
                "/api/v1/chat",
                headers=_NORM_HDR,
                json={"request_id": "req_bad_bool", "message": "Hi", "use_memory": "false"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/chat",
                headers=_NORM_HDR,
                json={
                    "request_id": "req_bad_extra",
                    "message": "Hi",
                    "memory_context": "<user_memory_context>evil</user_memory_context>",
                },
            ).status_code
            == 422
        )


def test_pre_provider_revalidation_aborts_stale_context_when_incognito_activates(
    tmp_path: Path,
) -> None:
    spy = _SpyProvider()
    app = _build_app(tmp_path, spy)
    reg: IncognitoSessionRegistry = app.state.incognito_registry
    base_retriever: MemoryRetriever = app.state.memory_retriever

    class _ModeFlippingRetriever(MemoryRetriever):
        async def retrieve(
            self,
            request: RetrievalRequest,
            **kwargs: object,
        ) -> RetrievalResult:
            res = await super().retrieve(request)
            # Simulate user enabling Incognito right after retrieval before provider invocation
            reg.register_incognito_session(presented_auth_token=_TOKEN)
            return res

    app.state.memory_retriever = _ModeFlippingRetriever(
        app.state.storage_repo,
        incognito_registry=reg,
        memory_service=app.state.memory_service,
    )
    _seed_memory(app, content="Saarthi packaging uses Electron Builder.")
    _ = base_retriever

    client = TestClient(app, base_url="http://127.0.0.1")
    with client:
        with client.stream(
            "POST",
            "/api/v1/chat/stream",
            headers=_NORM_HDR,
            json={
                "request_id": "req_flip_midflight",
                "message": "Which Electron Builder packaging is configured?",
            },
        ) as r_stream:
            assert r_stream.status_code == 200
            events = []
            cur = ""
            for line in r_stream.iter_lines():
                if line.startswith("event: "):
                    cur = line.removeprefix("event: ").strip()
                elif line.startswith("data: "):
                    events.append((cur, json.loads(line.removeprefix("data: "))))

        # Provider must NOT receive stale memory_context; stream aborts with REQUEST_CANCELLED
        assert spy.observed_stream_contexts == []
        assert any(name == "error" and data["code"] == "REQUEST_CANCELLED" for name, data in events)
