"""
Stage 6.4.3 comprehensive tests for Memory Settings API (`GET/PATCH /api/v1/memories/settings`),
strict validation, corrupt-policy fail-closed 503 handling, Persistent Operation Admission
leases, Incognito/Shutdown deterministic race barriers, and atomic PATCH serialization.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import httpx
import pytest
from app.ai.mock_provider import MockAIProvider
from app.core.config import AppSettings
from app.main import create_app
from app.memory.exceptions import MemoryPolicyUnavailableError
from app.memory.normalizer import build_normalized_keywords
from app.memory.retriever import RetrievalRequest
from app.storage.exceptions import (
    SecretStorageRejectedError,
    StorageAccessDeniedError,
    StorageBusyError,
    StorageError,
)
from app.storage.incognito import (
    IncognitoSessionRegistry,
    PersistentOperationLease,
    PersistentOpType,
    SessionModeSnapshot,
)
from app.storage.repository import StorageRepository
from fastapi import FastAPI
from fastapi.testclient import TestClient

_TOKEN = "m" * 64
_APPROVAL_SECRET = "n" * 64
_NORM_SID = "main_settings_session_01"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}
_NORM_HDR = {**_AUTH, "X-Saarthi-Session-Id": _NORM_SID}


def _build_app(
    tmp_path: Path,
    *,
    allow_testserver_host: bool = False,
    drain_timeout_seconds: float = 2.0,
) -> FastAPI:
    app = create_app(
        settings=AppSettings(ai_provider="mock", data_dir=str(tmp_path)),
        provider_override=MockAIProvider(chunk_delay_seconds=0),
        auth_token_override=_TOKEN,
        approval_secret_override=_APPROVAL_SECRET,
        allow_testserver_host=allow_testserver_host,
    )
    app.state.shutdown_drain_timeout_seconds = drain_timeout_seconds
    return app


def _assert_valid_utc_iso(value: str) -> None:
    assert value.endswith("Z")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == UTC.utcoffset(parsed)


async def _seed_raw_policy_row(
    app: FastAPI, value_json: str, updated_at: str | None = None
) -> None:
    ts = updated_at or "2026-12-20T10:00:00.000000Z"

    def _op(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            INSERT INTO user_settings (key, value_json, updated_at)
            VALUES ('memory_retention_policy', ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at
            """,
            (value_json, ts),
        )

    await app.state.db_worker.execute_tx(_op)


async def _read_raw_policy_row(app: FastAPI) -> tuple[str, str] | None:
    def _op(conn: sqlite3.Connection) -> tuple[str, str] | None:
        row = conn.execute(
            "SELECT value_json, updated_at FROM user_settings WHERE key = 'memory_retention_policy'"
        ).fetchone()
        return (str(row[0]), str(row[1])) if row else None

    return cast(tuple[str, str] | None, await app.state.db_worker.execute(_op))


async def _seed_memory(app: FastAPI, *, content: str) -> str:
    rec = await app.state.storage_repo.insert_memory(
        category="preference",
        content=content,
        keywords_normalized=build_normalized_keywords(content, ["editor", "python"]),
        entities=["python"],
        is_pinned=False,
        confidence=0.95,
        sensitivity="normal",
    )
    return str(rec.id)


# ---------------------------------------------------------------------------
# 11.1 API, Schema, Route Ordering & Semantics Tests
# ---------------------------------------------------------------------------


def test_settings_api_defaults_partial_patch_validation_and_route_ordering(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = _build_app(tmp_path)
    caplog.set_level(logging.INFO)
    db_file_str = str(tmp_path)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        # 1. Auth & loopback security checks
        assert client.get("/api/v1/memories/settings").status_code == 401
        assert (
            client.patch("/api/v1/memories/settings", json={"memory_enabled": False}).status_code
            == 401
        )
        assert (
            client.get(
                "/api/v1/memories/settings",
                headers={
                    "Authorization": "Bearer invalid_token",
                    "X-Saarthi-Session-Id": _NORM_SID,
                },
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/api/v1/memories/settings",
                headers={**_NORM_HDR, "Host": "evil.example.com"},
            ).status_code
            == 403
        )

        # 2. Default policy GET returns established defaults WITHOUT creating a user_settings row
        get_default = client.get("/api/v1/memories/settings", headers=_NORM_HDR)
        assert get_default.status_code == 200
        default_data = get_default.json()
        assert default_data["memory_enabled"] is True
        assert default_data["memory_capture_mode"] == "ask"
        assert default_data["memory_retention_days"] == "unlimited"
        assert default_data["save_conversation_history"] is True
        assert default_data["conversation_retention_days"] == "90"
        _assert_valid_utc_iso(default_data["updated_at"])
        assert set(default_data.keys()) == {
            "memory_enabled",
            "memory_capture_mode",
            "memory_retention_days",
            "save_conversation_history",
            "conversation_retention_days",
            "updated_at",
        }
        assert asyncio.run(_read_raw_policy_row(app)) is None
        assert app.state.incognito_registry.active_lease_count == 0

        # 3. Single-field partial PATCH updates only that field and sets updated_at
        p1 = client.patch(
            "/api/v1/memories/settings",
            headers=_NORM_HDR,
            json={"memory_capture_mode": "auto_preferences"},
        )
        assert p1.status_code == 200
        p1_data = p1.json()
        assert p1_data["memory_enabled"] is True
        assert p1_data["memory_capture_mode"] == "auto_preferences"
        assert p1_data["memory_retention_days"] == "unlimited"
        assert p1_data["save_conversation_history"] is True
        assert p1_data["conversation_retention_days"] == "90"
        _assert_valid_utc_iso(p1_data["updated_at"])

        # Subsequent GET reflects persisted state & keeps updated_at unchanged
        g2 = client.get("/api/v1/memories/settings", headers=_NORM_HDR)
        assert g2.status_code == 200
        assert g2.json() == p1_data

        # 4. Multi-field partial PATCH preserves unspecified fields & advances updated_at
        p2 = client.patch(
            "/api/v1/memories/settings",
            headers=_NORM_HDR,
            json={"memory_enabled": False, "memory_retention_days": "30"},
        )
        assert p2.status_code == 200
        p2_data = p2.json()
        assert p2_data["memory_enabled"] is False
        assert p2_data["memory_capture_mode"] == "auto_preferences"
        assert p2_data["memory_retention_days"] == "30"
        assert p2_data["save_conversation_history"] is True
        assert p2_data["conversation_retention_days"] == "90"
        _assert_valid_utc_iso(p2_data["updated_at"])
        assert p2_data["updated_at"] >= p1_data["updated_at"]

        # 5. Strict validation rejects invalid PATCH payloads with 422 INVALID_SETTINGS_UPDATE
        invalid_payloads: list[object] = [
            {},
            {"memory_enabled": None},
            {"memory_capture_mode": None},
            {"unknown_field": True},
            {"memory_retrieval_enabled": False},
            {"memory_enabled": "true"},
            {"memory_enabled": 1},
            {"memory_enabled": 0},
            {"save_conversation_history": "false"},
            {"save_conversation_history": 1},
            {"memory_capture_mode": "always"},
            {"memory_retention_days": "7"},
            {"memory_retention_days": 30},
            {"conversation_retention_days": "forever"},
            ["not", "an", "object"],
        ]
        for bad in invalid_payloads:
            bad_res = client.patch("/api/v1/memories/settings", headers=_NORM_HDR, json=bad)
            assert bad_res.status_code == 422, f"Expected 422 for payload={bad!r}"
            assert bad_res.json()["detail"]["code"] == "INVALID_SETTINGS_UPDATE"

        # Invalid PATCH must not alter persisted policy or updated_at
        assert client.get("/api/v1/memories/settings", headers=_NORM_HDR).json() == p2_data
        assert app.state.incognito_registry.active_lease_count == 0

        # 6. Decision 1 & 3: disabling memory or shortening retention never deletes memories;
        # disabling memory disables retrieval, and manual_only preserves retrieval.
        mem_id = asyncio.run(_seed_memory(app, content="User prefers dark Python IDE themes."))
        assert asyncio.run(app.state.storage_repo.get_memory(mem_id)) is not None

        snap = app.state.incognito_registry.capture_session_snapshot(session_id=_NORM_SID)
        res_disabled = asyncio.run(
            app.state.memory_retriever.retrieve(
                RetrievalRequest(
                    request_id="req_ret_dis",
                    user_message="Which Python IDE theme do I prefer?",
                    session_snapshot=snap,
                )
            )
        )
        assert res_disabled.status == "disabled"
        assert res_disabled.retrieved_ids == []

        p3 = client.patch(
            "/api/v1/memories/settings",
            headers=_NORM_HDR,
            json={"memory_enabled": True, "memory_capture_mode": "manual_only"},
        )
        assert p3.status_code == 200
        assert asyncio.run(app.state.storage_repo.get_memory(mem_id)) is not None

        res_manual = asyncio.run(
            app.state.memory_retriever.retrieve(
                RetrievalRequest(
                    request_id="req_ret_man",
                    user_message="Which Python IDE theme do I prefer?",
                    session_snapshot=snap,
                )
            )
        )
        assert res_manual.status == "ok"
        assert mem_id in res_manual.retrieved_ids

        # 7. Route ordering check: dynamic /{memory_id} still works cleanly
        mem_get = client.get(f"/api/v1/memories/{mem_id}", headers=_NORM_HDR)
        assert mem_get.status_code == 200

    # Zero sensitive internals leaked in responses or logs
    dumped = json.dumps([default_data, p1_data, p2_data])
    logs = "\n".join(r.getMessage() for r in caplog.records)
    for forbidden in (_TOKEN, _APPROVAL_SECRET, db_file_str, "lease_seal", "registry_seal"):
        assert forbidden not in dumped
        assert forbidden not in logs


# ---------------------------------------------------------------------------
# 11.2 Corrupt Policy Tests (503 MEMORY_POLICY_UNAVAILABLE)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "corrupt_raw",
    [
        "{corrupted_json",
        "[true]",
        "true",
        json.dumps({"memory_capture_mode": "ask"}),
        json.dumps({"memory_enabled": "true"}),
        json.dumps({"memory_enabled": 1}),
        json.dumps({"memory_enabled": True, "save_conversation_history": "true"}),
        json.dumps({"memory_enabled": True, "memory_capture_mode": "invalid_mode"}),
        json.dumps({"memory_enabled": True, "unknown_extra_key": True}),
    ],
)
def test_corrupt_policy_fails_closed_with_503_without_mutating_row(
    tmp_path: Path,
    corrupt_raw: str,
) -> None:
    app = _build_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        asyncio.run(
            _seed_raw_policy_row(app, corrupt_raw, updated_at="2026-12-20T09:00:00.000000Z")
        )

        g_res = client.get("/api/v1/memories/settings", headers=_NORM_HDR)
        assert g_res.status_code == 503
        assert g_res.json()["detail"]["code"] == "MEMORY_POLICY_UNAVAILABLE"

        p_res = client.patch(
            "/api/v1/memories/settings",
            headers=_NORM_HDR,
            json={"memory_enabled": True},
        )
        assert p_res.status_code == 503
        assert p_res.json()["detail"]["code"] == "MEMORY_POLICY_UNAVAILABLE"

        # Corrupt DB row must remain untouched
        stored = asyncio.run(_read_raw_policy_row(app))
        assert stored == (corrupt_raw, "2026-12-20T09:00:00.000000Z")
        assert app.state.incognito_registry.active_lease_count == 0


# ---------------------------------------------------------------------------
# 11.3 Incognito Isolation Tests (Zero DB Calls Before Rejection)
# ---------------------------------------------------------------------------


def test_incognito_blocks_settings_get_and_patch_with_zero_sql_queries(tmp_path: Path) -> None:
    async def _run() -> None:
        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            db_calls = 0
            worker = app.state.db_worker
            orig_exec = worker.execute
            orig_tx = worker.execute_tx

            async def _spy_exec(fn: object) -> object:
                nonlocal db_calls
                db_calls += 1
                return await orig_exec(fn)

            async def _spy_tx(fn: object) -> object:
                nonlocal db_calls
                db_calls += 1
                return await orig_tx(fn)

            worker.execute = _spy_exec
            worker.execute_tx = _spy_tx

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                # Seed one baseline Normal setting first
                p0 = await client.patch(
                    "/api/v1/memories/settings",
                    headers=_NORM_HDR,
                    json={"memory_capture_mode": "manual_only"},
                )
                assert p0.status_code == 200
                baseline_calls = db_calls

                # Activate Incognito
                act = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert act.status_code == 201
                incog_sid = act.json()["session_id"]

                # GET /settings under Incognito -> 403 INCOGNITO_ACTIVE, 0 DB calls
                g_inc = await client.get(
                    "/api/v1/memories/settings",
                    headers={**_AUTH, "X-Saarthi-Session-Id": incog_sid},
                )
                assert g_inc.status_code == 403
                assert g_inc.json()["detail"]["code"] == "INCOGNITO_ACTIVE"

                # PATCH /settings under Incognito -> 403 INCOGNITO_PERSISTENCE_DENIED, 0 DB calls
                p_inc = await client.patch(
                    "/api/v1/memories/settings",
                    headers={**_AUTH, "X-Saarthi-Session-Id": incog_sid},
                    json={"memory_enabled": False},
                )
                assert p_inc.status_code == 403
                assert p_inc.json()["detail"]["code"] == "INCOGNITO_PERSISTENCE_DENIED"

                # Spoofing Normal session ID (even with X-Saarthi-Incognito: false) STILL rejected
                g_spoof = await client.get(
                    "/api/v1/memories/settings",
                    headers={**_NORM_HDR, "X-Saarthi-Incognito": "false"},
                )
                assert g_spoof.status_code == 403
                assert g_spoof.json()["detail"]["code"] == "INCOGNITO_ACTIVE"

                p_spoof = await client.patch(
                    "/api/v1/memories/settings",
                    headers={**_NORM_HDR, "X-Saarthi-Incognito": "false"},
                    json={"memory_enabled": False},
                )
                assert p_spoof.status_code == 403
                assert p_spoof.json()["detail"]["code"] == "INCOGNITO_PERSISTENCE_DENIED"

                # Missing or forged incog_ session ID rejected without touching DB
                assert (
                    await client.get("/api/v1/memories/settings", headers=_AUTH)
                ).status_code == 403
                assert (
                    await client.get(
                        "/api/v1/memories/settings",
                        headers={**_AUTH, "X-Saarthi-Session-Id": f"incog_{'a' * 32}"},
                    )
                ).status_code == 403

                assert db_calls == baseline_calls

                # End Incognito -> ended ID stays rejected, Normal sees intact value
                await client.delete(f"/api/v1/incognito-sessions/{incog_sid}", headers=_AUTH)
                assert (
                    await client.get(
                        "/api/v1/memories/settings",
                        headers={**_AUTH, "X-Saarthi-Session-Id": incog_sid},
                    )
                ).status_code == 403

                g_norm = await client.get("/api/v1/memories/settings", headers=_NORM_HDR)
                assert g_norm.status_code == 200
                assert g_norm.json()["memory_capture_mode"] == "manual_only"
                assert app.state.incognito_registry.active_lease_count == 0

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 11.4 Persistent Operation Admission Race Tests (Deterministic Barriers)
# ---------------------------------------------------------------------------


def test_race_a_incognito_wins_first_blocks_settings_before_db(tmp_path: Path) -> None:
    async def _run() -> None:
        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            before_lease = asyncio.Event()
            release_before_lease = asyncio.Event()
            orig_acquire = reg.acquire_persistent_lease
            db_queries = 0
            worker = app.state.db_worker
            orig_exec = worker.execute
            orig_tx = worker.execute_tx

            def _barrier_acquire(
                *,
                snapshot: SessionModeSnapshot,
                operation_type: PersistentOpType,
                operation_id: str | None = None,
            ) -> PersistentOperationLease:
                # Signal test once we are poised right at admission gate; Incognito activates first
                raise_after = not release_before_lease.is_set()
                if raise_after:
                    before_lease.set()
                return orig_acquire(
                    snapshot=snapshot,
                    operation_type=operation_type,
                    operation_id=operation_id,
                )

            # Pause get_settings before acquire_persistent_lease via service hook
            svc = app.state.memory_service
            orig_get_settings = svc.get_settings
            orig_update_settings = svc.update_settings

            async def _paused_get_settings(**kwargs: object) -> object:
                before_lease.set()
                await release_before_lease.wait()
                return await orig_get_settings(**kwargs)

            async def _paused_update_settings(*args: object, **kwargs: object) -> object:
                before_lease.set()
                await release_before_lease.wait()
                return await orig_update_settings(*args, **kwargs)

            async def _spy_exec(fn: object) -> object:
                nonlocal db_queries
                db_queries += 1
                return await orig_exec(fn)

            async def _spy_tx(fn: object) -> object:
                nonlocal db_queries
                db_queries += 1
                return await orig_tx(fn)

            reg.acquire_persistent_lease = _barrier_acquire  # type: ignore[method-assign]
            worker.execute = _spy_exec
            worker.execute_tx = _spy_tx

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                # Check both GET and PATCH when Incognito wins first
                svc.get_settings = _paused_get_settings
                get_task = asyncio.create_task(
                    client.get("/api/v1/memories/settings", headers=_NORM_HDR)
                )
                await asyncio.wait_for(before_lease.wait(), timeout=2.0)

                act_res = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert act_res.status_code == 201
                incog_sid = act_res.json()["session_id"]

                release_before_lease.set()
                g_out = await asyncio.wait_for(get_task, timeout=2.0)
                assert g_out.status_code == 403
                assert g_out.json()["detail"]["code"] == "INCOGNITO_ACTIVE"
                assert db_queries == 0

                # Reset to Normal and repeat for PATCH
                await client.delete(f"/api/v1/incognito-sessions/{incog_sid}", headers=_AUTH)
                before_lease.clear()
                release_before_lease.clear()
                svc.update_settings = _paused_update_settings

                patch_task = asyncio.create_task(
                    client.patch(
                        "/api/v1/memories/settings",
                        headers=_NORM_HDR,
                        json={"memory_enabled": False},
                    )
                )
                await asyncio.wait_for(before_lease.wait(), timeout=2.0)

                act_res2 = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert act_res2.status_code == 201
                release_before_lease.set()

                p_out = await asyncio.wait_for(patch_task, timeout=2.0)
                assert p_out.status_code == 403
                assert p_out.json()["detail"]["code"] == "INCOGNITO_PERSISTENCE_DENIED"
                assert db_queries == 0
                assert reg.active_lease_count == 0

    asyncio.run(_run())


def test_race_b_settings_admission_wins_first_drains_before_incognito(tmp_path: Path) -> None:
    async def _run() -> None:
        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            repo: StorageRepository = app.state.storage_repo
            orig_update_tx = repo.update_setting_atomic_with_lease

            patch_admitted_in_flight = asyncio.Event()
            allow_patch_commit = asyncio.Event()
            timeline: list[str] = []

            async def _paused_update_tx(
                key: str,
                *,
                lease: PersistentOperationLease,
                merge_fn: Callable[[str | None], str],
            ) -> tuple[str, str]:
                timeline.append("patch_admitted_enter")
                patch_admitted_in_flight.set()
                await allow_patch_commit.wait()
                res = await orig_update_tx(key, lease=lease, merge_fn=merge_fn)
                timeline.append("patch_tx_committed")
                return res

            repo.update_setting_atomic_with_lease = _paused_update_tx  # type: ignore[method-assign]

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                patch_task = asyncio.create_task(
                    client.patch(
                        "/api/v1/memories/settings",
                        headers=_NORM_HDR,
                        json={"memory_enabled": False},
                    )
                )
                await asyncio.wait_for(patch_admitted_in_flight.wait(), timeout=2.0)
                assert reg.active_lease_count == 1

                # Start Incognito activation: mark pending, stay Normal, block admissions
                incog_task = asyncio.create_task(
                    client.post("/api/v1/incognito-sessions", headers=_AUTH)
                )
                # Deterministically yield once until pending activation registers
                while not reg.is_incognito_activation_pending:
                    await asyncio.sleep(0)
                assert reg.current_mode == "normal"
                assert not incog_task.done()

                # New settings GET while Incognito pending fails closed immediately (no DB)
                blocked_get = await client.get("/api/v1/memories/settings", headers=_NORM_HDR)
                assert blocked_get.status_code == 403
                assert blocked_get.json()["detail"]["code"] == "INCOGNITO_ACTIVE"

                # Release admitted PATCH -> completes TX, releases lease -> Incognito completes
                allow_patch_commit.set()
                patch_res = await asyncio.wait_for(patch_task, timeout=2.0)
                incog_res = await asyncio.wait_for(incog_task, timeout=2.0)

                assert patch_res.status_code == 200
                assert patch_res.json()["memory_enabled"] is False
                assert incog_res.status_code == 201
                assert app.state.incognito_registry.current_mode == "incognito"
                assert reg.active_lease_count == 0
                assert timeline == ["patch_admitted_enter", "patch_tx_committed"]

                # After Incognito ends, Normal GET sees the committed PATCH value
                await client.delete(
                    f"/api/v1/incognito-sessions/{incog_res.json()['session_id']}",
                    headers=_AUTH,
                )
                g_after = await client.get("/api/v1/memories/settings", headers=_NORM_HDR)
                assert g_after.status_code == 200
                assert g_after.json()["memory_enabled"] is False

    asyncio.run(_run())


def test_race_c_concurrent_leases_drain_before_single_incognito_transition(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            snap = reg.capture_session_snapshot(session_id=_NORM_SID)
            l1 = reg.acquire_persistent_lease(snapshot=snap, operation_type="settings_read")
            l2 = reg.acquire_persistent_lease(snapshot=snap, operation_type="settings_write")
            assert reg.active_lease_count == 2

            # Start two concurrent Incognito activations; both wait while pending blocks new leases
            t_act1 = asyncio.create_task(
                reg.activate_incognito_session_async(presented_auth_token=_TOKEN, idempotent=True)
            )
            t_act2 = asyncio.create_task(
                reg.activate_incognito_session_async(presented_auth_token=_TOKEN, idempotent=True)
            )
            while not reg.is_incognito_activation_pending:
                await asyncio.sleep(0)

            # 3rd admission must fail immediately
            with pytest.raises(StorageAccessDeniedError):
                reg.acquire_persistent_lease(snapshot=snap, operation_type="settings_read")

            # Releasing only 1st lease keeps Incognito waiting in Normal mode
            assert reg.release_persistent_lease(l1) is True
            assert reg.active_lease_count == 1
            assert reg.current_mode == "normal"

            # Releasing 2nd lease allows exactly one Incognito creation
            assert reg.release_persistent_lease(l2) is True
            r1, r2 = await asyncio.wait_for(asyncio.gather(t_act1, t_act2), timeout=2.0)
            assert sum(1 for r in (r1, r2) if r.created) == 1
            assert r1.context.session_id == r2.context.session_id
            assert r1.generation == r2.generation == 1
            assert reg.active_lease_count == 0
            assert reg.is_incognito_activation_pending is False

    asyncio.run(_run())


def test_race_d_activation_timeout_and_cancel_roll_back_cleanly(tmp_path: Path) -> None:
    async def _run() -> None:
        app = _build_app(tmp_path, drain_timeout_seconds=0.05)
        async with app.router.lifespan_context(app):
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            old_snap = reg.capture_session_snapshot(session_id=_NORM_SID)
            held_lease = reg.acquire_persistent_lease(
                snapshot=old_snap,
                operation_type="settings_write",
            )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                # Timeout returns 503 INCOGNITO_ACTIVATION_TIMEOUT and rolls back pending state
                timeout_res = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert timeout_res.status_code == 503
                assert timeout_res.json()["detail"]["code"] == "INCOGNITO_ACTIVATION_TIMEOUT"
                assert reg.is_incognito_activation_pending is False
                assert reg.current_mode == "normal"

                # Cancellation during pending activation also rolls back pending state cleanly
                cancel_task = asyncio.create_task(
                    reg.activate_incognito_session_async(
                        presented_auth_token=_TOKEN,
                        drain_timeout_seconds=2.0,
                    )
                )
                while not reg.is_incognito_activation_pending:
                    await asyncio.sleep(0)
                cancel_task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await cancel_task
                assert reg.is_incognito_activation_pending is False

                # Release lease -> Incognito activates; older snapshots stay invalid
                assert reg.release_persistent_lease(held_lease) is True
                ok_res = await client.post("/api/v1/incognito-sessions", headers=_AUTH)
                assert ok_res.status_code == 201
                await client.delete(
                    f"/api/v1/incognito-sessions/{ok_res.json()['session_id']}",
                    headers=_AUTH,
                )
                assert reg.is_snapshot_valid_for_persistence(old_snap) is False

                # Also verify direct StorageBusyError when unit caller waits past timeout
                new_snap = reg.capture_session_snapshot(session_id=_NORM_SID)
                held2 = reg.acquire_persistent_lease(
                    snapshot=new_snap, operation_type="settings_read"
                )
                with pytest.raises(StorageBusyError):
                    await reg.activate_incognito_session_async(
                        presented_auth_token=_TOKEN,
                        drain_timeout_seconds=0.05,
                    )
                reg.release_persistent_lease(held2)

    asyncio.run(_run())


def test_race_e_shutdown_drains_admitted_settings_operation_before_db_close(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        app = _build_app(tmp_path)
        timeline: list[str] = []
        worker = app.state.db_worker
        orig_close = worker.close

        async def _spy_close(timeout_seconds: float = 5.0) -> None:
            timeline.append("db_close_enter")
            await orig_close(timeout_seconds=timeout_seconds)
            timeline.append("db_close_exit")

        worker.close = _spy_close

        async with app.router.lifespan_context(app):
            repo: StorageRepository = app.state.storage_repo
            orig_update = repo.update_setting_atomic_with_lease
            entered = asyncio.Event()
            release = asyncio.Event()

            async def _paused_update(
                key: str,
                *,
                lease: PersistentOperationLease,
                merge_fn: Callable[[str | None], str],
            ) -> tuple[str, str]:
                timeline.append("settings_tx_enter")
                entered.set()
                await release.wait()
                try:
                    res = await orig_update(key, lease=lease, merge_fn=merge_fn)
                    timeline.append("settings_tx_committed")
                    return res
                finally:
                    timeline.append("settings_tx_exit")

            repo.update_setting_atomic_with_lease = _paused_update  # type: ignore[method-assign]

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                patch_task = asyncio.create_task(
                    client.patch(
                        "/api/v1/memories/settings",
                        headers=_NORM_HDR,
                        json={"memory_retention_days": "90"},
                    )
                )
                await asyncio.wait_for(entered.wait(), timeout=2.0)

                shut_task = asyncio.create_task(
                    client.post("/api/v1/system/shutdown", headers=_AUTH)
                )
                while app.state.accepting_requests:
                    await asyncio.sleep(0)

                # New admission during shutdown fails closed
                snap = app.state.incognito_registry.capture_session_snapshot if False else None
                _ = snap
                rejected = await client.get("/api/v1/memories/settings", headers=_NORM_HDR)
                assert rejected.status_code == 503
                assert "db_close_enter" not in timeline

                release.set()
                patch_res, shut_res = await asyncio.wait_for(
                    asyncio.gather(patch_task, shut_task), timeout=2.0
                )
                # Since PATCH had not started SQLite TX yet when shutdown began, it fails closed
                # without writing, yet DbWorker stays open until the handler unwinds completely.
                assert patch_res.status_code == 503
                assert patch_res.json()["detail"]["code"] == "SERVICE_SHUTTING_DOWN"
                assert shut_res.status_code == 200
                assert timeline.index("settings_tx_exit") < timeline.index("db_close_enter")
                assert app.state.incognito_registry.active_lease_count == 0
                assert app.state.active_operations.active_count == 0

    asyncio.run(_run())


def test_race_f_incognito_vs_shutdown_concurrency_has_no_deadlock_or_leaks(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            reg: IncognitoSessionRegistry = app.state.incognito_registry
            snap = reg.capture_session_snapshot(session_id=_NORM_SID)
            held = reg.acquire_persistent_lease(snapshot=snap, operation_type="settings_write")

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                incog_task = asyncio.create_task(
                    client.post("/api/v1/incognito-sessions", headers=_AUTH)
                )
                while not reg.is_incognito_activation_pending:
                    await asyncio.sleep(0)

                shut_task = asyncio.create_task(
                    client.post("/api/v1/system/shutdown", headers=_AUTH)
                )
                incog_res, shut_res = await asyncio.wait_for(
                    asyncio.gather(incog_task, shut_task), timeout=2.0
                )
                reg.release_persistent_lease(held)

                # Shutdown wakes activation waiter cleanly without deadlock; shutdown wins
                assert shut_res.status_code == 200
                assert incog_res.status_code == 503
                assert reg.active_lease_count == 0
                assert reg.is_incognito_activation_pending is False

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 11.5 Atomic PATCH, Concurrency, Rollback & Secret-Guard Tests
# ---------------------------------------------------------------------------


def test_concurrent_disjoint_patch_preserves_both_updates_and_rollback_safety(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        app = _build_app(tmp_path)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as client:
                # 1. Disjoint concurrent PATCH A + PATCH B preserve both fields
                r_a, r_b = await asyncio.gather(
                    client.patch(
                        "/api/v1/memories/settings",
                        headers=_NORM_HDR,
                        json={"memory_enabled": False},
                    ),
                    client.patch(
                        "/api/v1/memories/settings",
                        headers=_NORM_HDR,
                        json={"memory_retention_days": "30"},
                    ),
                )
                assert r_a.status_code == 200
                assert r_b.status_code == 200

                final_get = await client.get("/api/v1/memories/settings", headers=_NORM_HDR)
                assert final_get.status_code == 200
                final_data = final_get.json()
                assert final_data["memory_enabled"] is False
                assert final_data["memory_retention_days"] == "30"
                assert final_data["memory_capture_mode"] == "ask"
                prev_ts = final_data["updated_at"]

                # 2. Same-field concurrent updates serialize cleanly to one valid value
                s1, s2 = await asyncio.gather(
                    client.patch(
                        "/api/v1/memories/settings",
                        headers=_NORM_HDR,
                        json={"memory_capture_mode": "manual_only"},
                    ),
                    client.patch(
                        "/api/v1/memories/settings",
                        headers=_NORM_HDR,
                        json={"memory_capture_mode": "auto_preferences"},
                    ),
                )
                assert s1.status_code == 200 and s2.status_code == 200
                after_same = (
                    await client.get("/api/v1/memories/settings", headers=_NORM_HDR)
                ).json()
                assert after_same["memory_capture_mode"] in ("manual_only", "auto_preferences")
                ts_before_fail = after_same["updated_at"]
                assert ts_before_fail >= prev_ts

                # 3. DB failure during PATCH rolls back cleanly & releases lease
                repo: StorageRepository = app.state.storage_repo
                orig_tx = repo.update_setting_atomic_with_lease

                async def _failing_tx(
                    key: str,
                    *,
                    lease: PersistentOperationLease,
                    merge_fn: Callable[[str | None], str],
                ) -> tuple[str, str]:
                    raise StorageError("Simulated sqlite write failure.")

                repo.update_setting_atomic_with_lease = _failing_tx  # type: ignore[method-assign]
                fail_res = await client.patch(
                    "/api/v1/memories/settings",
                    headers=_NORM_HDR,
                    json={"save_conversation_history": False},
                )
                assert fail_res.status_code == 503
                assert fail_res.json()["detail"]["code"] == "STORAGE_ERROR"
                assert app.state.incognito_registry.active_lease_count == 0
                repo.update_setting_atomic_with_lease = orig_tx  # type: ignore[method-assign]

                after_fail = (
                    await client.get("/api/v1/memories/settings", headers=_NORM_HDR)
                ).json()
                assert after_fail == after_same

                # 4. Secret guard remains active inside atomic setting TX
                reg: IncognitoSessionRegistry = app.state.incognito_registry
                snap = reg.capture_session_snapshot(session_id=_NORM_SID)
                lease = reg.acquire_persistent_lease(snapshot=snap, operation_type="settings_write")
                try:
                    with pytest.raises(SecretStorageRejectedError):
                        await repo.update_setting_atomic_with_lease(
                            "memory_retention_policy",
                            lease=lease,
                            merge_fn=lambda _raw: "AIza" + "SyB9xMockSecretKeyValue123456",
                        )
                finally:
                    reg.release_persistent_lease(lease)
                assert app.state.incognito_registry.active_lease_count == 0

                # 5. MemoryService strict parsing rollback sanity
                await _seed_raw_policy_row(
                    app, "{corrupt_before_tx", updated_at="2026-12-20T01:00:00.000000Z"
                )
                with pytest.raises(MemoryPolicyUnavailableError):
                    await client.patch(
                        "/api/v1/memories/settings",
                        headers=_NORM_HDR,
                        json={"memory_enabled": True},
                    ) if False else await app.state.memory_service.get_settings(
                        session_id=_NORM_SID
                    )
                assert await _read_raw_policy_row(app) == (
                    "{corrupt_before_tx",
                    "2026-12-20T01:00:00.000000Z",
                )

    asyncio.run(_run())
