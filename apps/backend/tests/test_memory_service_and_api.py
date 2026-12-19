"""Integration & security tests for Phase 6 Stage 4 Memory Service & CRUD API."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from pathlib import Path

from app.ai.mock_provider import MockAIProvider
from app.core.config import AppSettings
from app.main import create_app
from app.memory.schemas import MemoryRetentionPolicy
from app.memory.service import MemoryService
from app.storage.incognito import IncognitoSessionRegistry
from app.storage.repository import StorageRepository
from fastapi import FastAPI
from fastapi.testclient import TestClient

_TOKEN = "f" * 64
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}
_CREATE_HEADERS = {
    **_AUTH,
    "X-Saarthi-Memory-Action": "user_confirmed",
}


def _build_real_sqlite_app(tmp_path: Path) -> FastAPI:
    settings = AppSettings(ai_provider="mock", data_dir=str(tmp_path))
    return create_app(
        settings=settings,
        provider_override=MockAIProvider(chunk_delay_seconds=0),
        auth_token_override=_TOKEN,
    )


def _valid_payload(
    *,
    category: str = "preference",
    content: str = "Prefer short Hinglish replies for engineering notes.",
    source_conversation_id: str | None = None,
    sensitive_consent: bool = False,
) -> dict[str, object]:
    body: dict[str, object] = {
        "category": category,
        "content": content,
        "entities": ["Saarthi", "Notes"],
        "is_pinned": category == "preference",
        "confidence": 0.95,
        "authorization": {
            "approval_source": "user_confirmed",
            "explicit_user_confirmed": True,
            "sensitive_consent_acknowledged": sensitive_consent,
        },
    }
    if source_conversation_id is not None:
        body["source_conversation_id"] = source_conversation_id
    return body


def test_memory_crud_categories_update_provenance_and_delete(tmp_path: Path) -> None:
    app = _build_real_sqlite_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        repo: StorageRepository = app.state.storage_repo
        conv = asyncio.run(repo.create_conversation(title="Project Planning"))

        # Test all Stage 4 categories including human-readable labels & canonical slugs
        categories = [
            ("Preference", "preference", "Always format terminal guides with copy-ready steps."),
            ("Personal Context", "personal_context", "User lives in Bengaluru and commutes early."),
            (
                "Project Context",
                "project_context",
                "Building Saarthi desktop assistant on Windows 11.",
            ),
            ("Goal", "goal", "Ship commercial v1.0 release with strong security guarantees."),
            ("Fact", "fact", "Developer workstation has 8 GB RAM and Ryzen 5 CPU."),
            ("Workflow", "workflow", "Run validate.ps1 before opening any pull request."),
            ("Other", "other", "Favorite masala chai recipe uses crushed ginger and cardamom."),
        ]

        created_ids: list[str] = []
        for raw_cat, expected_cat, text in categories:
            res = client.post(
                "/api/v1/memories",
                headers=_CREATE_HEADERS,
                json=_valid_payload(
                    category=raw_cat,
                    content=text,
                    source_conversation_id=conv.id,
                ),
            )
            assert res.status_code == 201
            data = res.json()
            assert data["category"] == expected_cat
            assert data["content"] == text
            assert data["provenance"]["source_conversation_id"] == conv.id
            assert data["provenance"]["approval_source"] == "user_confirmed"
            created_ids.append(data["id"])

        target_id = created_ids[2]
        fetched = client.get(f"/api/v1/memories/{target_id}", headers=_AUTH)
        assert fetched.status_code == 200
        assert fetched.json()["id"] == target_id

        # Update preserves immutable provenance and updates updated_at + FTS5
        before_updated = fetched.json()["updated_at"]
        time.sleep(0.01)
        patched = client.patch(
            f"/api/v1/memories/{target_id}",
            headers=_AUTH,
            json={
                "content": "Building Saarthi AI assistant using Electron and FastAPI.",
                "is_pinned": True,
            },
        )
        assert patched.status_code == 200
        pdata = patched.json()
        assert pdata["content"] == "Building Saarthi AI assistant using Electron and FastAPI."
        assert pdata["is_pinned"] is True
        assert pdata["updated_at"] != before_updated
        assert pdata["provenance"]["source_conversation_id"] == conv.id
        assert pdata["provenance"]["approval_source"] == "user_confirmed"

        # Old token ('Windows') must be gone after UPDATE; new token ('FastAPI') found
        assert (
            client.post("/api/v1/memories/search", headers=_AUTH, json={"query": "FastAPI"}).json()[
                "total_returned"
            ]
            == 1
        )
        old_search = client.post(
            "/api/v1/memories/search",
            headers=_AUTH,
            json={"query": "Windows", "category": "project_context"},
        ).json()
        assert old_search["total_returned"] == 0

        # Unknown IDs -> 404; Extra forbidden provenance update -> 422
        assert client.get("/api/v1/memories/mem_missing_999", headers=_AUTH).status_code == 404
        assert (
            client.patch(
                "/api/v1/memories/mem_missing_999",
                headers=_AUTH,
                json={"content": "Nope"},
            ).status_code
            == 404
        )
        assert (
            client.patch(
                f"/api/v1/memories/{target_id}",
                headers=_AUTH,
                json={"source_conversation_id": "conv_tamper"},
            ).status_code
            == 422
        )

        # Delete -> 200, second delete -> 404, FTS5 hit removed
        deleted = client.delete(f"/api/v1/memories/{target_id}", headers=_AUTH)
        assert deleted.status_code == 200
        assert deleted.json() == {"id": target_id, "deleted": True}
        assert client.delete(f"/api/v1/memories/{target_id}", headers=_AUTH).status_code == 404
        assert (
            client.post(
                "/api/v1/memories/search",
                headers=_AUTH,
                json={"query": "FastAPI", "category": "project_context"},
            ).json()["total_returned"]
            == 0
        )


def test_hinglish_devanagari_search_pagination_filtering_and_duplicates(tmp_path: Path) -> None:
    app = _build_real_sqlite_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        samples = [
            ("fact", "Kal subah 10 baje laptop budget review meeting hai."),
            ("goal", "मुझे अपने नए प्रोजेक्ट के लिए साफ़ बजट बनाना है।"),
            ("preference", "Reply in concise Hinglish bullets for daily planning."),
            ("workflow", "Always archive old meeting notes every Sunday evening."),
        ]
        for cat, content in samples:
            r = client.post(
                "/api/v1/memories",
                headers=_CREATE_HEADERS,
                json=_valid_payload(category=cat, content=content),
            )
            assert r.status_code == 201

        # Duplicate normalized text in same category rejected cleanly with 409
        dup = client.post(
            "/api/v1/memories",
            headers=_CREATE_HEADERS,
            json=_valid_payload(
                category="fact",
                content="  kal   subah 10 baje laptop budget review meeting hai. ",
            ),
        )
        assert dup.status_code == 409
        assert dup.json()["detail"]["code"] == "DUPLICATE_MEMORY"

        # Bilingual Hinglish / English / Devanagari FTS5 recall
        s_tomorrow = client.post(
            "/api/v1/memories/search", headers=_AUTH, json={"query": "tomorrow"}
        ).json()
        assert s_tomorrow["total_returned"] >= 1
        assert "Kal subah" in s_tomorrow["items"][0]["memory"]["content"]
        assert s_tomorrow["items"][0]["relevance_score"] > 0

        s_devanagari = client.post(
            "/api/v1/memories/search", headers=_AUTH, json={"query": "बजट"}
        ).json()
        assert s_devanagari["total_returned"] >= 1

        s_kharcha = client.post(
            "/api/v1/memories/search", headers=_AUTH, json={"query": "kharcha"}
        ).json()
        assert s_kharcha["total_returned"] >= 2

        # Pagination + category filtering
        p1 = client.get("/api/v1/memories?page=1&page_size=2", headers=_AUTH).json()
        p2 = client.get("/api/v1/memories?page=2&page_size=2", headers=_AUTH).json()
        assert p1["total"] == 4
        assert p1["total_pages"] == 2
        assert len(p1["items"]) == 2
        assert len(p2["items"]) == 2
        assert p1["items"][0]["id"] != p2["items"][0]["id"]

        filtered = client.get("/api/v1/memories?category=Goal", headers=_AUTH).json()
        assert filtered["total"] == 1
        assert filtered["items"][0]["category"] == "goal"


def test_memory_security_auth_consent_secrets_sensitive_sqli_and_incognito(tmp_path: Path) -> None:
    app = _build_real_sqlite_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        # 1. Authentication failures on protected routes
        assert client.get("/api/v1/memories").status_code == 401
        assert (
            client.post(
                "/api/v1/memories",
                headers={"Authorization": "Bearer wrong"},
                json=_valid_payload(),
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/api/v1/memories",
                headers={**_AUTH, "Host": "evil.example"},
            ).status_code
            == 403
        )

        # 2. Permanent create rejects JSON boolean WITHOUT trusted Main action header
        no_main_hdr = client.post("/api/v1/memories", headers=_AUTH, json=_valid_payload())
        assert no_main_hdr.status_code == 403
        assert no_main_hdr.json()["detail"]["code"] == "MISSING_MAIN_AUTHORIZATION"

        # Auto-preference rejected under default Ask Before Saving mode
        auto_rejected = client.post(
            "/api/v1/memories",
            headers={**_AUTH, "X-Saarthi-Memory-Action": "auto_preference"},
            json={
                "category": "preference",
                "content": "Prefer concise answers.",
                "authorization": {
                    "approval_source": "auto_preference",
                    "explicit_user_confirmed": False,
                },
            },
        )
        assert auto_rejected.status_code == 403

        # Invalid source_conversation_id rejected with 422
        bad_conv = client.post(
            "/api/v1/memories",
            headers=_CREATE_HEADERS,
            json=_valid_payload(source_conversation_id="conv_does_not_exist"),
        )
        assert bad_conv.status_code == 422
        assert bad_conv.json()["detail"]["code"] == "INVALID_SOURCE_CONVERSATION"

        # 3. Secret & sensitive-content guards
        dummy_key = "AIza" + "SyMockMemorySecretKey123456"
        dummy_pem = "-----BEGIN " + "RSA PRIVATE KEY-----"
        for secret_text in (
            f"Store my Gemini key {dummy_key}",
            f"Bearer {'x' * 24}",
            "my password = TopSecretPassword123!",
            dummy_pem,
        ):
            r = client.post(
                "/api/v1/memories",
                headers=_CREATE_HEADERS,
                json=_valid_payload(category="other", content=secret_text),
            )
            assert r.status_code == 422
            assert r.json()["detail"]["code"] == "SECRET_DETECTED"

        # Sensitive medical/financial info blocked without explicit sensitive_consent_acknowledged
        med_no_consent = client.post(
            "/api/v1/memories",
            headers=_CREATE_HEADERS,
            json=_valid_payload(
                category="personal_context",
                content="User blood group and prescription notes for asthma.",
                sensitive_consent=False,
            ),
        )
        assert med_no_consent.status_code == 422
        assert med_no_consent.json()["detail"]["code"] == "SENSITIVE_CONTENT_CONSENT_REQUIRED"

        med_with_consent = client.post(
            "/api/v1/memories",
            headers=_CREATE_HEADERS,
            json=_valid_payload(
                category="personal_context",
                content="User prefers reminder for asthma prescription refill.",
                sensitive_consent=True,
            ),
        )
        assert med_with_consent.status_code == 201
        valid_id = med_with_consent.json()["id"]

        # 4. SQL injection attempts never execute SQL or crash FTS5
        sqli_create = client.post(
            "/api/v1/memories",
            headers=_CREATE_HEADERS,
            json=_valid_payload(category="fact", content="'; DROP TABLE memory_items; --"),
        )
        assert sqli_create.status_code == 201
        sqli_search = client.post(
            "/api/v1/memories/search",
            headers=_AUTH,
            json={"query": "' OR 1=1; DROP TABLE memory_items; --"},
        )
        assert sqli_search.status_code == 200
        assert client.get(f"/api/v1/memories/{valid_id}", headers=_AUTH).status_code == 200

        # 5. Incognito enforcement (server-registered AND spoofed headers/prefixes fail closed)
        reg: IncognitoSessionRegistry = app.state.incognito_registry
        incog_ctx = reg.register_incognito_session(presented_auth_token=_TOKEN)
        incog_hdrs = {**_CREATE_HEADERS, "X-Saarthi-Session-Id": incog_ctx.session_id}

        assert (
            client.post("/api/v1/memories", headers=incog_hdrs, json=_valid_payload()).status_code
            == 403
        )
        assert client.get("/api/v1/memories", headers=incog_hdrs).status_code == 403
        assert client.get(f"/api/v1/memories/{valid_id}", headers=incog_hdrs).status_code == 403
        assert (
            client.patch(
                f"/api/v1/memories/{valid_id}",
                headers=incog_hdrs,
                json={"content": "Tamper"},
            ).status_code
            == 403
        )
        assert client.delete(f"/api/v1/memories/{valid_id}", headers=incog_hdrs).status_code == 403
        assert (
            client.post(
                "/api/v1/memories/search",
                headers=incog_hdrs,
                json={"query": "asthma"},
            ).status_code
            == 403
        )

        # Spoofed incog_ prefix and X-Saarthi-Incognito headers must also fail closed 403
        assert (
            client.get(
                "/api/v1/memories",
                headers={**_AUTH, "X-Saarthi-Session-Id": "incog_spoof_999"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/memories/search",
                headers={**_AUTH, "X-Saarthi-Incognito": "true"},
                json={"query": "asthma"},
            ).status_code
            == 403
        )

        # 6. Disabled memory policy enforces deny cleanly
        svc: MemoryService = app.state.memory_service
        asyncio.run(svc.set_retention_policy(MemoryRetentionPolicy(memory_enabled=False)))
        disabled_create = client.post(
            "/api/v1/memories",
            headers=_CREATE_HEADERS,
            json=_valid_payload(category="fact", content="Should fail when memory disabled"),
        )
        assert disabled_create.status_code == 403
        assert disabled_create.json()["detail"]["code"] == "MEMORY_DISABLED"


def test_shutdown_blocks_subsequent_memory_requests(tmp_path: Path) -> None:
    app = _build_real_sqlite_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post("/api/v1/system/shutdown", headers=_AUTH).status_code == 200
        res = client.get("/api/v1/memories", headers=_AUTH)
        assert res.status_code == 503


def test_stage4_memory_api_performance_10k_records_and_concurrency(tmp_path: Path) -> None:
    app = _build_real_sqlite_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        # Measure API CRUD latencies
        t0 = time.perf_counter()
        c_res = client.post(
            "/api/v1/memories",
            headers=_CREATE_HEADERS,
            json=_valid_payload(
                category="preference",
                content="Always benchmark latency cleanly on 8 GB Windows hardware.",
            ),
        )
        assert c_res.status_code == 201
        api_create_ms = (time.perf_counter() - t0) * 1000.0
        mid = c_res.json()["id"]

        # Seed 9,999 rows into SQLite directly through DbWorker to simulate 10,000-record scale
        worker = app.state.db_worker

        def _seed_10k(conn: sqlite3.Connection) -> None:
            rows = [
                (
                    f"mem_s4_{i}",
                    "project_context" if i % 2 == 0 else "fact",
                    f"Engineering milestone {i} tracking SQLite FTS5 pagination performance.",
                    f"engineering milestone {i} sqlite fts5 pagination performance",
                    "[]",
                    None,
                    None,
                    0,
                    0.9,
                    "normal",
                    "active",
                    "manual",
                    None,
                    None,
                    "2026-12-19T00:00:00Z",
                    "2026-12-19T00:00:00Z",
                    None,
                )
                for i in range(9999)
            ]
            conn.executemany(
                "INSERT INTO memory_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )

        asyncio.run(worker.execute_tx(_seed_10k))

        t_get = time.perf_counter()
        assert client.get(f"/api/v1/memories/{mid}", headers=_AUTH).status_code == 200
        api_get_ms = (time.perf_counter() - t_get) * 1000.0

        t_page = time.perf_counter()
        page_res = client.get("/api/v1/memories?page=50&page_size=25", headers=_AUTH)
        assert page_res.status_code == 200
        assert page_res.json()["total"] == 10000
        api_page_10k_ms = (time.perf_counter() - t_page) * 1000.0

        t_search = time.perf_counter()
        search_res = client.post(
            "/api/v1/memories/search",
            headers=_AUTH,
            json={"query": "SQLite pagination hardware", "limit": 10},
        )
        assert search_res.status_code == 200
        assert search_res.json()["total_returned"] == 10
        api_search_10k_ms = (time.perf_counter() - t_search) * 1000.0

        t_upd = time.perf_counter()
        assert (
            client.patch(
                f"/api/v1/memories/{mid}",
                headers=_AUTH,
                json={"content": "Updated benchmark preference entry cleanly."},
            ).status_code
            == 200
        )
        api_update_ms = (time.perf_counter() - t_upd) * 1000.0

        t_del = time.perf_counter()
        assert client.delete(f"/api/v1/memories/{mid}", headers=_AUTH).status_code == 200
        api_delete_ms = (time.perf_counter() - t_del) * 1000.0

        # Concurrent Service calls against DbWorker
        svc: MemoryService = app.state.memory_service

        async def _concurrent_reads() -> list[MemoryListResponse]:
            return await asyncio.gather(
                *[svc.list_memories(page=i + 1, page_size=10) for i in range(15)]
            )

        from app.memory.schemas import MemoryListResponse

        conc_results = asyncio.run(_concurrent_reads())
        assert len(conc_results) == 15
        assert all(r.total == 9999 for r in conc_results)

        print(
            f"\n[STAGE4_BENCH] create={api_create_ms:.2f}ms get={api_get_ms:.2f}ms "
            f"update={api_update_ms:.2f}ms delete={api_delete_ms:.2f}ms "
            f"page50_10k={api_page_10k_ms:.2f}ms search_10k={api_search_10k_ms:.2f}ms"
        )
        assert api_page_10k_ms < 250.0
        assert api_search_10k_ms < 250.0
