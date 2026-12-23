"""
Stage 6.4.2 final shutdown lifecycle verification tests.
Uses deterministic asyncio.Event barriers and spy timelines (no arbitrary sleep races)
to prove shutdown ordering, task draining before DbWorker close, bounded timeout fallback,
and zero stale persistence or orphaned tasks.
"""

from __future__ import annotations

import asyncio
import base64
import struct
from collections.abc import AsyncIterator, Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.mock_provider import MockAIProvider
from app.ai.schemas import (
    ChatGenerationRequest,
    ChatGenerationResponse,
    MemoryExtractionPromptInput,
    StreamDeltaEvent,
    StreamEvent,
)
from app.core.config import AppSettings
from app.main import create_app
from app.memory.extractor import (
    ExtractionTriggerRequest,
    MemoryExtractionOrchestrator,
)
from app.memory.normalizer import build_normalized_keywords
from app.memory.retriever import MemoryRetriever, RetrievalRequest, RetrievalResult, ScoringConfig
from app.storage.incognito import SessionModeSnapshot
from app.storage.repository import StorageRepository
from app.voice.schemas import (
    VoiceCatalogResponse,
    VoiceLanguage,
    VoiceSynthesizeRequest,
    VoiceSynthesizeResponse,
    VoiceTranscribeResponse,
)
from fastapi import FastAPI

_TOKEN = "s" * 64
_APPROVAL_SECRET = "t" * 64
_NORM_SID = "main_shutdown_audit_01"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}
_NORM_HDR = {**_AUTH, "X-Saarthi-Session-Id": _NORM_SID}


def _make_valid_wav_b64(duration_ms: int = 200) -> str:
    num_samples = (16_000 * duration_ms) // 1000
    pcm = b"\x00\x00" * num_samples
    data_size = len(pcm)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        16_000,
        32_000,
        2,
        16,
        b"data",
        data_size,
    )
    return base64.b64encode(header + pcm).decode("ascii")


def _wrap_db_close_spy(app: FastAPI, timeline: list[str]) -> None:
    worker = app.state.db_worker
    orig_close = worker.close

    async def _spy_close(timeout_seconds: float = 5.0) -> None:
        timeline.append("db_close_enter")
        await orig_close(timeout_seconds=timeout_seconds)
        timeline.append("db_close_exit")

    worker.close = _spy_close


async def _seed_memory_async(app: FastAPI, *, content: str) -> str:
    repo: StorageRepository = app.state.storage_repo
    rec = await repo.insert_memory(
        category="preference",
        content=content,
        keywords_normalized=build_normalized_keywords(content, ["editor", "theme", "sqlite"]),
        entities=["sqlite"],
        is_pinned=False,
        confidence=0.95,
        sensitivity="normal",
    )
    return str(rec.id)


def _build_app(
    tmp_path: Path,
    *,
    provider: Any | None = None,
    stt_override: Any | None = None,
    tts_override: Any | None = None,
    drain_timeout_seconds: float = 2.0,
) -> FastAPI:
    app = create_app(
        settings=AppSettings(ai_provider="mock", data_dir=str(tmp_path)),
        provider_override=provider
        if provider is not None
        else MockAIProvider(chunk_delay_seconds=0),
        stt_override=stt_override,
        tts_override=tts_override,
        auth_token_override=_TOKEN,
        approval_secret_override=_APPROVAL_SECRET,
    )
    app.state.shutdown_drain_timeout_seconds = drain_timeout_seconds
    return app


def test_shutdown_drains_retrieval_blocked_normal_request_before_db_close(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        timeline: list[str] = []
        app = _build_app(tmp_path)
        _wrap_db_close_spy(app, timeline)

        async with app.router.lifespan_context(app):
            mem_id = await _seed_memory_async(
                app, content="Prefers SQLite WAL checkpoints cleanly."
            )
            base_retriever: MemoryRetriever = app.state.memory_retriever
            entered_retrieval = asyncio.Event()

            class _SpyBarrierRetriever(MemoryRetriever):
                async def retrieve(
                    self,
                    request: RetrievalRequest,
                    *,
                    scoring_config: ScoringConfig | None = None,
                    now_utc: datetime | None = None,
                ) -> RetrievalResult:
                    timeline.append("retrieval_enter")
                    entered_retrieval.set()
                    cancel_ev = app.state.active_requests[request.request_id]
                    # Deterministically wait until shutdown signals cooperative cancellation
                    await cancel_ev.wait()
                    try:
                        return await base_retriever.retrieve(
                            request,
                            scoring_config=scoring_config,
                            now_utc=now_utc,
                        )
                    finally:
                        timeline.append("retrieval_exit")

            app.state.memory_retriever = _SpyBarrierRetriever(
                app.state.storage_repo,
                incognito_registry=app.state.incognito_registry,
                memory_service=app.state.memory_service,
            )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                chat_task = asyncio.create_task(
                    client.post(
                        "/api/v1/chat",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_shutdown_retr",
                            "message": "Tell me my SQLite preference",
                            "use_memory": True,
                        },
                    )
                )
                await asyncio.wait_for(entered_retrieval.wait(), timeout=2.0)

                timeline.append("shutdown_request_sent")
                shut_resp = await client.post("/api/v1/system/shutdown", headers=_AUTH)
                assert shut_resp.status_code == 200
                assert shut_resp.json() == {"status": "shutting_down"}

                chat_resp = await asyncio.wait_for(chat_task, timeout=2.0)
                assert chat_resp.status_code == 499
                assert chat_resp.json()["detail"]["code"] == "REQUEST_CANCELLED"

                # Post-shutdown requests fail closed immediately
                rejected = await client.post(
                    "/api/v1/chat",
                    headers=_NORM_HDR,
                    json={"request_id": "req_after_shut", "message": "Hi"},
                )
                assert rejected.status_code == 503

                assert app.state.active_operations.active_count == 0
                assert len(app.state.active_requests) == 0
                assert app.state.incognito_registry.active_request_count == 0
                assert app.state.db_worker.status().is_open is False

                # Exact spy order proof: retrieval exited BEFORE db_close_enter
                assert timeline.index("retrieval_exit") < timeline.index("db_close_enter")
                _ = mem_id

    asyncio.run(_run())


def test_shutdown_drains_admitted_provider_and_prevents_stale_persistence(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        timeline: list[str] = []
        provider_entered = asyncio.Event()

        class _FinishOnCancelProvider(MockAIProvider):
            """
            Simulates a provider that already finished generating just as shutdown hits
            (before observing cancel_event), proving stale extraction & recall stay blocked.
            """

            async def generate(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> ChatGenerationResponse:
                timeline.append("provider_enter")
                provider_entered.set()
                assert cancel_event is not None
                await cancel_event.wait()
                try:
                    return ChatGenerationResponse(
                        request_id=request.request_id,
                        content="Completed just as shutdown began.",
                        provider="mock",
                        model="mock-saarthi-v1",
                    )
                finally:
                    timeline.append("provider_exit")

        app = _build_app(tmp_path, provider=_FinishOnCancelProvider())
        _wrap_db_close_spy(app, timeline)

        async with app.router.lifespan_context(app):
            mem_id = await _seed_memory_async(app, content="Prefers clean SQLite backups.")
            before = await app.state.storage_repo.get_memory(mem_id)
            assert before is not None

            recall_calls: list[list[str]] = []
            base_retriever: MemoryRetriever = app.state.memory_retriever
            orig_record_recall = base_retriever.record_recall

            async def _spy_record_recall(
                memory_ids: Sequence[str], *, snapshot: SessionModeSnapshot
            ) -> int:
                recall_calls.append(list(memory_ids))
                return await orig_record_recall(memory_ids, snapshot=snapshot)

            base_retriever.record_recall = _spy_record_recall  # type: ignore[method-assign]

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                chat_task = asyncio.create_task(
                    client.post(
                        "/api/v1/chat",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_admit_race",
                            "message": "My SQLite preference?",
                            "use_memory": True,
                        },
                    )
                )
                await asyncio.wait_for(provider_entered.wait(), timeout=2.0)

                timeline.append("shutdown_start")
                shut_resp = await client.post("/api/v1/system/shutdown", headers=_AUTH)
                assert shut_resp.status_code == 200

                chat_resp = await asyncio.wait_for(chat_task, timeout=2.0)
                assert chat_resp.status_code == 200

                assert recall_calls == []
                assert len(app.state.recall_tasks) == 0
                assert app.state.memory_extractor.proposal_store.__len__() == 0
                assert app.state.active_operations.active_count == 0
                assert len(app.state.active_requests) == 0
                assert timeline.index("provider_exit") < timeline.index("db_close_enter")

    asyncio.run(_run())


def test_shutdown_drains_active_stream_and_recall_tasks_before_db_close(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        timeline: list[str] = []
        chunk1_emitted = asyncio.Event()
        recall_entered = asyncio.Event()

        class _SlowStreamProvider(MockAIProvider):
            async def stream(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> AsyncIterator[StreamEvent]:
                timeline.append("stream_enter")
                try:
                    yield StreamDeltaEvent(request_id=request.request_id, delta="Chunk1 ")
                    chunk1_emitted.set()
                    assert cancel_event is not None
                    await cancel_event.wait()
                    assert dispatch_guard is not None and not dispatch_guard()
                    raise AIProviderError(
                        code=AIErrorCode.REQUEST_CANCELLED,
                        safe_message="Stream cancelled on shutdown.",
                        http_status=499,
                        retryable=False,
                    )
                finally:
                    timeline.append("stream_exit")

        app = _build_app(tmp_path, provider=_SlowStreamProvider())
        _wrap_db_close_spy(app, timeline)

        async with app.router.lifespan_context(app):
            # Also queue an active recall bookkeeping task on app.state.recall_tasks
            async def _pending_recall() -> int:
                timeline.append("recall_task_enter")
                recall_entered.set()
                try:
                    await asyncio.Event().wait()
                    return 0
                except asyncio.CancelledError:
                    timeline.append("recall_task_cancelled")
                    raise

            rtask = asyncio.create_task(_pending_recall())
            app.state.recall_tasks.add(rtask)
            await asyncio.wait_for(recall_entered.wait(), timeout=2.0)

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                stream_task = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers=_NORM_HDR,
                        json={"request_id": "req_shut_stream", "message": "Stream"},
                    )
                )
                await asyncio.wait_for(chunk1_emitted.wait(), timeout=2.0)

                shut_resp = await client.post("/api/v1/system/shutdown", headers=_AUTH)
                assert shut_resp.status_code == 200

                stream_resp = await asyncio.wait_for(stream_task, timeout=2.0)
                assert "REQUEST_CANCELLED" in stream_resp.text

                assert timeline.index("stream_exit") < timeline.index("db_close_enter")
                assert timeline.index("recall_task_cancelled") < timeline.index("db_close_enter")
                assert len(app.state.recall_tasks) == 0
                assert app.state.active_operations.active_count == 0
                assert len(app.state.active_requests) == 0
                assert app.state.incognito_registry.active_request_count == 0

    asyncio.run(_run())


def test_shutdown_drains_pending_extraction_before_db_close(tmp_path: Path) -> None:
    async def _run() -> None:
        timeline: list[str] = []
        extraction_entered = asyncio.Event()

        class _ExtractionBarrierProvider(MockAIProvider):
            async def extract_memories(
                self,
                request: MemoryExtractionPromptInput,
                cancel_event: asyncio.Event | None = None,
            ) -> str:
                timeline.append("extraction_enter")
                extraction_entered.set()
                try:
                    await asyncio.Event().wait()
                    return '{"candidates": []}'
                except asyncio.CancelledError:
                    timeline.append("extraction_cancelled")
                    raise

        app = _build_app(tmp_path, provider=_ExtractionBarrierProvider())
        _wrap_db_close_spy(app, timeline)

        async with app.router.lifespan_context(app):
            extractor: MemoryExtractionOrchestrator = app.state.memory_extractor
            task = extractor.schedule_turn_extraction(
                ExtractionTriggerRequest(
                    turn_id="turn_shut_extract",
                    user_message="I love using TypeScript and SQLite WAL for desktop apps.",
                    assistant_reply="Noted.",
                    turn_completed=True,
                ),
                session_id=_NORM_SID,
            )
            assert task is not None
            await asyncio.wait_for(extraction_entered.wait(), timeout=2.0)

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                shut_resp = await client.post("/api/v1/system/shutdown", headers=_AUTH)
                assert shut_resp.status_code == 200

            assert task.done()
            assert timeline.index("extraction_cancelled") < timeline.index("db_close_enter")
            assert len(extractor._active_tasks) == 0
            assert len(extractor.proposal_store) == 0

    asyncio.run(_run())


def test_shutdown_drains_active_voice_stt_and_tts_before_db_close(tmp_path: Path) -> None:
    async def _run() -> None:
        timeline: list[str] = []
        stt_entered = asyncio.Event()
        tts_entered = asyncio.Event()

        class _SpySTT:
            @property
            def provider_id(self) -> str:
                return "spy-stt"

            async def transcribe(
                self,
                wav_bytes: bytes,
                *,
                session_id: str,
                duration_ms: int,
                language: VoiceLanguage = "auto",
                cancel_event: asyncio.Event | None = None,
            ) -> VoiceTranscribeResponse:
                timeline.append("voice_stt_enter")
                stt_entered.set()
                assert cancel_event is not None
                await cancel_event.wait()
                timeline.append("voice_stt_exit")
                raise AIProviderError(
                    code=AIErrorCode.REQUEST_CANCELLED,
                    safe_message="STT cancelled.",
                    http_status=499,
                    retryable=False,
                )

        class _SpyTTS:
            @property
            def provider_id(self) -> str:
                return "spy-tts"

            def list_voices(self) -> VoiceCatalogResponse:
                return VoiceCatalogResponse(provider="spy-tts", voices=[], hindi_available=False)

            async def synthesize(
                self,
                request: VoiceSynthesizeRequest,
                *,
                cancel_event: asyncio.Event | None = None,
            ) -> VoiceSynthesizeResponse:
                timeline.append("voice_tts_enter")
                tts_entered.set()
                assert cancel_event is not None
                await cancel_event.wait()
                timeline.append("voice_tts_exit")
                raise AIProviderError(
                    code=AIErrorCode.REQUEST_CANCELLED,
                    safe_message="TTS cancelled.",
                    http_status=499,
                    retryable=False,
                )

        app = _build_app(tmp_path, stt_override=_SpySTT(), tts_override=_SpyTTS())
        _wrap_db_close_spy(app, timeline)

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                stt_task = asyncio.create_task(
                    client.post(
                        "/api/v1/voice/transcribe",
                        headers=_AUTH,
                        json={
                            "session_id": "voice_sess_01",
                            "audio_base64": _make_valid_wav_b64(200),
                            "duration_ms": 200,
                            "language": "en",
                        },
                    )
                )
                tts_task = asyncio.create_task(
                    client.post(
                        "/api/v1/voice/synthesize",
                        headers=_AUTH,
                        json={"session_id": "voice_sess_01", "text": "Hello Saarthi"},
                    )
                )
                await asyncio.wait_for(
                    asyncio.gather(stt_entered.wait(), tts_entered.wait()), timeout=2.0
                )

                shut_resp = await client.post("/api/v1/system/shutdown", headers=_AUTH)
                assert shut_resp.status_code == 200

                stt_resp, tts_resp = await asyncio.wait_for(
                    asyncio.gather(stt_task, tts_task), timeout=2.0
                )
                assert stt_resp.status_code == 499
                assert tts_resp.status_code == 499

                assert timeline.index("voice_stt_exit") < timeline.index("db_close_enter")
                assert timeline.index("voice_tts_exit") < timeline.index("db_close_enter")
                assert len(app.state.active_voice_sessions) == 0
                assert app.state.active_operations.active_count == 0

    asyncio.run(_run())


def test_shutdown_bounded_timeout_fallback_on_stuck_provider_with_zero_persistence(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        timeline: list[str] = []
        provider_stuck = asyncio.Event()
        release_stuck = asyncio.Event()
        post_release_done = asyncio.Event()

        class _UninterruptibleStuckProvider(MockAIProvider):
            """Ignores cancel_event AND catches CancelledError briefly to exercise drain timeout."""

            async def generate(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> ChatGenerationResponse:
                timeline.append("stuck_provider_enter")
                provider_stuck.set()
                while not release_stuck.is_set():
                    try:
                        await release_stuck.wait()
                    except asyncio.CancelledError:
                        # Intentionally swallow once until external release to force drain timeout
                        if release_stuck.is_set():
                            break
                post_release_done.set()
                timeline.append("stuck_provider_unblocked")
                return ChatGenerationResponse(
                    request_id=request.request_id,
                    content="Late response after timeout.",
                    provider="mock",
                    model="mock-saarthi-v1",
                )

        app = _build_app(
            tmp_path,
            provider=_UninterruptibleStuckProvider(),
            drain_timeout_seconds=0.05,
        )
        _wrap_db_close_spy(app, timeline)

        async with app.router.lifespan_context(app):
            mem_id = await _seed_memory_async(app, content="Prefers fast bounded shutdown.")
            baseline_tasks = {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                stuck_task = asyncio.create_task(
                    client.post(
                        "/api/v1/chat",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_stuck_prov",
                            "message": "Read my SQLite memory",
                            "use_memory": True,
                        },
                    )
                )
                await asyncio.wait_for(provider_stuck.wait(), timeout=2.0)

                # Shutdown MUST NOT hang despite stuck provider
                shut_resp = await asyncio.wait_for(
                    client.post("/api/v1/system/shutdown", headers=_AUTH),
                    timeout=1.5,
                )
                assert shut_resp.status_code == 200
                assert "db_close_exit" in timeline
                assert app.state.db_worker.status().is_open is False
                assert app.state.active_operations.active_count == 0
                assert len(app.state.active_requests) == 0
                assert app.state.incognito_registry.active_request_count == 0

                # Release stuck provider: zero stale persistence & clean unwind
                release_stuck.set()
                late_resp = await asyncio.wait_for(stuck_task, timeout=2.0)
                assert late_resp.status_code == 200
                assert post_release_done.is_set()
                assert len(app.state.recall_tasks) == 0
                assert len(app.state.memory_extractor._active_tasks) == 0

            remaining = {
                t
                for t in asyncio.all_tasks()
                if t is not asyncio.current_task() and t not in baseline_tasks and not t.done()
            }
            assert remaining == set()
            _ = mem_id

    asyncio.run(_run())


def test_shutdown_idempotent_on_repeated_calls_and_lifespan_leaves_zero_orphaned_tasks(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        handler_calls = 0
        app = _build_app(tmp_path)

        def _handler() -> None:
            nonlocal handler_calls
            handler_calls += 1

        app.state.shutdown_handler = _handler
        timeline: list[str] = []
        _wrap_db_close_spy(app, timeline)

        baseline_tasks = {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                r1, r2 = await asyncio.gather(
                    client.post("/api/v1/system/shutdown", headers=_AUTH),
                    client.post("/api/v1/system/shutdown", headers=_AUTH),
                )
                r3 = await client.post("/api/v1/system/shutdown", headers=_AUTH)
                assert r1.status_code == 200
                assert r2.status_code == 200
                assert r3.status_code == 200
                assert handler_calls == 1
                assert timeline.count("db_close_enter") == 1

        # Lifespan exit after shutdown must stay idempotent
        assert timeline.count("db_close_enter") == 1
        assert app.state.active_operations.active_count == 0
        assert len(app.state.active_requests) == 0
        assert len(app.state.active_voice_sessions) == 0
        assert len(app.state.recall_tasks) == 0
        assert app.state.incognito_registry.active_request_count == 0

        leftover = {
            t
            for t in asyncio.all_tasks()
            if t is not asyncio.current_task() and t not in baseline_tasks and not t.done()
        }
        assert leftover == set()

    asyncio.run(_run())
