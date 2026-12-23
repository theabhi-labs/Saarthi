"""Integration & adversarial security tests for Phase 6 Stage 4 Memory Service & CRUD API."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.ai.mock_provider import MockAIProvider
from app.core.config import AppSettings
from app.main import create_app
from app.memory.approval import (
    canonical_create_payload_hash,
    canonical_delete_payload_hash,
    canonical_update_payload_hash,
    issue_approval_header,
)
from app.memory.schemas import (
    MemoryCreateRequest,
    MemoryListResponse,
    MemoryRetentionPolicy,
    MemoryUpdateRequest,
)
from app.memory.service import MemoryService
from app.storage.incognito import IncognitoSessionRegistry
from app.storage.repository import StorageRepository
from fastapi import FastAPI
from fastapi.testclient import TestClient

_TOKEN = "f" * 64
_APPROVAL_SECRET = "a" * 64
_SESSION_ID = "main_test_session_01"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}
_SESSION_HDR = {"X-Saarthi-Session-Id": _SESSION_ID}


def _build_real_sqlite_app(tmp_path: Path, *, approval_ttl_seconds: int = 60) -> FastAPI:
    settings = AppSettings(
        ai_provider="mock",
        data_dir=str(tmp_path),
        memory_approval_ttl_seconds=approval_ttl_seconds,
    )
    return create_app(
        settings=settings,
        provider_override=MockAIProvider(chunk_delay_seconds=0),
        auth_token_override=_TOKEN,
        approval_secret_override=_APPROVAL_SECRET,
    )


def _valid_payload(
    *,
    category: str = "preference",
    content: str = "Prefer short Hinglish replies for engineering notes.",
    source_conversation_id: str | None = None,
    source_message_id: str | None = None,
    sensitive_consent: bool = False,
    explicit_user_confirmed: bool = False,
    expires_at: str | None = None,
    approval_source: str = "user_confirmed",
) -> dict[str, object]:
    body: dict[str, object] = {
        "category": category,
        "content": content,
        "entities": ["Saarthi", "Notes"],
        "is_pinned": category == "preference",
        "confidence": 0.95,
        "authorization": {
            "approval_source": approval_source,
            "explicit_user_confirmed": explicit_user_confirmed,
            "sensitive_consent_acknowledged": sensitive_consent,
        },
    }
    if source_conversation_id is not None:
        body["source_conversation_id"] = source_conversation_id
    if source_message_id is not None:
        body["source_message_id"] = source_message_id
    if expires_at is not None:
        body["expires_at"] = expires_at
    return body


def _approved_create_headers(
    body: Mapping[str, object],
    *,
    session_id: str = _SESSION_ID,
    ttl_seconds: int = 60,
    issued_at: int | None = None,
    approval_secret: str = _APPROVAL_SECRET,
) -> dict[str, str]:
    req = MemoryCreateRequest.model_validate(body)
    payload_hash = canonical_create_payload_hash(req)
    tok = issue_approval_header(
        approval_secret=approval_secret,
        operation="create",
        memory_id=None,
        payload_hash=payload_hash,
        session_id=session_id,
        ttl_seconds=ttl_seconds,
        issued_at=issued_at,
    )
    return {
        **_AUTH,
        "X-Saarthi-Session-Id": session_id,
        "X-Saarthi-Approval-Token": tok,
    }


def _approved_update_headers(
    memory_id: str,
    patch_body: Mapping[str, object],
    *,
    session_id: str = _SESSION_ID,
    ttl_seconds: int = 60,
    issued_at: int | None = None,
) -> dict[str, str]:
    req = MemoryUpdateRequest.model_validate(patch_body)
    payload_hash = canonical_update_payload_hash(memory_id, req)
    tok = issue_approval_header(
        approval_secret=_APPROVAL_SECRET,
        operation="update",
        memory_id=memory_id,
        payload_hash=payload_hash,
        session_id=session_id,
        ttl_seconds=ttl_seconds,
        issued_at=issued_at,
    )
    return {
        **_AUTH,
        "X-Saarthi-Session-Id": session_id,
        "X-Saarthi-Approval-Token": tok,
    }


def _approved_delete_headers(
    memory_id: str,
    *,
    session_id: str = _SESSION_ID,
    ttl_seconds: int = 60,
    issued_at: int | None = None,
) -> dict[str, str]:
    payload_hash = canonical_delete_payload_hash(memory_id)
    tok = issue_approval_header(
        approval_secret=_APPROVAL_SECRET,
        operation="delete",
        memory_id=memory_id,
        payload_hash=payload_hash,
        session_id=session_id,
        ttl_seconds=ttl_seconds,
        issued_at=issued_at,
    )
    return {
        **_AUTH,
        "X-Saarthi-Session-Id": session_id,
        "X-Saarthi-Approval-Token": tok,
    }


def test_memory_crud_categories_update_provenance_and_delete(tmp_path: Path) -> None:
    app = _build_real_sqlite_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        repo: StorageRepository = app.state.storage_repo
        conv = asyncio.run(repo.create_conversation(title="Project Planning"))
        msg = asyncio.run(
            repo.append_message(
                conversation_id=conv.id,
                role="user",
                content_md="Remember my workstation specs.",
            )
        )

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
            body = _valid_payload(
                category=raw_cat,
                content=text,
                source_conversation_id=conv.id,
                source_message_id=msg.id,
            )
            res = client.post(
                "/api/v1/memories",
                headers=_approved_create_headers(body),
                json=body,
            )
            assert res.status_code == 201
            data = res.json()
            assert data["category"] == expected_cat
            assert data["content"] == text
            assert data["provenance"]["source_conversation_id"] == conv.id
            assert data["provenance"]["source_message_id"] == msg.id
            assert data["provenance"]["approval_source"] == "user_confirmed"
            created_ids.append(data["id"])

        target_id = created_ids[2]
        fetched = client.get(f"/api/v1/memories/{target_id}", headers=_AUTH)
        assert fetched.status_code == 200
        assert fetched.json()["id"] == target_id

        # Deleting source message clears source_message_id via ON DELETE SET NULL
        def _del_msg(conn: sqlite3.Connection) -> None:
            conn.execute("DELETE FROM messages WHERE id = ?", (msg.id,))

        asyncio.run(app.state.db_worker.execute_tx(_del_msg))
        after_msg_del = client.get(f"/api/v1/memories/{target_id}", headers=_AUTH)
        assert after_msg_del.status_code == 200
        assert after_msg_del.json()["provenance"]["source_message_id"] is None

        # Update preserves immutable provenance and updates updated_at + FTS5
        before_updated = fetched.json()["updated_at"]
        time.sleep(0.01)
        patch_body = {
            "content": "Building Saarthi AI assistant using Electron and FastAPI.",
            "is_pinned": True,
        }
        patched = client.patch(
            f"/api/v1/memories/{target_id}",
            headers=_approved_update_headers(target_id, patch_body),
            json=patch_body,
        )
        assert patched.status_code == 200
        pdata = patched.json()
        assert pdata["content"] == "Building Saarthi AI assistant using Electron and FastAPI."
        assert pdata["is_pinned"] is True
        assert pdata["updated_at"] != before_updated
        assert pdata["provenance"]["source_conversation_id"] == conv.id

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
                headers=_approved_update_headers("mem_missing_999", {"content": "Nope"}),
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

        # Delete -> 200, second delete (even with fresh approval) -> 404, FTS5 hit removed
        deleted = client.delete(
            f"/api/v1/memories/{target_id}",
            headers=_approved_delete_headers(target_id),
        )
        assert deleted.status_code == 200
        assert deleted.json() == {"id": target_id, "deleted": True}
        assert (
            client.delete(
                f"/api/v1/memories/{target_id}",
                headers=_approved_delete_headers(target_id),
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/v1/memories/search",
                headers=_AUTH,
                json={"query": "FastAPI", "category": "project_context"},
            ).json()["total_returned"]
            == 0
        )


def test_one_time_approval_replay_concurrency_expiry_and_binding(tmp_path: Path) -> None:
    app = _build_real_sqlite_app(tmp_path, approval_ttl_seconds=60)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        # 1. Legacy static header or Renderer explicit_user_confirmed=true alone MUST fail
        body_forged = _valid_payload(
            category="fact",
            content="Forged static approval attempt.",
            explicit_user_confirmed=True,
        )
        r_static = client.post(
            "/api/v1/memories",
            headers={**_AUTH, **_SESSION_HDR, "X-Saarthi-Memory-Action": "user_confirmed"},
            json=body_forged,
        )
        assert r_static.status_code == 403
        assert r_static.json()["detail"]["code"] == "MISSING_MEMORY_APPROVAL"

        # 2. One-time approval works once, then replay fails 403 APPROVAL_ALREADY_USED
        body1 = _valid_payload(category="fact", content="Single use approved item.")
        hdrs1 = _approved_create_headers(body1)
        r_ok = client.post("/api/v1/memories", headers=hdrs1, json=body1)
        assert r_ok.status_code == 201
        mid = r_ok.json()["id"]

        r_replay = client.post("/api/v1/memories", headers=hdrs1, json=body1)
        assert r_replay.status_code == 403
        assert r_replay.json()["detail"]["code"] == "APPROVAL_ALREADY_USED"

        # 3. Payload modification after approval fails 403 APPROVAL_PAYLOAD_MISMATCH
        body_orig = _valid_payload(category="fact", content="Original signed content.")
        hdrs_tamper = _approved_create_headers(body_orig)
        body_altered = _valid_payload(category="fact", content="Tampered signed content.")
        r_tamper = client.post("/api/v1/memories", headers=hdrs_tamper, json=body_altered)
        assert r_tamper.status_code == 403
        assert r_tamper.json()["detail"]["code"] == "APPROVAL_PAYLOAD_MISMATCH"

        # 4. Expired approval fails 403 APPROVAL_EXPIRED
        body_exp = _valid_payload(category="fact", content="Expired approval test.")
        hdrs_exp = _approved_create_headers(
            body_exp,
            issued_at=int(time.time()) - 120,
            ttl_seconds=10,
        )
        r_exp = client.post("/api/v1/memories", headers=hdrs_exp, json=body_exp)
        assert r_exp.status_code == 403
        assert r_exp.json()["detail"]["code"] == "APPROVAL_EXPIRED"

        # 5. Session mismatch & wrong target memory_id & wrong operation fail closed
        patch_body = {"is_pinned": True}
        patch_hdrs_other_session = _approved_update_headers(mid, patch_body)
        patch_hdrs_other_session["X-Saarthi-Session-Id"] = "different_session_99"
        r_sess = client.patch(
            f"/api/v1/memories/{mid}", headers=patch_hdrs_other_session, json=patch_body
        )
        assert r_sess.status_code == 403
        assert r_sess.json()["detail"]["code"] == "APPROVAL_SESSION_MISMATCH"

        hdrs_wrong_target = _approved_update_headers("mem_other_1234", patch_body)
        r_target = client.patch(
            f"/api/v1/memories/{mid}", headers=hdrs_wrong_target, json=patch_body
        )
        assert r_target.status_code == 403
        assert r_target.json()["detail"]["code"] == "APPROVAL_TARGET_MISMATCH"

        # PATCH without approval fails 403; valid PATCH consumes token once (replay fails)
        assert (
            client.patch(f"/api/v1/memories/{mid}", headers=_AUTH, json=patch_body).status_code
            == 403
        )
        patch_hdrs = _approved_update_headers(mid, patch_body)
        assert (
            client.patch(f"/api/v1/memories/{mid}", headers=patch_hdrs, json=patch_body).status_code
            == 200
        )
        assert (
            client.patch(f"/api/v1/memories/{mid}", headers=patch_hdrs, json=patch_body).status_code
            == 403
        )

        # DELETE without approval fails 403; DELETE with PATCH token fails 403
        assert client.delete(f"/api/v1/memories/{mid}", headers=_AUTH).status_code == 403
        assert (
            client.delete(
                f"/api/v1/memories/{mid}",
                headers=_approved_update_headers(mid, {"is_pinned": False}),
            ).status_code
            == 403
        )
        del_hdrs = _approved_delete_headers(mid)
        assert client.delete(f"/api/v1/memories/{mid}", headers=del_hdrs).status_code == 200
        r_del_replay = client.delete(f"/api/v1/memories/{mid}", headers=del_hdrs)
        assert r_del_replay.status_code == 403
        assert r_del_replay.json()["detail"]["code"] == "APPROVAL_ALREADY_USED"

        # 6. Concurrent replay race via asyncio.gather -> strictly ONE succeeds, rest fail closed
        svc: MemoryService = app.state.memory_service
        race_body = _valid_payload(category="fact", content="Concurrent atomic consumption test.")
        race_req = MemoryCreateRequest.model_validate(race_body)
        race_hash = canonical_create_payload_hash(race_req)
        shared_approval = issue_approval_header(
            approval_secret=_APPROVAL_SECRET,
            operation="create",
            memory_id=None,
            payload_hash=race_hash,
            session_id=_SESSION_ID,
            ttl_seconds=60,
        )

        async def _race_10() -> list[str]:
            async def _attempt() -> str:
                try:
                    await svc.create_memory(
                        race_req,
                        approval_token=shared_approval,
                        session_id=_SESSION_ID,
                    )
                    return "OK"
                except Exception as exc:
                    return str(getattr(exc, "code", type(exc).__name__))

            return await asyncio.gather(*[_attempt() for _ in range(10)])

        outcomes = asyncio.run(_race_10())
        assert outcomes.count("OK") == 1
        assert outcomes.count("APPROVAL_ALREADY_USED") == 9


def test_secrets_prose_sensitive_luhn_and_utc_timezone_expiry(tmp_path: Path) -> None:
    app = _build_real_sqlite_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        # 1. Layered natural-language prose & provider secrets MUST fail 422 SECRET_DETECTED
        stripe_tok = "sk_live_" + "1234567890abcdefghijklmnop"
        gh_tok = "ghp_" + "1234567890ABCDEFGHIJKLMNOP"
        ai_tok = "AIza" + "SyMockMemorySecretKey123456"
        prose_secrets = (
            "My password is SuperSecret99",
            "My OTP is 482910 for login",
            f"My API key is {ai_tok}",
            "My API key is custom_api_secret_98765",
            "My bearer token is tok_9876543210abcdef",
            f"My Stripe secret is {stripe_tok}",
            f"My GitHub token is {gh_tok}",
            "password: MyColonPassword88",
            "password=MyEqualsPassword88",
            "mera password MeraSecret77 hai",
        )
        for text in prose_secrets:
            body = _valid_payload(category="other", content=text)
            res = client.post(
                "/api/v1/memories",
                headers=_approved_create_headers(body),
                json=body,
            )
            assert res.status_code == 422, f"Expected SECRET_DETECTED for: {text}"
            assert res.json()["detail"]["code"] == "SECRET_DETECTED"

        # Non-secret English statement should NOT trigger false positive
        benign_body = _valid_payload(category="other", content="My password is strong and unique.")
        assert (
            client.post(
                "/api/v1/memories",
                headers=_approved_create_headers(benign_body),
                json=benign_body,
            ).status_code
            == 201
        )

        # 2. Lowercase PAN & Luhn payment card validation + sensitivity metadata persistence
        pan_lower_body = _valid_payload(
            category="personal_context",
            content="My pan card is abcde1234f",
            sensitive_consent=False,
        )
        r_pan = client.post(
            "/api/v1/memories",
            headers=_approved_create_headers(pan_lower_body),
            json=pan_lower_body,
        )
        assert r_pan.status_code == 422
        assert r_pan.json()["detail"]["code"] == "SENSITIVE_CONTENT_CONSENT_REQUIRED"

        # Luhn-valid test Visa card must require consent; non-Luhn 14-digit order ID must pass
        card_body = _valid_payload(
            category="personal_context",
            content="Card number 4111 1111 1111 1111 for bills",
            sensitive_consent=False,
        )
        r_card = client.post(
            "/api/v1/memories",
            headers=_approved_create_headers(card_body),
            json=card_body,
        )
        assert r_card.status_code == 422
        assert r_card.json()["detail"]["code"] == "SENSITIVE_CONTENT_CONSENT_REQUIRED"

        tracking_body = _valid_payload(
            category="fact",
            content="Order tracking id is 12345678901234",
            sensitive_consent=False,
        )
        r_track = client.post(
            "/api/v1/memories",
            headers=_approved_create_headers(tracking_body),
            json=tracking_body,
        )
        assert r_track.status_code == 201
        assert r_track.json()["sensitivity"] == "normal"

        # Consented sensitive data persists 'sensitive_consented' accurately
        consented_body = _valid_payload(
            category="personal_context",
            content="My pan card is abcde1234f for tax filing",
            sensitive_consent=True,
        )
        r_cons = client.post(
            "/api/v1/memories",
            headers=_approved_create_headers(consented_body),
            json=consented_body,
        )
        assert r_cons.status_code == 201
        assert r_cons.json()["sensitivity"] == "sensitive_consented"

        # 3. Timezone-normalized expiry across Z, +05:30, and -07:00
        past_utc = datetime.now(UTC) - timedelta(minutes=15)
        expired_variants = [
            ("Expiry Z probe token alphaZ", past_utc.strftime("%Y-%m-%dT%H:%M:%SZ")),
            (
                "Expiry IST probe token alphaIST",
                (past_utc + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%dT%H:%M:%S+05:30"),
            ),
            (
                "Expiry PDT probe token alphaPDT",
                (past_utc - timedelta(hours=7)).strftime("%Y-%m-%dT%H:%M:%S-07:00"),
            ),
        ]
        expired_ids: list[str] = []
        for idx, (text, exp_ts) in enumerate(expired_variants):
            eb = _valid_payload(category="fact", content=text, expires_at=exp_ts)
            er = client.post(
                "/api/v1/memories",
                headers=_approved_create_headers(eb),
                json=eb,
            )
            assert er.status_code == 201
            assert er.json()["expires_at"].endswith("Z")
            eid = er.json()["id"]
            expired_ids.append(eid)

            # Expired records MUST be excluded from GET, list, search, and duplicate block
            assert client.get(f"/api/v1/memories/{eid}", headers=_AUTH).status_code == 404
            listed_ids = [
                item["id"] for item in client.get("/api/v1/memories", headers=_AUTH).json()["items"]
            ]
            assert eid not in listed_ids
            token_word = ["alphaZ", "alphaIST", "alphaPDT"][idx]
            assert (
                client.post(
                    "/api/v1/memories/search",
                    headers=_AUTH,
                    json={"query": token_word},
                ).json()["total_returned"]
                == 0
            )

        # Recreating fresh non-expired record with identical content to expired row must SUCCEED
        recreate_body = _valid_payload(category="fact", content="Expiry IST probe token alphaIST")
        r_recreate = client.post(
            "/api/v1/memories",
            headers=_approved_create_headers(recreate_body),
            json=recreate_body,
        )
        assert r_recreate.status_code == 201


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
            body = _valid_payload(category=cat, content=content)
            r = client.post(
                "/api/v1/memories",
                headers=_approved_create_headers(body),
                json=body,
            )
            assert r.status_code == 201

        # Duplicate normalized text in same category rejected cleanly with 409
        dup_body = _valid_payload(
            category="fact",
            content="  kal   subah 10 baje laptop budget review meeting hai. ",
        )
        dup = client.post(
            "/api/v1/memories",
            headers=_approved_create_headers(dup_body),
            json=dup_body,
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


def test_auth_incognito_policy_and_source_fk_enforcement(tmp_path: Path) -> None:
    app = _build_real_sqlite_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        # Missing/bad token & Host check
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

        # Invalid source_conversation_id & source_message_id rejected 422
        bad_conv = _valid_payload(source_conversation_id="conv_does_not_exist")
        assert (
            client.post(
                "/api/v1/memories",
                headers=_approved_create_headers(bad_conv),
                json=bad_conv,
            ).status_code
            == 422
        )
        bad_msg = _valid_payload(source_message_id="msg_does_not_exist")
        r_bad_msg = client.post(
            "/api/v1/memories",
            headers=_approved_create_headers(bad_msg),
            json=bad_msg,
        )
        assert r_bad_msg.status_code == 422
        assert r_bad_msg.json()["detail"]["code"] == "INVALID_SOURCE_MESSAGE"

        # Baseline valid record
        valid_body = _valid_payload(category="fact", content="SQLi safe baseline memory.")
        valid_res = client.post(
            "/api/v1/memories",
            headers=_approved_create_headers(valid_body),
            json=valid_body,
        )
        assert valid_res.status_code == 201
        valid_id = valid_res.json()["id"]

        # Incognito fail-closed checks across all endpoints
        reg: IncognitoSessionRegistry = app.state.incognito_registry
        incog_ctx = reg.register_incognito_session(presented_auth_token=_TOKEN)
        incog_create_hdrs = _approved_create_headers(valid_body, session_id=incog_ctx.session_id)
        assert (
            client.post("/api/v1/memories", headers=incog_create_hdrs, json=valid_body).status_code
            == 403
        )
        assert (
            client.get(
                "/api/v1/memories",
                headers={**_AUTH, "X-Saarthi-Session-Id": incog_ctx.session_id},
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/memories/{valid_id}",
                headers={**_AUTH, "X-Saarthi-Session-Id": incog_ctx.session_id},
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/memories/{valid_id}",
                headers=_approved_update_headers(
                    valid_id, {"is_pinned": True}, session_id=incog_ctx.session_id
                ),
                json={"is_pinned": True},
            ).status_code
            == 403
        )
        assert (
            client.delete(
                f"/api/v1/memories/{valid_id}",
                headers=_approved_delete_headers(valid_id, session_id=incog_ctx.session_id),
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/memories/search",
                headers={**_AUTH, "X-Saarthi-Incognito": "true"},
                json={"query": "baseline"},
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/v1/memories",
                headers={**_AUTH, "X-Saarthi-Session-Id": "incog_spoof_999"},
            ).status_code
            == 403
        )

        assert reg.end_incognito_session(incog_ctx.session_id) is True

        # Disabled memory policy enforces deny cleanly
        svc: MemoryService = app.state.memory_service
        asyncio.run(svc.set_retention_policy(MemoryRetentionPolicy(memory_enabled=False)))
        dis_body = _valid_payload(category="fact", content="Disabled policy check.")
        disabled_create = client.post(
            "/api/v1/memories",
            headers=_approved_create_headers(dis_body),
            json=dis_body,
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
        t0 = time.perf_counter()
        c_body = _valid_payload(
            category="preference",
            content="Always benchmark latency cleanly on 8 GB Windows hardware.",
        )
        c_res = client.post(
            "/api/v1/memories",
            headers=_approved_create_headers(c_body),
            json=c_body,
        )
        assert c_res.status_code == 201
        api_create_ms = (time.perf_counter() - t0) * 1000.0
        mid = c_res.json()["id"]

        worker = app.state.db_worker

        def _seed_10k(conn: sqlite3.Connection) -> None:
            rows = [
                (
                    f"mem_s4_{i}",
                    "project_context" if i % 2 == 0 else "fact",
                    f"Engineering milestone {i} tracking SQLite FTS5 pagination performance.",
                    f"engineering milestone {i} sqlite fts5 pagination performance",
                    json.dumps([]),
                    None,
                    None,
                    0,
                    0.9,
                    "normal",
                    "active",
                    "manual",
                    None,
                    None,
                    "2026-12-19T00:00:00.000000Z",
                    "2026-12-19T00:00:00.000000Z",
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

        patch_body = {"content": "Updated benchmark preference entry cleanly."}
        t_upd = time.perf_counter()
        assert (
            client.patch(
                f"/api/v1/memories/{mid}",
                headers=_approved_update_headers(mid, patch_body),
                json=patch_body,
            ).status_code
            == 200
        )
        api_update_ms = (time.perf_counter() - t_upd) * 1000.0

        t_del = time.perf_counter()
        assert (
            client.delete(
                f"/api/v1/memories/{mid}",
                headers=_approved_delete_headers(mid),
            ).status_code
            == 200
        )
        api_delete_ms = (time.perf_counter() - t_del) * 1000.0

        svc: MemoryService = app.state.memory_service

        async def _concurrent_reads() -> list[MemoryListResponse]:
            return await asyncio.gather(
                *[svc.list_memories(page=i + 1, page_size=10) for i in range(15)]
            )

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
