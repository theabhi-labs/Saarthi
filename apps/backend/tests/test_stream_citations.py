"""
Phase 6 Stage 6.4.4 comprehensive deterministic tests:
- Streamed SSE `citations` event and non-streaming `/chat` parity
- Opaque DTO & zero internal memory leakage
- Bounded PK freshness revalidation
- Universal `terminal_deliver` lease + atomic `commit_terminal_delivery`
- Races A-G (Incognito, Settings PATCH, mutations, Cancel, Shutdown, Extraction)
- Policy-version invalidation semantics (pre-dispatch vs mid-generation)
- Safeguards 6A (duplicate prevention >200 rows) & 6B (stale proposal rejection)
- Zero leaked leases / extractions / active requests on all termination paths
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable, MutableMapping, Sequence
from pathlib import Path
from typing import Any, cast

import httpx
from app.ai.exceptions import AIErrorCode, AIProviderError
from app.ai.mock_provider import MockAIProvider
from app.ai.schemas import (
    ChatGenerationRequest,
    ChatGenerationResponse,
    MemoryExtractionPromptInput,
    StreamCompleteEvent,
    StreamDeltaEvent,
    StreamErrorEvent,
    StreamEvent,
)
from app.core.config import AppSettings
from app.main import create_app
from app.memory.approval import (
    canonical_create_payload_hash,
    canonical_delete_payload_hash,
    issue_approval_header,
)
from app.memory.exceptions import MemoryAuthorizationError, MemoryConflictError
from app.memory.extractor import (
    ExtractionTriggerRequest,
    MemoryExtractionOrchestrator,
    ProposalApprovalRequest,
)
from app.memory.normalizer import build_normalized_keywords
from app.memory.retriever import MemoryRetriever, RetrievalRequest
from app.memory.schemas import (
    MemoryConsentAuthorization,
    MemoryCreateRequest,
)
from app.memory.service import MemoryService
from app.storage.exceptions import StorageAccessDeniedError
from app.storage.incognito import IncognitoSessionRegistry, PersistentOperationLease
from app.storage.repository import CitationFreshnessRow, StorageRepository
from fastapi import FastAPI

_TOKEN = "c" * 64
_APPROVAL_SECRET = "d" * 64
_NORM_SID = "main_cit_sess_01"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}
_NORM_HDR = {**_AUTH, "X-Saarthi-Session-Id": _NORM_SID}


def _build_app(
    tmp_path: Path,
    *,
    provider: MockAIProvider | None = None,
) -> FastAPI:
    settings = AppSettings(
        ai_provider="mock",
        data_dir=str(tmp_path / "saarthi_data"),
    )
    return create_app(
        settings=settings,
        provider_override=provider if provider is not None else MockAIProvider(),
        auth_token_override=_TOKEN,
        approval_secret_override=_APPROVAL_SECRET,
        allow_testserver_host=True,
    )


async def _seed_memory(
    app: FastAPI,
    *,
    content: str,
    category: str = "preference",
    is_pinned: bool = False,
    sensitivity: str = "normal",
    expires_at: str | None = None,
    memory_id: str | None = None,
) -> str:
    repo: StorageRepository = app.state.storage_repo
    rec = await repo.insert_memory(
        memory_id=memory_id,
        category=category,
        content=content,
        keywords_normalized=build_normalized_keywords(content),
        is_pinned=is_pinned,
        sensitivity=sensitivity,
        approval_source="user_confirmed",
        expires_at=expires_at,
    )
    return rec.id


def _parse_sse_events(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for raw_frame in raw_body.strip().split("\n\n"):
        if not raw_frame.strip():
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in raw_frame.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def _assert_no_internal_leakage(serialized: str, sensitive_strings: list[str]) -> None:
    forbidden_keys = (
        '"memory_id"',
        '"snippet"',
        '"score"',
        '"sensitivity"',
        '"registry_seal"',
        '"lease_seal"',
        '"snapshot_seal"',
        _TOKEN,
        _APPROVAL_SECRET,
    )
    for fk in forbidden_keys:
        assert fk not in serialized
    for secret in sensitive_strings:
        assert secret not in serialized


def test_stream_and_sync_citations_ordering_sanitization_and_eligibility(tmp_path: Path) -> None:
    async def _run() -> None:
        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            pinned_text = "Always configure Python FastAPI SQLite WAL queries concisely."
            normal_text = "User prefers SQLite WAL configuration benchmarks in Python."
            sens_text = "Sensitive user medical allergy context withheld from chat."
            await _seed_memory(app, content=pinned_text, is_pinned=True, category="preference")
            await _seed_memory(
                app,
                content=normal_text,
                is_pinned=False,
                category="project_context",
            )
            await _seed_memory(
                app,
                content=sens_text,
                is_pinned=True,
                sensitivity="sensitive_consented",
                category="personal_context",
            )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                # 1. SSE /chat/stream emits delta -> citations -> complete
                sse_res = await client.post(
                    "/api/v1/chat/stream",
                    headers=_NORM_HDR,
                    json={
                        "request_id": "req_cit_sse_01",
                        "message": "Help me with Python FastAPI SQLite WAL benchmarks.",
                        "use_memory": True,
                    },
                )
                assert sse_res.status_code == 200
                _assert_no_internal_leakage(sse_res.text, [pinned_text, normal_text, sens_text])
                frames = _parse_sse_events(sse_res.text)
                names = [name for name, _ in frames]
                assert names.count("citations") == 1
                assert names.count("complete") == 1
                cit_idx = names.index("citations")
                assert cit_idx > 0
                assert names.index("complete") == cit_idx + 1
                assert all(n == "delta" for n in names[:cit_idx])

                cit_evt = frames[cit_idx][1]
                assert cit_evt["event_type"] == "citations"
                assert cit_evt["request_id"] == "req_cit_sse_01"
                assert cit_evt["schema_version"] == 1
                assert cit_evt["attribution_mode"] == "context_provided"
                assert 1 <= len(cit_evt["citations"]) <= 5
                for idx, item in enumerate(cit_evt["citations"]):
                    assert set(item.keys()) == {
                        "schema_version",
                        "citation_id",
                        "order_index",
                        "category",
                        "label",
                        "updated_at",
                        "pinned",
                    }
                    assert item["schema_version"] == 1
                    assert item["order_index"] == idx
                    assert str(item["citation_id"]).startswith(f"cit_{idx}_")
                assert any(item["pinned"] is True for item in cit_evt["citations"])

                # 2. Non-streaming /chat returns identical sanitized structure
                sync_res = await client.post(
                    "/api/v1/chat",
                    headers=_NORM_HDR,
                    json={
                        "request_id": "req_cit_sync_01",
                        "message": "Help me with Python FastAPI SQLite WAL benchmarks.",
                        "use_memory": True,
                    },
                )
                assert sync_res.status_code == 200
                _assert_no_internal_leakage(sync_res.text, [pinned_text, normal_text, sens_text])
                sync_body = sync_res.json()
                assert sync_body["attribution_mode"] == "context_provided"
                assert len(sync_body["citations"]) == len(cit_evt["citations"])
                assert [c["pinned"] for c in sync_body["citations"]] == [
                    c["pinned"] for c in cit_evt["citations"]
                ]
                assert [c["category"] for c in sync_body["citations"]] == [
                    c["category"] for c in cit_evt["citations"]
                ]

                # 3. use_memory=false -> zero citations SSE frame & empty sync list
                paused_sse = await client.post(
                    "/api/v1/chat/stream",
                    headers=_NORM_HDR,
                    json={
                        "request_id": "req_cit_paused",
                        "message": "Help me with Python FastAPI SQLite WAL benchmarks.",
                        "use_memory": False,
                    },
                )
                assert paused_sse.status_code == 200
                paused_names = [n for n, _ in _parse_sse_events(paused_sse.text)]
                assert "citations" not in paused_names
                assert "complete" in paused_names

                paused_sync = await client.post(
                    "/api/v1/chat",
                    headers=_NORM_HDR,
                    json={
                        "request_id": "req_cit_paused_sync",
                        "message": "Help me with Python FastAPI SQLite WAL benchmarks.",
                        "use_memory": False,
                    },
                )
                assert paused_sync.status_code == 200
                assert paused_sync.json()["citations"] == []
                assert paused_sync.json()["attribution_mode"] is None

                # 4. Unrelated small-talk -> 0 citations
                unrel_sse = await client.post(
                    "/api/v1/chat/stream",
                    headers=_NORM_HDR,
                    json={
                        "request_id": "req_cit_unrel",
                        "message": "Hey, good morning!",
                        "use_memory": True,
                    },
                )
                assert "citations" not in [n for n, _ in _parse_sse_events(unrel_sse.text)]

            reg: IncognitoSessionRegistry = app.state.incognito_registry
            assert reg.active_lease_count == 0
            assert reg.active_request_count == 0

    asyncio.run(_run())


def test_empty_response_and_error_stream_emit_zero_citations(tmp_path: Path) -> None:
    async def _run() -> None:
        class _EdgeProvider(MockAIProvider):
            async def generate(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> ChatGenerationResponse:
                return ChatGenerationResponse(
                    request_id=request.request_id,
                    content="   ",
                    provider="mock",
                    model="mock-v1",
                )

            async def stream(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> AsyncIterator[StreamEvent]:
                if request.request_id == "req_empty_sse":
                    yield StreamDeltaEvent(request_id=request.request_id, delta="   ")
                    yield StreamCompleteEvent(
                        request_id=request.request_id, provider="mock", model="mock-v1"
                    )
                    return
                yield StreamDeltaEvent(request_id=request.request_id, delta="Partial ")
                yield StreamErrorEvent(
                    request_id=request.request_id,
                    code=AIErrorCode.PROVIDER_UNAVAILABLE,
                    message="Simulated stream error.",
                    retryable=True,
                )

        app = _build_app(tmp_path, provider=_EdgeProvider())
        async with app.router.lifespan_context(app):
            await _seed_memory(
                app, content="User prefers Python async test harnesses.", is_pinned=True
            )
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                empty_sync = await client.post(
                    "/api/v1/chat",
                    headers=_NORM_HDR,
                    json={"request_id": "req_empty_sync", "message": "Python async harnesses"},
                )
                assert empty_sync.status_code == 200
                assert empty_sync.json()["citations"] == []
                assert empty_sync.json()["attribution_mode"] is None

                empty_sse = await client.post(
                    "/api/v1/chat/stream",
                    headers=_NORM_HDR,
                    json={"request_id": "req_empty_sse", "message": "Python async harnesses"},
                )
                names_empty = [n for n, _ in _parse_sse_events(empty_sse.text)]
                assert "citations" not in names_empty
                assert "complete" in names_empty

                err_sse = await client.post(
                    "/api/v1/chat/stream",
                    headers=_NORM_HDR,
                    json={"request_id": "req_err_sse", "message": "Python async harnesses"},
                )
                names_err = [n for n, _ in _parse_sse_events(err_sse.text)]
                assert "citations" not in names_err
                assert "error" in names_err

    asyncio.run(_run())


def test_race_a_incognito_vs_citation_revalidation_and_terminal_drain(tmp_path: Path) -> None:
    async def _run() -> None:
        # Subcase A1: Incognito starts WHILE citations are revalidating -> lease waits/fails OR
        # Case A1a: Incognito already pending before acquire -> no citations, no complete.
        # Case A1b: Incognito begins WHILE revalidate_citations is paused inside DbWorker ->
        #           since commit happens AFTER revalidate, Incognito waits until lease exits,
        #           so here let's pause inside stream BEFORE terminal commit & prove Incognito wins,
        #           AND pause inside revalidate_citations AFTER acquire & prove Incognito drains
        #           terminally committed response before completing!
        reval_entered = asyncio.Event()
        reval_release = asyncio.Event()
        delta_emitted = asyncio.Event()
        finish_stream = asyncio.Event()

        class _BarrierStreamProvider(MockAIProvider):
            async def stream(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> AsyncIterator[StreamEvent]:
                yield StreamDeltaEvent(request_id=request.request_id, delta="Working ")
                delta_emitted.set()
                if request.request_id == "req_race_a_precommit":
                    assert cancel_event is not None
                    await cancel_event.wait()
                    raise AIProviderError(
                        code=AIErrorCode.REQUEST_CANCELLED,
                        safe_message="Cancelled by Incognito activation.",
                        http_status=499,
                        retryable=False,
                    )
                await finish_stream.wait()
                yield StreamCompleteEvent(
                    request_id=request.request_id, provider="mock", model="mock-v1"
                )

        app = _build_app(tmp_path, provider=_BarrierStreamProvider())
        async with app.router.lifespan_context(app):
            await _seed_memory(
                app, content="User configures SQLite citations strictly.", is_pinned=True
            )
            repo: StorageRepository = app.state.storage_repo
            orig_reval = repo.revalidate_citations
            timeline: list[str] = []

            async def _paused_reval(
                candidate_items: Any, *, lease: Any
            ) -> dict[str, CitationFreshnessRow]:
                timeline.append("revalidate_enter")
                reval_entered.set()
                await reval_release.wait()
                res = await orig_reval(candidate_items, lease=lease)
                timeline.append("revalidate_exit")
                return res

            repo.revalidate_citations = _paused_reval  # type: ignore[method-assign]

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                # Case A1: Incognito cancels Normal stream BEFORE terminal commit -> 0 citations
                t1 = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_race_a_precommit",
                            "message": "SQLite citations rules",
                        },
                    )
                )
                await asyncio.wait_for(delta_emitted.wait(), timeout=2.0)
                incog_resp1 = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert incog_resp1.status_code in (200, 201)
                incog_id1 = incog_resp1.json()["session_id"]

                res1 = await asyncio.wait_for(t1, timeout=2.0)
                ev1 = [n for n, _ in _parse_sse_events(res1.text)]
                assert "citations" not in ev1
                assert "complete" not in ev1
                assert "error" in ev1

                await client.delete(f"/api/v1/incognito-sessions/{incog_id1}", headers=_AUTH)
                delta_emitted.clear()

                # Case A2: terminal_deliver lease already holds while revalidating
                # -> Incognito waits deterministically before finalizing
                t2 = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_race_a_drain",
                            "message": "SQLite citations rules",
                        },
                    )
                )
                await asyncio.wait_for(delta_emitted.wait(), timeout=2.0)
                finish_stream.set()
                await asyncio.wait_for(reval_entered.wait(), timeout=2.0)

                incog_task2 = asyncio.create_task(
                    client.post("/api/v1/incognito-sessions", headers=_AUTH)
                )
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert not incog_task2.done()
                timeline.append("release_reval")
                reval_release.set()

                incog_resp2 = await asyncio.wait_for(incog_task2, timeout=2.0)
                timeline.append("incog_activated")
                assert incog_resp2.status_code in (200, 201)
                res2 = await asyncio.wait_for(t2, timeout=2.0)
                ev2 = [n for n, _ in _parse_sse_events(res2.text)]
                assert ev2[-2:] == ["citations", "complete"]
                assert timeline.index("revalidate_exit") < timeline.index("incog_activated")

            assert app.state.incognito_registry.active_lease_count == 0

    asyncio.run(_run())


def test_race_b_and_policy_invalidation_semantics(tmp_path: Path) -> None:
    async def _run() -> None:
        gate_dispatch = asyncio.Event()
        release_dispatch = asyncio.Event()
        mid_gen_ready = asyncio.Event()
        mid_gen_release = asyncio.Event()

        class _PolicySpyProvider(MockAIProvider):
            def __init__(self) -> None:
                super().__init__()
                self.seen_contexts: dict[str, str | None] = {}

            async def stream(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> AsyncIterator[StreamEvent]:
                self.seen_contexts[request.request_id] = memory_context
                if request.request_id == "req_mid_gen_policy":
                    yield StreamDeltaEvent(request_id=request.request_id, delta="Mid ")
                    mid_gen_ready.set()
                    await mid_gen_release.wait()
                yield StreamDeltaEvent(request_id=request.request_id, delta="Done")
                yield StreamCompleteEvent(
                    request_id=request.request_id, provider="mock", model="mock-v1"
                )

        spy = _PolicySpyProvider()
        app = _build_app(tmp_path, provider=spy)
        async with app.router.lifespan_context(app):
            mem_id = await _seed_memory(
                app, content="User configures SQLite citations strictly.", is_pinned=True
            )
            before = await app.state.storage_repo.get_memory(mem_id)
            assert before is not None
            before_recalled = before.last_recalled_at

            # 1. Pre-dispatch policy change: retrieval ran at v0, PATCH before dispatch
            retriever: MemoryRetriever = app.state.memory_retriever
            orig_retrieve = retriever.retrieve

            async def _paused_retrieve(req: RetrievalRequest) -> Any:
                out = await orig_retrieve(req)
                if req.request_id == "req_pre_dispatch_policy":
                    gate_dispatch.set()
                    await release_dispatch.wait()
                return out

            cast(Any, retriever).retrieve = _paused_retrieve

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                t_pre = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_pre_dispatch_policy",
                            "message": "SQLite citations rules",
                        },
                    )
                )
                await asyncio.wait_for(gate_dispatch.wait(), timeout=2.0)
                patch_res = await client.patch(
                    "/api/v1/memories/settings",
                    headers=_NORM_HDR,
                    json={"memory_retention_days": "90"},
                )
                assert patch_res.status_code == 200
                release_dispatch.set()
                pre_resp = await asyncio.wait_for(t_pre, timeout=2.0)
                assert pre_resp.status_code == 200
                assert spy.seen_contexts["req_pre_dispatch_policy"] is None
                assert "citations" not in [n for n, _ in _parse_sse_events(pre_resp.text)]

                # 2. Mid-generation policy change: memory_context supplied, then disabled
                # -> active generation finishes safely without citations/extraction/recall
                t_mid = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_mid_gen_policy",
                            "message": "SQLite citations rules and I prefer dark editor mode.",
                        },
                    )
                )
                await asyncio.wait_for(mid_gen_ready.wait(), timeout=2.0)
                assert spy.seen_contexts["req_mid_gen_policy"] is not None

                disable_res = await client.patch(
                    "/api/v1/memories/settings",
                    headers=_NORM_HDR,
                    json={"memory_enabled": False},
                )
                assert disable_res.status_code == 200
                mid_gen_release.set()

                mid_resp = await asyncio.wait_for(t_mid, timeout=2.0)
                assert mid_resp.status_code == 200
                mid_names = [n for n, _ in _parse_sse_events(mid_resp.text)]
                assert "complete" in mid_names
                assert "citations" not in mid_names

                after = await app.state.storage_repo.get_memory(mem_id)
                assert after is not None
                assert after.last_recalled_at == before_recalled
                extractor: MemoryExtractionOrchestrator = app.state.memory_extractor
                assert extractor.proposal_store.list_all(owner_session_id=_NORM_SID) == []

    asyncio.run(_run())


def test_races_c_d_mutation_and_partial_deletion_freshness(tmp_path: Path) -> None:
    async def _run() -> None:
        gate_reval = asyncio.Event()
        release_reval = asyncio.Event()

        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            m1 = await _seed_memory(
                app,
                content="User builds Saarthi desktop with FastAPI sidecar.",
                is_pinned=True,
                category="project_context",
            )
            m2 = await _seed_memory(
                app,
                content="User prefers strict TypeScript contracts in FastAPI Electron bridge.",
                is_pinned=False,
                category="preference",
            )
            repo: StorageRepository = app.state.storage_repo
            orig_reval = repo.revalidate_citations

            async def _barrier_reval(
                items: Sequence[tuple[str, str, str]],
                *,
                lease: PersistentOperationLease,
            ) -> dict[str, CitationFreshnessRow]:
                gate_reval.set()
                await release_reval.wait()
                return await orig_reval(items, lease=lease)

            cast(Any, repo).revalidate_citations = _barrier_reval

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                # Race C: single delete waits behind held citation lease; already-committed
                # stream finishes citations before delete applies
                t_stream = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_race_c",
                            "message": "FastAPI sidecar and TypeScript contracts",
                        },
                    )
                )
                await asyncio.wait_for(gate_reval.wait(), timeout=2.0)

                del_token = issue_approval_header(
                    approval_secret=_APPROVAL_SECRET,
                    operation="delete",
                    memory_id=m1,
                    payload_hash=canonical_delete_payload_hash(m1),
                    session_id=_NORM_SID,
                )
                t_del = asyncio.create_task(
                    client.delete(
                        f"/api/v1/memories/{m1}",
                        headers={**_NORM_HDR, "X-Saarthi-Approval-Token": del_token},
                    )
                )
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert not t_del.done()  # Blocked on active citation delivery drain
                release_reval.set()

                stream_res = await asyncio.wait_for(t_stream, timeout=2.0)
                del_res = await asyncio.wait_for(t_del, timeout=2.0)
                assert del_res.status_code == 200
                assert "citations" in [n for n, _ in _parse_sse_events(stream_res.text)]

                # Restore original reval and test partial deletion in subsequent stream
                repo.revalidate_citations = orig_reval  # type: ignore[method-assign]
                # Seed a 3rd sensitive item -> delete m1 & check m2 survives cleanly in next stream
                sse_after_del = await client.post(
                    "/api/v1/chat/stream",
                    headers=_NORM_HDR,
                    json={
                        "request_id": "req_after_del",
                        "message": "FastAPI sidecar and TypeScript contracts",
                    },
                )
                frames_after = _parse_sse_events(sse_after_del.text)
                cit_items = [p for n, p in frames_after if n == "citations"][0]["citations"]
                assert len(cit_items) == 1
                assert cit_items[0]["order_index"] == 0
                assert cit_items[0]["category"] == "preference"

                # Race D: destructive clear_all deletes remaining m2 & bumps version -> 0 citations
                counts = await repo.clear_all_data_internal(remove_backups=True)
                assert counts["memories_deleted"] >= 1
                sse_after_clear = await client.post(
                    "/api/v1/chat/stream",
                    headers=_NORM_HDR,
                    json={
                        "request_id": "req_after_clear",
                        "message": "FastAPI sidecar and TypeScript contracts",
                    },
                )
                assert "citations" not in [n for n, _ in _parse_sse_events(sse_after_clear.text)]
                _ = m2

            assert app.state.incognito_registry.active_lease_count == 0

    asyncio.run(_run())


def test_races_e_f_g_cancel_commit_and_universal_no_citation_drain(tmp_path: Path) -> None:
    async def _run() -> None:
        stream_delta = asyncio.Event()
        allow_complete = asyncio.Event()
        commit_paused = asyncio.Event()
        commit_release = asyncio.Event()

        class _ControlledProvider(MockAIProvider):
            async def stream(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> AsyncIterator[StreamEvent]:
                yield StreamDeltaEvent(request_id=request.request_id, delta="Chunk ")
                stream_delta.set()
                await allow_complete.wait()
                yield StreamCompleteEvent(
                    request_id=request.request_id, provider="mock", model="mock-v1"
                )

        app = _build_app(tmp_path, provider=_ControlledProvider())
        async with app.router.lifespan_context(app):
            await _seed_memory(app, content="User prefers strict atomic commits.", is_pinned=True)
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            orig_commit = reg.commit_terminal_delivery
            orig_reval = app.state.storage_repo.revalidate_citations

            # Race E1: Cancel arrives BEFORE commit_terminal_delivery
            # -> emits error, ZERO citations/complete
            async def _paused_reval(
                items: Sequence[tuple[str, str, str]],
                *,
                lease: PersistentOperationLease,
            ) -> Any:
                commit_paused.set()
                await commit_release.wait()
                return await orig_reval(items, lease=lease)

            app.state.storage_repo.revalidate_citations = _paused_reval

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                t_e1 = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers=_NORM_HDR,
                        json={"request_id": "req_race_e1", "message": "strict atomic commits"},
                    )
                )
                await asyncio.wait_for(stream_delta.wait(), timeout=2.0)
                allow_complete.set()
                await asyncio.wait_for(commit_paused.wait(), timeout=2.0)

                cancel_e1 = await client.post("/api/v1/chat/req_race_e1/cancel", headers=_AUTH)
                assert cancel_e1.status_code == 200
                assert cancel_e1.json()["cancelled"] is True
                commit_release.set()

                res_e1 = await asyncio.wait_for(t_e1, timeout=2.0)
                names_e1 = [n for n, _ in _parse_sse_events(res_e1.text)]
                assert "citations" not in names_e1
                assert "complete" not in names_e1
                assert "error" in names_e1

                # Race E2 & G: Universal terminal_deliver WITHOUT citations (`use_memory=false`)
                # holds lease until SSE handoff exits -> cancel returns False & Incognito waits
                stream_delta.clear()
                allow_complete.clear()
                app.state.storage_repo.revalidate_citations = orig_reval

                after_commit = asyncio.Event()

                def _spy_commit(
                    *, request_id: str, lease: Any, cancel_event: asyncio.Event
                ) -> None:
                    orig_commit(request_id=request_id, lease=lease, cancel_event=cancel_event)
                    if request_id == "req_race_g_nocit":
                        after_commit.set()

                reg.commit_terminal_delivery = _spy_commit  # type: ignore[method-assign]

                t_g = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_race_g_nocit",
                            "message": "Plain no-citation message",
                            "use_memory": False,
                        },
                    )
                )
                await asyncio.wait_for(stream_delta.wait(), timeout=2.0)

                def _hold_commit(
                    *, request_id: str, lease: Any, cancel_event: asyncio.Event
                ) -> None:
                    orig_commit(request_id=request_id, lease=lease, cancel_event=cancel_event)
                    if request_id == "req_race_g_nocit":
                        after_commit.set()

                reg.commit_terminal_delivery = _hold_commit  # type: ignore[method-assign]
                allow_complete.set()
                res_g = await asyncio.wait_for(t_g, timeout=2.0)
                assert after_commit.is_set()
                assert "complete" in [n for n, _ in _parse_sse_events(res_g.text)]

                # Verify universal no-citation lease directly blocks Incognito until release
                snap = reg.capture_session_snapshot(session_id=_NORM_SID)
                ev_nc = asyncio.Event()
                reg.track_pending_request(
                    request_id="req_univ_nocit",
                    snapshot=snap,
                    cancel_event=ev_nc,
                    loop=asyncio.get_running_loop(),
                )
                nc_lease = reg.acquire_terminal_delivery_lease(
                    request_id="req_univ_nocit",
                    snapshot=snap,
                    has_citations=False,
                    cancel_event=ev_nc,
                )
                reg.commit_terminal_delivery(
                    request_id="req_univ_nocit",
                    lease=nc_lease,
                    cancel_event=ev_nc,
                )
                # Cancel AFTER commit MUST fail atomically!
                cancel_after_commit = await client.post(
                    "/api/v1/chat/req_univ_nocit/cancel", headers=_AUTH
                )
                assert cancel_after_commit.json()["cancelled"] is False
                assert not ev_nc.is_set()

                incog_blocked = asyncio.create_task(
                    client.post("/api/v1/incognito-sessions", headers=_AUTH)
                )
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert not incog_blocked.done()
                reg.release_persistent_lease(nc_lease)
                incog_done = await asyncio.wait_for(incog_blocked, timeout=2.0)
                assert incog_done.status_code in (200, 201)
                reg.release_active_request("req_univ_nocit", cancel_event=ev_nc)

            assert reg.active_lease_count == 0
            assert reg.active_request_count == 0

    asyncio.run(_run())


def test_slow_and_fast_post_turn_extraction_vs_incognito_safeguards_6a_6b(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        gemini_entered = asyncio.Event()
        gemini_release = asyncio.Event()
        gemini_cancelled = asyncio.Event()

        class _SlowAndDupExtractorProvider(MockAIProvider):
            async def extract_memories(
                self,
                request: MemoryExtractionPromptInput,
                cancel_event: asyncio.Event | None = None,
            ) -> str:
                if request.turn_id == "turn_slow_incog":
                    gemini_entered.set()
                    assert cancel_event is not None
                    await cancel_event.wait()
                    gemini_cancelled.set()
                    await gemini_release.wait()
                    return json.dumps(
                        {
                            "candidates": [
                                {
                                    "category": "preference",
                                    "content": "User should never persist this after incognito.",
                                    "entities": ["incog"],
                                    "confidence": 0.95,
                                    "reason": "Stale extraction",
                                }
                            ]
                        }
                    )
                if request.turn_id.startswith("turn_dup_6a_"):
                    return json.dumps(
                        {
                            "candidates": [
                                {
                                    "category": "preference",
                                    "content": "User prefers concise Rust error explanations.",
                                    "entities": ["Rust"],
                                    "confidence": 0.95,
                                    "reason": "Concurrent duplicate check",
                                }
                            ]
                        }
                    )
                return json.dumps(
                    {
                        "candidates": [
                            {
                                "category": "preference",
                                "content": "User prefers crisp Pytest async fixtures.",
                                "entities": ["Pytest"],
                                "confidence": 0.92,
                                "reason": "Safeguard 6B check",
                            }
                        ]
                    }
                )

        app = _build_app(tmp_path, provider=_SlowAndDupExtractorProvider())
        async with app.router.lifespan_context(app):
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            extractor: MemoryExtractionOrchestrator = app.state.memory_extractor
            repo: StorageRepository = app.state.storage_repo

            # 1. Slow Gemini extraction -> Incognito activates WITHOUT waiting & blocks commit
            snap0 = reg.capture_session_snapshot(session_id=_NORM_SID)
            ext_adm = reg.admit_background_extraction(
                snapshot=snap0,
                turn_id="turn_slow_incog",
                loop=asyncio.get_running_loop(),
            )
            slow_task = extractor.schedule_turn_extraction(
                ExtractionTriggerRequest(
                    turn_id="turn_slow_incog",
                    user_message="Never save me during incognito switch please.",
                    assistant_reply="Sure.",
                    turn_completed=True,
                ),
                session_id=_NORM_SID,
                extraction_admission=ext_adm,
            )
            assert slow_task is not None
            await asyncio.wait_for(gemini_entered.wait(), timeout=2.0)

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                incog_res = await asyncio.wait_for(
                    client.post("/api/v1/incognito-sessions", headers=_AUTH), timeout=1.0
                )
                assert incog_res.status_code in (200, 201)
                assert ext_adm.cancel_event.is_set()
                await asyncio.wait_for(gemini_cancelled.wait(), timeout=1.0)

                gemini_release.set()
                slow_out = await asyncio.wait_for(slow_task, timeout=2.0)
                assert slow_out.status == "skipped_incognito"
                assert extractor.proposal_store.list_all(owner_session_id=_NORM_SID) == []

                await client.delete(
                    f"/api/v1/incognito-sessions/{incog_res.json()['session_id']}", headers=_AUTH
                )

                # 2. Fast commit phase: extraction_commit lease blocks Incognito until released
                snap1 = reg.capture_session_snapshot(session_id=_NORM_SID)
                adm1 = reg.admit_background_extraction(
                    snapshot=snap1,
                    turn_id="turn_fast_commit",
                    loop=asyncio.get_running_loop(),
                )
                commit_lease = await reg.acquire_extraction_commit_lease_async(adm1)
                incog_wait_task = asyncio.create_task(
                    client.post("/api/v1/incognito-sessions", headers=_AUTH)
                )
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert not incog_wait_task.done()
                reg.release_extraction_entry(adm1, lease=commit_lease)
                incog_fast_res = await asyncio.wait_for(incog_wait_task, timeout=2.0)
                assert incog_fast_res.status_code in (200, 201)
                await client.delete(
                    f"/api/v1/incognito-sessions/{incog_fast_res.json()['session_id']}",
                    headers=_AUTH,
                )

                # 3. Safeguard 6A: duplicate concurrent extraction -> 1 SQLite row only
                await client.patch(
                    "/api/v1/memories/settings",
                    headers=_NORM_HDR,
                    json={"memory_capture_mode": "auto_preferences"},
                )
                snap_dup = reg.capture_session_snapshot(session_id=_NORM_SID)
                adm_d1 = reg.admit_background_extraction(
                    snapshot=snap_dup, turn_id="turn_dup_6a_1", loop=asyncio.get_running_loop()
                )
                adm_d2 = reg.admit_background_extraction(
                    snapshot=snap_dup, turn_id="turn_dup_6a_2", loop=asyncio.get_running_loop()
                )
                t_d1 = extractor.schedule_turn_extraction(
                    ExtractionTriggerRequest(
                        turn_id="turn_dup_6a_1",
                        user_message="I prefer concise Rust error explanations always.",
                        assistant_reply="Got it.",
                    ),
                    session_id=_NORM_SID,
                    extraction_admission=adm_d1,
                )
                t_d2 = extractor.schedule_turn_extraction(
                    ExtractionTriggerRequest(
                        turn_id="turn_dup_6a_2",
                        user_message="I prefer concise Rust error explanations always.",
                        assistant_reply="Got it.",
                    ),
                    session_id=_NORM_SID,
                    extraction_admission=adm_d2,
                )
                assert t_d1 is not None and t_d2 is not None
                r_d1, r_d2 = await asyncio.gather(t_d1, t_d2)
                saved_total = len(r_d1.auto_saved_memories) + len(r_d2.auto_saved_memories)
                assert saved_total == 1

                # 4. Safeguard 6A: duplicate check beyond >200 active category rows
                for idx in range(205):
                    await repo.insert_memory(
                        category="fact",
                        content=f"Synthetic catalogued architecture fact item number {idx}.",
                        keywords_normalized="architecture fact",
                    )
                await repo.insert_memory(
                    category="fact",
                    content="Earliest core invariant: desktop IPC validates strict payloads.",
                    keywords_normalized="desktop ipc validates",
                )
                # Ensure earliest row is still caught regardless of count > 200
                extra_dup = await repo.find_duplicate_memory(
                    category="fact",
                    content="Earliest core invariant: desktop IPC validates strict payloads.",
                )
                assert extra_dup is not None

                # 5. Safeguard 6B: stale proposal rejected after mutation & policy change
                await client.patch(
                    "/api/v1/memories/settings",
                    headers=_NORM_HDR,
                    json={"memory_capture_mode": "ask"},
                )
                ext_6b = await client.post(
                    "/api/v1/memories/extract",
                    headers=_NORM_HDR,
                    json={
                        "turn_id": "turn_safeguard_6b_1",
                        "user_message": "I prefer crisp Pytest async fixtures in tests.",
                    },
                )
                assert ext_6b.status_code == 200
                prop_id = ext_6b.json()["proposals"][0]["proposal_id"]

                # Mutate unrelated/any memory -> bumps invalidating_mutation_version
                await repo.update_memory_fields(
                    extra_dup.id,
                    content="Updated invariant content to test Safeguard 6B.",
                    keywords_normalized="updated invariant",
                )

                create_req = MemoryCreateRequest(
                    category="preference",
                    content="User prefers crisp Pytest async fixtures.",
                    entities=["Pytest"],
                    is_pinned=False,
                    confidence=0.92,
                    authorization=MemoryConsentAuthorization(approval_source="user_confirmed"),
                )
                tok_6b = issue_approval_header(
                    approval_secret=_APPROVAL_SECRET,
                    operation="create",
                    memory_id=None,
                    payload_hash=canonical_create_payload_hash(create_req),
                    session_id=_NORM_SID,
                )
                stale_app_res = await client.post(
                    f"/api/v1/memories/proposals/{prop_id}/approve",
                    headers={**_NORM_HDR, "X-Saarthi-Approval-Token": tok_6b},
                    json=ProposalApprovalRequest().model_dump(),
                )
                assert stale_app_res.status_code == 409
                assert stale_app_res.json()["detail"]["code"] == "STALE_PROPOSAL"

            assert reg.active_lease_count == 0
            assert reg.active_extraction_count == 0

    asyncio.run(_run())


def test_tampered_admissions_and_pk_freshness_latency_benchmark(tmp_path: Path) -> None:
    async def _run() -> None:
        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            repo: StorageRepository = app.state.storage_repo

            # Unsealed ExtractionAdmission fails closed
            snap = reg.capture_session_snapshot(session_id=_NORM_SID)
            valid_adm = reg.admit_background_extraction(
                snapshot=snap, turn_id="turn_seal_chk", loop=asyncio.get_running_loop()
            )
            tampered_adm = type(valid_adm)(
                extraction_id=valid_adm.extraction_id,
                turn_id=valid_adm.turn_id,
                session_id=valid_adm.session_id,
                generation=valid_adm.generation,
                bound_policy_version=valid_adm.bound_policy_version,
                bound_mutation_version=valid_adm.bound_mutation_version,
                bound_invalidating_mutation_version=valid_adm.bound_invalidating_mutation_version,
                cancel_event=valid_adm.cancel_event,
                admission_seal="0" * 64,
            )
            caught = False
            try:
                await reg.acquire_extraction_commit_lease_async(tampered_adm)
            except StorageAccessDeniedError:
                caught = True
            assert caught is True
            reg.release_extraction_entry(valid_adm)

            # Seed 1,000 rows & measure bounded <=5 PK freshness revalidation latency
            target_ids: list[tuple[str, str, str]] = []
            for idx in range(1000):
                rec = await repo.insert_memory(
                    category="fact",
                    content=f"Latency benchmark persistent record #{idx} for SQLite PK check.",
                    keywords_normalized="latency benchmark",
                )
                if idx < 5:
                    target_ids.append((rec.id, rec.category, rec.updated_at))

            ev = asyncio.Event()
            snap_bench = reg.capture_session_snapshot(session_id=_NORM_SID)
            reg.track_pending_request(
                request_id="req_pk_bench",
                snapshot=snap_bench,
                cancel_event=ev,
                loop=asyncio.get_running_loop(),
            )
            lease = reg.acquire_terminal_delivery_lease(
                request_id="req_pk_bench",
                snapshot=snap_bench,
                has_citations=True,
                cancel_event=ev,
            )
            try:
                t0 = time.perf_counter()
                fresh = await repo.revalidate_citations(target_ids, lease=lease)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                assert len(fresh) == 5
                assert elapsed_ms < 50.0
            finally:
                reg.release_persistent_lease(lease)
                reg.release_active_request("req_pk_bench", cancel_event=ev)

    asyncio.run(_run())


def test_race_f_shutdown_client_disconnect_and_safeguard_6b_policy_provenance(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        reval_entered = asyncio.Event()
        reval_release = asyncio.Event()

        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            repo: StorageRepository = app.state.storage_repo

            # 1. Forged has_citations PersistentOperationLease fails closed
            forged_lease = PersistentOperationLease(
                lease_id="lease_" + "1" * 32,
                session_id=_NORM_SID,
                generation=reg.current_generation,
                operation_type="terminal_deliver",
                operation_id="req_forged",
                lease_seal="a" * 64,
                mode="normal",
                has_citations=True,
                bound_policy_version=reg.current_policy_version,
                bound_mutation_version=reg.current_mutation_version,
            )
            forged_failed = False
            try:
                reg.assert_persistent_lease_valid(forged_lease)
            except StorageAccessDeniedError:
                forged_failed = True
            assert forged_failed is True

            # 2. Safeguard 6B & client disconnect / shutdown validation
            await _seed_memory(app, content="User tests ASGI disconnect handling.", is_pinned=True)
            orig_reval = repo.revalidate_citations

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                # Safeguard 6B: deleted provenance & policy change both reject proposal approval
                conv = await repo.create_conversation(
                    title="Provenance Test Chat", conversation_id="conv_prov_test_01"
                )
                ext_conv = await client.post(
                    "/api/v1/memories/extract",
                    headers=_NORM_HDR,
                    json={
                        "turn_id": "turn_prov_6b",
                        "user_message": "I prefer crisp Pytest async fixtures here.",
                        "source_conversation_id": conv.id,
                    },
                )
                assert ext_conv.status_code == 200
                p_conv_id = ext_conv.json()["proposals"][0]["proposal_id"]

                # Delete provenance conversation inside SQLite directly
                def _del_conv(conn: Any) -> None:
                    conn.execute("DELETE FROM conversations WHERE id = ?", (conv.id,))

                await app.state.db_worker.execute_tx(_del_conv)

                create_req = MemoryCreateRequest(
                    category="preference",
                    content="User prefers crisp Pytest async fixtures.",
                    entities=["Pytest"],
                    source_conversation_id=conv.id,
                    is_pinned=False,
                    confidence=0.92,
                    authorization=MemoryConsentAuthorization(approval_source="user_confirmed"),
                )
                tok_prov = issue_approval_header(
                    approval_secret=_APPROVAL_SECRET,
                    operation="create",
                    memory_id=None,
                    payload_hash=canonical_create_payload_hash(create_req),
                    session_id=_NORM_SID,
                )
                res_prov = await client.post(
                    f"/api/v1/memories/proposals/{p_conv_id}/approve",
                    headers={**_NORM_HDR, "X-Saarthi-Approval-Token": tok_prov},
                    json=ProposalApprovalRequest().model_dump(),
                )
                assert res_prov.status_code == 409
                assert res_prov.json()["detail"]["code"] == "STALE_PROPOSAL"

                # Safeguard 6B: policy change rejects proposal approval cleanly
                ext_pol = await client.post(
                    "/api/v1/memories/extract",
                    headers=_NORM_HDR,
                    json={
                        "turn_id": "turn_pol_6b",
                        "user_message": "I prefer crisp Pytest async fixtures for APIs.",
                    },
                )
                assert ext_pol.status_code == 200
                p_pol_id = ext_pol.json()["proposals"][0]["proposal_id"]
                pol_patch = await client.patch(
                    "/api/v1/memories/settings",
                    headers=_NORM_HDR,
                    json={"memory_retention_days": "365"},
                )
                assert pol_patch.status_code == 200
                create_req_pol = MemoryCreateRequest(
                    category="preference",
                    content="User prefers crisp Pytest async fixtures.",
                    entities=["Pytest"],
                    is_pinned=False,
                    confidence=0.92,
                    authorization=MemoryConsentAuthorization(approval_source="user_confirmed"),
                )
                tok_pol = issue_approval_header(
                    approval_secret=_APPROVAL_SECRET,
                    operation="create",
                    memory_id=None,
                    payload_hash=canonical_create_payload_hash(create_req_pol),
                    session_id=_NORM_SID,
                )
                res_pol = await client.post(
                    f"/api/v1/memories/proposals/{p_pol_id}/approve",
                    headers={**_NORM_HDR, "X-Saarthi-Approval-Token": tok_pol},
                    json=ProposalApprovalRequest().model_dump(),
                )
                assert res_pol.status_code == 409
                assert res_pol.json()["detail"]["code"] == "STALE_PROPOSAL"

                # Race F: Shutdown starts WHILE stream holds citation delivery lease
                # -> shutdown cancels & drains cleanly with zero leaked lease
                async def _paused_reval_shut(
                    items: Sequence[tuple[str, str, str]],
                    *,
                    lease: PersistentOperationLease,
                ) -> dict[str, CitationFreshnessRow]:
                    reval_entered.set()
                    await reval_release.wait()
                    return await orig_reval(items, lease=lease)

                cast(Any, repo).revalidate_citations = _paused_reval_shut
                t_shut_stream = asyncio.create_task(
                    client.post(
                        "/api/v1/chat/stream",
                        headers=_NORM_HDR,
                        json={
                            "request_id": "req_race_f_shut",
                            "message": "ASGI disconnect handling",
                        },
                    )
                )
                await asyncio.wait_for(reval_entered.wait(), timeout=2.0)
                t_shut = asyncio.create_task(client.post("/api/v1/system/shutdown", headers=_AUTH))
                await asyncio.sleep(0)
                reval_release.set()
                shut_out = await asyncio.wait_for(t_shut, timeout=2.0)
                assert shut_out.status_code == 200
                await asyncio.wait_for(t_shut_stream, timeout=2.0)

            assert reg.active_lease_count == 0
            assert reg.active_request_count == 0

    asyncio.run(_run())


def test_finding1_atomic_proposal_approval_toctou_races(tmp_path: Path) -> None:
    async def _run() -> None:
        class _PropProvider(MockAIProvider):
            async def extract_memories(
                self,
                request: MemoryExtractionPromptInput,
                cancel_event: asyncio.Event | None = None,
            ) -> str:
                return json.dumps(
                    {
                        "candidates": [
                            {
                                "category": "preference",
                                "content": (
                                    f"User prefers crisp Pytest async fixtures ({request.turn_id})."
                                ),
                                "entities": ["Pytest"],
                                "confidence": 0.92,
                                "reason": "Explicit TOCTOU test",
                            }
                        ]
                    }
                )

        app = _build_app(tmp_path, provider=_PropProvider())
        async with app.router.lifespan_context(app):
            extractor: MemoryExtractionOrchestrator = app.state.memory_extractor
            svc: MemoryService = app.state.memory_service
            repo: StorageRepository = app.state.storage_repo
            worker = app.state.db_worker

            async def _count_rows(sql: str) -> int:
                def _q(conn: Any) -> int:
                    row = conn.execute(sql).fetchone()
                    return int(row[0]) if row else 0

                res: int = await worker.execute(_q)
                return res

            def _make_tok(content_text: str) -> str:
                req = MemoryCreateRequest(
                    category="preference",
                    content=content_text,
                    entities=["Pytest"],
                    is_pinned=False,
                    confidence=0.92,
                    authorization=MemoryConsentAuthorization(approval_source="user_confirmed"),
                )
                return issue_approval_header(
                    approval_secret=_APPROVAL_SECRET,
                    operation="create",
                    memory_id=None,
                    payload_hash=canonical_create_payload_hash(req),
                    session_id=_NORM_SID,
                )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                # Helper to extract a fresh proposal cleanly
                async def _extract_prop(turn_id: str) -> tuple[str, str]:
                    res = await client.post(
                        "/api/v1/memories/extract",
                        headers=_NORM_HDR,
                        json={
                            "turn_id": turn_id,
                            "user_message": "Remember my Pytest fixture style.",
                        },
                    )
                    assert res.status_code == 200
                    prop = res.json()["proposals"][0]
                    return str(prop["proposal_id"]), str(prop["content"])

                # 1a. Settings PATCH between async checks & TX insert fails (STALE_PROPOSAL)
                p1, c1 = await _extract_prop("turn_f1_patch")
                tok1 = _make_tok(c1)
                paused_gate = asyncio.Event()
                release_gate = asyncio.Event()
                orig_insert = repo.insert_memory

                async def _gated_insert(*args: Any, **kwargs: Any) -> Any:
                    paused_gate.set()
                    await release_gate.wait()
                    return await orig_insert(*args, **kwargs)

                cast(Any, repo).insert_memory = _gated_insert
                t_a = asyncio.create_task(
                    extractor.approve_proposal(
                        p1,
                        ProposalApprovalRequest(),
                        approval_token=tok1,
                        session_id=_NORM_SID,
                    )
                )
                await asyncio.wait_for(paused_gate.wait(), timeout=2.0)
                patch_r = await client.patch(
                    "/api/v1/memories/settings",
                    headers=_NORM_HDR,
                    json={"memory_retention_days": "90"},
                )
                assert patch_r.status_code == 200
                release_gate.set()
                err_a: str | None = None
                try:
                    await t_a
                except MemoryConflictError as exc:
                    err_a = exc.code
                assert err_a == "STALE_PROPOSAL"
                assert await _count_rows("SELECT COUNT(*) FROM memory_items") == 0
                assert await _count_rows("SELECT COUNT(*) FROM consumed_memory_approvals") == 0
                assert extractor.proposal_store.list_all(owner_session_id=_NORM_SID) == []

                # 1b. Destructive mutation between checks & TX insert fails (STALE_PROPOSAL)
                cast(Any, repo).insert_memory = orig_insert
                seed_id = await _seed_memory(
                    app, content="Existing record to delete mid-approval.", category="fact"
                )
                p2, c2 = await _extract_prop("turn_f1_mut")
                tok2 = _make_tok(c2)
                paused_gate.clear()
                release_gate.clear()

                orig_verify = svc._verify_approval

                def _pause_before_tx(*args: Any, **kwargs: Any) -> Any:
                    paused_gate.set()
                    return orig_verify(*args, **kwargs)

                # Pause across async get_retention_policy_strict boundary inside create_memory
                orig_pol_strict = svc.get_retention_policy_strict

                async def _paused_pol() -> Any:
                    out = await orig_pol_strict()
                    paused_gate.set()
                    await release_gate.wait()
                    return out

                cast(Any, svc).get_retention_policy_strict = _paused_pol
                _ = _pause_before_tx
                t_b = asyncio.create_task(
                    extractor.approve_proposal(
                        p2,
                        ProposalApprovalRequest(),
                        approval_token=tok2,
                        session_id=_NORM_SID,
                    )
                )
                await asyncio.wait_for(paused_gate.wait(), timeout=2.0)
                await repo.delete_memory(seed_id)
                release_gate.set()
                err_b: str | None = None
                try:
                    await t_b
                except MemoryConflictError as exc:
                    err_b = exc.code
                assert err_b == "STALE_PROPOSAL"
                assert await _count_rows("SELECT COUNT(*) FROM memory_items") == 0
                assert await _count_rows("SELECT COUNT(*) FROM consumed_memory_approvals") == 0

                # 1c. Incognito activation before TX insert fails without consuming token
                p3, c3 = await _extract_prop("turn_f1_incog")
                tok3 = _make_tok(c3)
                paused_gate.clear()
                release_gate.clear()
                t_c = asyncio.create_task(
                    extractor.approve_proposal(
                        p3,
                        ProposalApprovalRequest(),
                        approval_token=tok3,
                        session_id=_NORM_SID,
                    )
                )
                await asyncio.wait_for(paused_gate.wait(), timeout=2.0)
                incog_r = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert incog_r.status_code in (200, 201)
                release_gate.set()
                caught_c = False
                try:
                    await t_c
                except (MemoryAuthorizationError, MemoryConflictError, StorageAccessDeniedError):
                    caught_c = True
                assert caught_c is True
                assert await _count_rows("SELECT COUNT(*) FROM memory_items") == 0
                assert await _count_rows("SELECT COUNT(*) FROM consumed_memory_approvals") == 0
                await client.delete(
                    f"/api/v1/incognito-sessions/{incog_r.json()['session_id']}",
                    headers=_AUTH,
                )

                # 1d. Concurrent approval while first is paused -> 1 saved, 1 conflict, 1 token
                cast(Any, svc).get_retention_policy_strict = orig_pol_strict
                p4, c4 = await _extract_prop("turn_f1_conc")
                tok4_a = _make_tok(c4)
                tok4_b = _make_tok(c4)
                paused_gate.clear()
                release_gate.clear()
                cast(Any, repo).insert_memory = _gated_insert

                t_d1 = asyncio.create_task(
                    extractor.approve_proposal(
                        p4,
                        ProposalApprovalRequest(),
                        approval_token=tok4_a,
                        session_id=_NORM_SID,
                    )
                )
                await asyncio.wait_for(paused_gate.wait(), timeout=2.0)
                err_d2: str | None = None
                try:
                    await extractor.approve_proposal(
                        p4,
                        ProposalApprovalRequest(),
                        approval_token=tok4_b,
                        session_id=_NORM_SID,
                    )
                except MemoryConflictError as exc:
                    err_d2 = exc.code
                assert err_d2 == "PROPOSAL_COMMIT_IN_PROGRESS"
                release_gate.set()
                saved_d1 = await t_d1
                assert saved_d1.content == c4
                assert await _count_rows("SELECT COUNT(*) FROM memory_items") == 1
                assert await _count_rows("SELECT COUNT(*) FROM consumed_memory_approvals") == 1

    asyncio.run(_run())


def test_finding3a_settings_patch_vs_extraction_commit_barrier(tmp_path: Path) -> None:
    async def _run() -> None:
        gemini_done = asyncio.Event()
        release_commit = asyncio.Event()

        class _WaitAfterGeminiProvider(MockAIProvider):
            async def extract_memories(
                self,
                request: MemoryExtractionPromptInput,
                cancel_event: asyncio.Event | None = None,
            ) -> str:
                return json.dumps(
                    {
                        "candidates": [
                            {
                                "category": "preference",
                                "content": "User prefers clean SQLite audit assertions.",
                                "entities": ["SQLite"],
                                "confidence": 0.95,
                                "reason": "Finding 3A test",
                            }
                        ]
                    }
                )

        app = _build_app(tmp_path, provider=_WaitAfterGeminiProvider())
        async with app.router.lifespan_context(app):
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            extractor: MemoryExtractionOrchestrator = app.state.memory_extractor
            orig_acq_ext = reg.acquire_extraction_commit_lease_async

            async def _paused_acq_ext(adm: Any, *, drain_timeout_seconds: float = 2.0) -> Any:
                gemini_done.set()
                await release_commit.wait()
                return await orig_acq_ext(adm, drain_timeout_seconds=drain_timeout_seconds)

            cast(Any, reg).acquire_extraction_commit_lease_async = _paused_acq_ext

            snap = reg.capture_session_snapshot(session_id=_NORM_SID)
            adm = reg.admit_background_extraction(
                snapshot=snap,
                turn_id="turn_f3a_patch",
                loop=asyncio.get_running_loop(),
            )
            task = extractor.schedule_turn_extraction(
                ExtractionTriggerRequest(
                    turn_id="turn_f3a_patch",
                    user_message="I prefer clean SQLite audit assertions always.",
                    assistant_reply="Noted.",
                    turn_completed=True,
                ),
                session_id=_NORM_SID,
                extraction_admission=adm,
            )
            assert task is not None
            await asyncio.wait_for(gemini_done.wait(), timeout=2.0)

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                patch_r = await client.patch(
                    "/api/v1/memories/settings",
                    headers=_NORM_HDR,
                    json={"memory_enabled": False},
                )
                assert patch_r.status_code == 200

            release_commit.set()
            res = await asyncio.wait_for(task, timeout=2.0)
            assert res.status == "skipped_memory_disabled"
            assert res.proposals == []
            assert res.auto_saved_memories == []
            assert extractor.proposal_store.list_all(owner_session_id=_NORM_SID) == []
            items, total = await app.state.storage_repo.list_memories()
            assert items == [] and total == 0
            assert reg.active_lease_count == 0
            assert reg.active_extraction_count == 0
            assert len(extractor._active_tasks) == 0

    asyncio.run(_run())


def test_finding3b_uncooperative_extraction_vs_shutdown(tmp_path: Path) -> None:
    async def _run() -> None:
        ext_entered = asyncio.Event()
        release_uncoop = asyncio.Event()

        class _UncooperativeExtractorProvider(MockAIProvider):
            async def extract_memories(
                self,
                request: MemoryExtractionPromptInput,
                cancel_event: asyncio.Event | None = None,
            ) -> str:
                ext_entered.set()
                while not release_uncoop.is_set():
                    try:
                        await release_uncoop.wait()
                    except asyncio.CancelledError:
                        # Explicitly ignore cancellation cleanly until release_uncoop fires
                        continue
                return json.dumps(
                    {
                        "candidates": [
                            {
                                "category": "preference",
                                "content": "Uncooperative late memory should never persist.",
                                "entities": [],
                                "confidence": 0.95,
                                "reason": "Finding 3B test",
                            }
                        ]
                    }
                )

        app = _build_app(tmp_path, provider=_UncooperativeExtractorProvider())
        async with app.router.lifespan_context(app):
            app.state.shutdown_drain_timeout_seconds = 0.05
            extractor: MemoryExtractionOrchestrator = app.state.memory_extractor
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            worker = app.state.db_worker

            # Run schedule_turn_extraction and keep task handle to verify closed DB safety
            task = extractor.schedule_turn_extraction(
                ExtractionTriggerRequest(
                    turn_id="turn_f3b_uncoop",
                    user_message="I prefer uncooperative shutdown resilience.",
                    assistant_reply="Ok.",
                    turn_completed=True,
                ),
                session_id=_NORM_SID,
            )
            assert task is not None
            await asyncio.wait_for(ext_entered.wait(), timeout=2.0)

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                shut_r = await asyncio.wait_for(
                    client.post("/api/v1/system/shutdown", headers=_AUTH),
                    timeout=1.5,
                )
                assert shut_r.status_code == 200
                # Repeated shutdown remains strictly idempotent
                shut_r2 = await asyncio.wait_for(
                    client.post("/api/v1/system/shutdown", headers=_AUTH),
                    timeout=1.5,
                )
                assert shut_r2.status_code == 200

            # Shutdown MUST NOT falsely claim the uncooperative task terminated
            assert not task.done()
            assert len(extractor._active_tasks) == 1
            assert worker.status().is_open is False

            late_db_calls = 0
            orig_exec = worker.execute

            async def _spy_exec(*args: Any, **kwargs: Any) -> Any:
                nonlocal late_db_calls
                late_db_calls += 1
                return await orig_exec(*args, **kwargs)

            cast(Any, worker).execute = _spy_exec
            release_uncoop.set()
            out = await asyncio.wait_for(task, timeout=2.0)
            assert out.status == "extraction_failed"
            assert out.error_code == "SERVICE_SHUTTING_DOWN"
            assert out.proposals == []
            assert out.auto_saved_memories == []
            assert late_db_calls == 0
            assert len(extractor._active_tasks) == 0
            assert extractor.proposal_store.list_all(owner_session_id=_NORM_SID) == []
            assert reg.active_lease_count == 0
            assert reg.active_extraction_count == 0

    asyncio.run(_run())


def test_finding3b_active_extraction_commit_drains_before_db_close(tmp_path: Path) -> None:
    async def _run() -> None:
        import threading

        timeline: list[str] = []
        commit_entered = threading.Event()
        commit_release = threading.Event()

        class _AutoPrefProvider(MockAIProvider):
            async def extract_memories(
                self,
                request: MemoryExtractionPromptInput,
                cancel_event: asyncio.Event | None = None,
            ) -> str:
                return json.dumps(
                    {
                        "candidates": [
                            {
                                "category": "preference",
                                "content": (
                                    "User requires atomic commit drain before DbWorker close."
                                ),
                                "entities": ["DbWorker"],
                                "confidence": 0.96,
                                "reason": "Shutdown drain ordering check",
                            }
                        ]
                    }
                )

        app = _build_app(tmp_path, provider=_AutoPrefProvider())
        async with app.router.lifespan_context(app):
            extractor: MemoryExtractionOrchestrator = app.state.memory_extractor
            repo: StorageRepository = app.state.storage_repo
            worker = app.state.db_worker

            orig_close = worker.close

            async def _spy_close() -> None:
                timeline.append("db_close_enter")
                await orig_close()
                timeline.append("db_close_exit")

            cast(Any, worker).close = _spy_close

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                patch_r = await client.patch(
                    "/api/v1/memories/settings",
                    headers=_NORM_HDR,
                    json={"memory_capture_mode": "auto_preferences"},
                )
                assert patch_r.status_code == 200

                orig_insert = repo.insert_memory

                async def _paused_commit_insert(*args: Any, **kwargs: Any) -> Any:
                    orig_guard = kwargs.get("in_tx_guard")

                    def _blocking_guard(conn: Any) -> None:
                        if orig_guard is not None:
                            orig_guard(conn)
                        timeline.append("commit_tx_enter")
                        commit_entered.set()
                        assert commit_release.wait(timeout=2.0)
                        timeline.append("commit_tx_exit")

                    kwargs["in_tx_guard"] = _blocking_guard
                    return await orig_insert(*args, **kwargs)

                cast(Any, repo).insert_memory = _paused_commit_insert

                task = extractor.schedule_turn_extraction(
                    ExtractionTriggerRequest(
                        turn_id="turn_f3b_commit_drain",
                        user_message="I prefer atomic commit drain before DbWorker close.",
                        assistant_reply="Ok.",
                        turn_completed=True,
                    ),
                    session_id=_NORM_SID,
                )
                assert task is not None
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, commit_entered.wait, 2.0)
                assert commit_entered.is_set()

                shut_task = asyncio.create_task(
                    client.post("/api/v1/system/shutdown", headers=_AUTH)
                )
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert worker.status().is_open is True
                assert "db_close_enter" not in timeline

                commit_release.set()
                shut_r = await asyncio.wait_for(shut_task, timeout=2.0)
                assert shut_r.status_code == 200
                out = await asyncio.wait_for(task, timeout=2.0)
                assert len(out.auto_saved_memories) == 1
                assert worker.status().is_open is False
                assert timeline.index("commit_tx_exit") < timeline.index("db_close_enter")

    asyncio.run(_run())


def test_finding3c_client_disconnect_between_citations_and_complete(tmp_path: Path) -> None:
    async def _run() -> None:
        import logging

        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            await _seed_memory(
                app, content="User prefers strict ASGI disconnect lease cleanup.", is_pinned=True
            )
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            extractor: MemoryExtractionOrchestrator = app.state.memory_extractor

            # Capture logs on saarthi.api.chat to assert no false completion record
            recorded_msgs: list[str] = []

            class _MemHandler(logging.Handler):
                def emit(self, record: logging.LogRecord) -> None:
                    recorded_msgs.append(record.getMessage())

            chat_logger = logging.getLogger("saarthi.api.chat")
            mem_handler = _MemHandler()
            chat_logger.addHandler(mem_handler)

            body_bytes = json.dumps(
                {
                    "request_id": "req_f3c_disc",
                    "message": "ASGI disconnect lease cleanup",
                    "use_memory": True,
                }
            ).encode("utf-8")
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "path": "/api/v1/chat/stream",
                "raw_path": b"/api/v1/chat/stream",
                "query_string": b"",
                "scheme": "http",
                "headers": [
                    (b"host", b"127.0.0.1"),
                    (b"authorization", f"Bearer {_TOKEN}".encode("ascii")),
                    (b"x-saarthi-session-id", _NORM_SID.encode("ascii")),
                    (b"content-type", b"application/json"),
                ],
                "client": ("127.0.0.1", 12345),
                "server": ("127.0.0.1", 80),
            }

            request_sent = False
            disconnect_ev = asyncio.Event()
            seen_citations = False
            seen_complete = False
            lease_count_at_citations = -1

            async def _receive() -> dict[str, Any]:
                nonlocal request_sent
                if not request_sent:
                    request_sent = True
                    return {"type": "http.request", "body": body_bytes, "more_body": False}
                await disconnect_ev.wait()
                return {"type": "http.disconnect"}

            async def _send(message: MutableMapping[str, Any]) -> None:
                nonlocal seen_citations, seen_complete, lease_count_at_citations
                if message["type"] == "http.response.body":
                    chunk = bytes(message.get("body", b""))
                    if b"event: citations" in chunk:
                        seen_citations = True
                        lease_count_at_citations = reg.active_lease_count
                        disconnect_ev.set()
                        # Wait so Starlette's disconnect watcher cancels stream_response
                        # before the subsequent `complete` event can be emitted.
                        await asyncio.Event().wait()
                    if b"event: complete" in chunk:
                        seen_complete = True

            try:
                await app(scope, _receive, _send)
                # Drain any background recall/extraction tasks if committed prior to handoff
                pending_bg = [
                    *list(extractor._active_tasks.values()),
                    *list(app.state.recall_tasks),
                ]
                if pending_bg:
                    await asyncio.gather(*pending_bg, return_exceptions=True)

                assert seen_citations is True
                assert lease_count_at_citations >= 1
                assert seen_complete is False
                assert not any("SSE stream completed" in m for m in recorded_msgs)
                assert reg.active_lease_count == 0
                assert reg.active_request_count == 0
                assert app.state.active_operations.active_count == 0
            finally:
                chat_logger.removeHandler(mem_handler)

    asyncio.run(_run())


def test_finding4a_backend_stream_terminates_after_complete(tmp_path: Path) -> None:
    async def _run() -> None:
        class _DuplicateTerminalProvider(MockAIProvider):
            async def stream(
                self,
                request: ChatGenerationRequest,
                cancel_event: asyncio.Event | None = None,
                *,
                memory_context: str | None = None,
                dispatch_guard: Callable[[], bool] | None = None,
            ) -> AsyncIterator[StreamEvent]:
                yield StreamDeltaEvent(request_id=request.request_id, delta="First chunk.")
                yield StreamCompleteEvent(
                    request_id=request.request_id, provider="mock", model="mock-v1"
                )
                # Spurious post-complete events MUST NOT be emitted by event_generator
                yield StreamDeltaEvent(request_id=request.request_id, delta="Post-complete leak")
                yield StreamCompleteEvent(
                    request_id=request.request_id, provider="mock", model="mock-v1"
                )

        app = _build_app(tmp_path, provider=_DuplicateTerminalProvider())
        async with app.router.lifespan_context(app):
            await _seed_memory(
                app, content="User requires single complete event termination.", is_pinned=True
            )
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                res = await client.post(
                    "/api/v1/chat/stream",
                    headers=_NORM_HDR,
                    json={
                        "request_id": "req_f4a_break",
                        "message": "single complete event termination",
                    },
                )
                assert res.status_code == 200
                names = [n for n, _ in _parse_sse_events(res.text)]
                assert names == ["delta", "citations", "complete"]
                assert "Post-complete leak" not in res.text
            assert app.state.incognito_registry.active_lease_count == 0

    asyncio.run(_run())
