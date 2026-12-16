"""Phase 2/4 backend bootstrap verification tests."""

import pytest
from app.core.config import AppSettings, get_settings
from app.main import app
from fastapi.testclient import TestClient
from pydantic import ValidationError


def test_health_endpoint_returns_ok() -> None:
    """Verify the FastAPI app starts and responds on /api/v1/health."""
    client = TestClient(app, base_url="http://127.0.0.1")
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.2.0-phase4"}


def test_openapi_and_docs_are_disabled_by_default() -> None:
    """Verify FastAPI docs/openapi endpoints are not exposed on the sidecar."""
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_settings_enforce_loopback_host() -> None:
    """Verify loopback-only default host matches NFR-011."""
    settings = get_settings()
    assert settings.host == "127.0.0.1"


def test_settings_reject_non_loopback_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify non-loopback host binding (0.0.0.0) is rejected by config validation."""
    monkeypatch.setenv("JARVIS_BACKEND_HOST", "0.0.0.0")
    with pytest.raises(ValidationError):
        AppSettings()
