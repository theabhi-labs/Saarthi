"""Loopback Host verification and constant-time bearer authentication (NFR-011)."""

from __future__ import annotations

import hmac
import re

from fastapi import HTTPException, Request, status

_ALLOWED_HOST_RE = re.compile(r"^(127\.0\.0\.1|localhost)(:\d{1,5})?$", re.IGNORECASE)


def verify_loopback_host(request: Request) -> None:
    """Reject requests whose Host header is not loopback (DNS-rebinding defense)."""
    host_header = request.headers.get("host", "").strip()
    allow_testserver = bool(getattr(request.app.state, "allow_testserver_host", False))
    if allow_testserver and host_header.lower() == "testserver":
        return
    if not _ALLOWED_HOST_RE.match(host_header):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "INVALID_HOST", "message": "Forbidden non-loopback Host header."},
        )


def verify_bearer_auth(request: Request) -> None:
    """Enforce constant-time Bearer token authentication on protected routes."""
    verify_loopback_host(request)

    expected_token = getattr(request.app.state, "auth_token", None)
    if not isinstance(expected_token, str) or not expected_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "AUTH_NOT_INITIALIZED",
                "message": "Sidecar authentication token is not initialized.",
            },
        )

    auth_header = request.headers.get("authorization")
    if not auth_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "MISSING_AUTH", "message": "Missing Authorization header."},
            headers={"WWW-Authenticate": "Bearer"},
        )

    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0] != "Bearer" or not parts[1].strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "MALFORMED_AUTH", "message": "Malformed Bearer Authorization header."},
            headers={"WWW-Authenticate": "Bearer"},
        )

    presented_token = parts[1].strip()
    if not hmac.compare_digest(presented_token.encode("utf-8"), expected_token.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_AUTH", "message": "Invalid sidecar authentication token."},
            headers={"WWW-Authenticate": "Bearer"},
        )
