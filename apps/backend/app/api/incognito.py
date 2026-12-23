"""Authenticated Incognito lifecycle endpoints (Phase 6 Stage 6.4.2)."""

from __future__ import annotations

import contextlib
import logging
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict

from app.core.security import verify_bearer_auth, verify_loopback_host
from app.memory.extractor import MemoryExtractionOrchestrator
from app.memory.reindex import MemoryReindexCoordinator
from app.storage.exceptions import StorageAccessDeniedError, StorageBusyError
from app.storage.incognito import (
    IncognitoSessionRegistry,
    is_valid_incognito_session_id_format,
)

logger = logging.getLogger("saarthi.api.incognito")

router = APIRouter(
    prefix="/api/v1/incognito-sessions",
    tags=["incognito"],
    dependencies=[Depends(verify_loopback_host), Depends(verify_bearer_auth)],
)


class IncognitoSessionResponse(BaseModel):
    """Sanitized response payload for Incognito activation (never exposes seals or tokens)."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    active: bool
    mode: Literal["normal", "incognito"]
    generation: int
    created: bool


class IncognitoSessionEndResponse(BaseModel):
    """Sanitized response payload for Incognito termination."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    ended: bool
    active: bool
    mode: Literal["normal", "incognito"]
    generation: int


def _get_registry(request: Request) -> IncognitoSessionRegistry:
    registry = getattr(request.app.state, "incognito_registry", None)
    if registry is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "INCOGNITO_REGISTRY_UNAVAILABLE",
                "message": "Session trust registry is unavailable.",
            },
        )
    return registry  # type: ignore[no-any-return]


def _ensure_accepting(request: Request) -> None:
    if not getattr(request.app.state, "accepting_requests", True):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "SERVICE_SHUTTING_DOWN",
                "message": "Local AI sidecar is shutting down.",
            },
        )


def _extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer":
        return None
    stripped = token.strip()
    return stripped or None


@router.post("", response_model=IncognitoSessionResponse)
async def activate_incognito_session(
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
) -> IncognitoSessionResponse:
    """
    Atomically activate Incognito mode (single active session, idempotent if already active).
    Advances mode/generation and signals cancellation on active Normal-mode requests.
    """
    _ensure_accepting(request)
    registry = _get_registry(request)
    token = _extract_bearer_token(authorization)

    drain_timeout = float(getattr(request.app.state, "shutdown_drain_timeout_seconds", 2.0))
    try:
        result = await registry.activate_incognito_session_async(
            presented_auth_token=token,
            idempotent=True,
            drain_timeout_seconds=drain_timeout,
        )
    except StorageBusyError as exc:
        logger.warning("Incognito activation timed out draining persistent operations.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "INCOGNITO_ACTIVATION_TIMEOUT",
                "message": str(exc),
            },
        ) from exc
    except StorageAccessDeniedError as exc:
        if "shutting down" in str(exc).lower() or not getattr(
            request.app.state, "accepting_requests", True
        ):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "SERVICE_SHUTTING_DOWN",
                    "message": "Local AI sidecar is shutting down.",
                },
            ) from exc
        logger.warning("Incognito activation denied by backend boundary.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "INCOGNITO_AUTHORIZATION_FAILED",
                "message": str(exc),
            },
        ) from exc

    response.status_code = status.HTTP_201_CREATED if result.created else status.HTTP_200_OK
    logger.info(
        "Incognito activation completed created=%s generation=%d cancelled_normal=%d",
        result.created,
        result.generation,
        result.cancelled_normal_count,
    )
    return IncognitoSessionResponse(
        session_id=result.context.session_id,
        active=True,
        mode=result.mode,
        generation=result.generation,
        created=result.created,
    )


@router.delete("/{session_id}", response_model=IncognitoSessionEndResponse)
async def end_incognito_session(
    session_id: str,
    request: Request,
) -> IncognitoSessionEndResponse:
    """
    Atomically terminate the matching active Incognito session and purge volatile session state.
    Stale or unknown session IDs return ended=False without mutating newer sessions.
    """
    _ensure_accepting(request)
    if not is_valid_incognito_session_id_format(session_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "INVALID_SESSION_ID",
                "message": "Invalid incognito session identifier format.",
            },
        )

    registry = _get_registry(request)
    result = registry.end_incognito_session_checked(session_id)

    purged = 0
    if result.ended:
        extractor: MemoryExtractionOrchestrator | None = getattr(
            request.app.state, "memory_extractor", None
        )
        if extractor is not None:
            purged = extractor.purge_session_data(session_id)
        if not result.active:
            reindexer: MemoryReindexCoordinator | None = getattr(
                request.app.state, "memory_reindexer", None
            )
            if reindexer is not None and not reindexer.is_completed_for_current_version():
                with contextlib.suppress(Exception):
                    await reindexer.schedule_if_needed()

    logger.info(
        "Incognito termination processed ended=%s active=%s generation=%d purged_items=%d",
        result.ended,
        result.active,
        result.generation,
        purged,
    )
    return IncognitoSessionEndResponse(
        session_id=result.session_id,
        ended=result.ended,
        active=result.active,
        mode=result.mode,
        generation=result.generation,
    )
