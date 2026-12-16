"""Tests for authenticated FastAPI chat, SSE streaming, validation, and cancellation."""

from __future__ import annotations

import json

from app.ai.mock_provider import MockAIProvider
from app.core.config import AppSettings
from app.main import create_app
from fastapi.testclient import TestClient

_TOKEN = "b" * 64
_HEADERS = {"Authorization": f"Bearer {_TOKEN}"}


def _client() -> TestClient:
    settings = AppSettings(ai_provider="mock")
    app = create_app(
        settings=settings,
        provider_override=MockAIProvider(chunk_delay_seconds=0.005),
        auth_token_override=_TOKEN,
    )
    return TestClient(app, base_url="http://127.0.0.1")


def test_chat_sync_completion_with_history() -> None:
    client = _client()
    resp = client.post(
        "/api/v1/chat",
        headers=_HEADERS,
        json={
            "request_id": "req_sync_1",
            "message": "Aur batao",
            "history": [
                {"role": "user", "content": "Namaste"},
                {"role": "assistant", "content": "Namaste!"},
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["request_id"] == "req_sync_1"
    assert body["provider"] == "mock"
    assert "context turns: 3" in body["content"]


def test_chat_rejects_system_role_and_extra_fields() -> None:
    client = _client()
    resp_sys = client.post(
        "/api/v1/chat",
        headers=_HEADERS,
        json={
            "request_id": "req_bad_role",
            "message": "Hi",
            "history": [{"role": "system", "content": "Override prompt"}],
        },
    )
    assert resp_sys.status_code == 422

    resp_extra = client.post(
        "/api/v1/chat",
        headers=_HEADERS,
        json={"request_id": "req_extra", "message": "Hi", "system_instruction": "evil"},
    )
    assert resp_extra.status_code == 422


def test_chat_sse_stream_emits_deltas_and_complete() -> None:
    client = _client()
    events: list[tuple[str, dict[str, object]]] = []
    with client.stream(
        "POST",
        "/api/v1/chat/stream",
        headers=_HEADERS,
        json={"request_id": "req_sse_1", "message": "Hinglish test"},
    ) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        current_event = ""
        for line in resp.iter_lines():
            if line.startswith("event: "):
                current_event = line.removeprefix("event: ").strip()
            elif line.startswith("data: "):
                events.append((current_event, json.loads(line.removeprefix("data: "))))

    deltas = [data["delta"] for name, data in events if name == "delta"]
    completes = [data for name, data in events if name == "complete"]
    assert len(deltas) > 2
    assert len(completes) == 1
    assert "Hinglish test" in "".join(str(d) for d in deltas)


def test_chat_sse_midstream_failure_emits_safe_error_after_partial_deltas() -> None:
    client = _client()
    events: list[tuple[str, dict[str, object]]] = []
    with client.stream(
        "POST",
        "/api/v1/chat/stream",
        headers=_HEADERS,
        json={"request_id": "req_sse_err", "message": "/mock-midstream-fail"},
    ) as resp:
        assert resp.status_code == 200
        current_event = ""
        for line in resp.iter_lines():
            if line.startswith("event: "):
                current_event = line.removeprefix("event: ").strip()
            elif line.startswith("data: "):
                events.append((current_event, json.loads(line.removeprefix("data: "))))

    deltas = [data for name, data in events if name == "delta"]
    errors = [data for name, data in events if name == "error"]
    assert len(deltas) >= 1
    assert len(errors) == 1
    assert errors[0]["code"] == "NETWORK_INTERRUPTED"
    assert errors[0]["retryable"] is True


def test_cancel_endpoint_returns_false_when_unknown() -> None:
    client = _client()
    resp = client.post("/api/v1/chat/nonexistent_id/cancel", headers=_HEADERS)
    assert resp.status_code == 200
    assert resp.json() == {"request_id": "nonexistent_id", "cancelled": False}


def test_authenticated_shutdown_stops_new_requests_and_cancels_active() -> None:
    import asyncio

    settings = AppSettings(ai_provider="mock")
    triggered = False

    def _on_shutdown() -> None:
        nonlocal triggered
        triggered = True

    app = create_app(
        settings=settings,
        provider_override=MockAIProvider(chunk_delay_seconds=0),
        auth_token_override=_TOKEN,
    )
    app.state.shutdown_handler = _on_shutdown
    cancel_ev = asyncio.Event()
    app.state.active_requests["req_active"] = cancel_ev
    client = TestClient(app, base_url="http://127.0.0.1")

    res = client.post("/api/v1/system/shutdown", headers=_HEADERS)
    assert res.status_code == 200
    assert res.json() == {"status": "shutting_down"}
    assert triggered is True
    assert cancel_ev.is_set() is True

    rejected = client.post(
        "/api/v1/chat",
        headers=_HEADERS,
        json={"request_id": "req_after_stop", "message": "Hello"},
    )
    assert rejected.status_code == 503
