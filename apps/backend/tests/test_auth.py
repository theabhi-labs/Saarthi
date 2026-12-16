"""Tests for sidecar Bearer authentication, Host validation, and log secret redaction."""

from __future__ import annotations

import logging

from app.ai.mock_provider import MockAIProvider
from app.core.config import AppSettings
from app.core.logging import SecretRedactingFilter, redact_secrets
from app.main import create_app
from fastapi.testclient import TestClient

_TEST_TOKEN = "a" * 64


def _make_client(*, token: str | None = _TEST_TOKEN) -> TestClient:
    settings = AppSettings(ai_provider="mock")
    app = create_app(
        settings=settings,
        provider_override=MockAIProvider(chunk_delay_seconds=0),
        auth_token_override=token,
    )
    return TestClient(app, base_url="http://127.0.0.1")


def test_protected_routes_reject_missing_auth() -> None:
    client = _make_client()
    resp = client.get("/api/v1/ai/status")
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "MISSING_AUTH"


def test_protected_routes_reject_malformed_auth() -> None:
    client = _make_client()
    for bad_header in ("Basic abc", "Bearer", "Bearer   ", "Token xyz"):
        resp = client.get("/api/v1/ai/status", headers={"Authorization": bad_header})
        assert resp.status_code == 401
        assert resp.json()["detail"]["code"] == "MALFORMED_AUTH"


def test_protected_routes_reject_invalid_token() -> None:
    client = _make_client()
    resp = client.get("/api/v1/ai/status", headers={"Authorization": "Bearer wrong-token"})
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "INVALID_AUTH"


def test_protected_routes_fail_closed_when_token_uninitialized() -> None:
    client = _make_client(token="")
    resp = client.get("/api/v1/ai/status", headers={"Authorization": f"Bearer {_TEST_TOKEN}"})
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "AUTH_NOT_INITIALIZED"


def test_protected_routes_reject_non_loopback_host() -> None:
    client = _make_client()
    resp = client.get(
        "/api/v1/ai/status",
        headers={"Host": "evil.example.com", "Authorization": f"Bearer {_TEST_TOKEN}"},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "INVALID_HOST"


def test_valid_bearer_token_grants_access() -> None:
    client = _make_client()
    resp = client.get("/api/v1/ai/status", headers={"Authorization": f"Bearer {_TEST_TOKEN}"})
    assert resp.status_code == 200
    assert resp.json()["provider"] == "mock"


def test_secret_redacting_filter_scrubs_keys_and_bearer_tokens() -> None:
    dummy_key = "AIza" + "SyFakeKey1234567890abcdef"
    sample = f"Error with {dummy_key} and Bearer secret_token_value_12345"
    scrubbed = redact_secrets(sample)
    assert "AIzaSyFakeKey" not in scrubbed
    assert "secret_token_value_12345" not in scrubbed
    assert "[REDACTED_GOOGLE_KEY]" in scrubbed
    assert "[REDACTED_TOKEN]" in scrubbed

    filt = SecretRedactingFilter()
    rec = logging.LogRecord(
        "test", logging.INFO, "", 0, "Auth: %s", ("Bearer my_secret_abc",), None
    )
    filt.filter(rec)
    assert "my_secret_abc" not in str(rec.args)


def test_shutdown_endpoint_requires_valid_bearer_auth() -> None:
    client = _make_client()
    assert client.post("/api/v1/system/shutdown").status_code == 401
    assert (
        client.post(
            "/api/v1/system/shutdown",
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 401
    )
