"""Authenticated FastAPI Memory CRUD & Search endpoints (Phase 6 Stage 4)."""

from __future__ import annotations

import logging
import re
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, status

from app.core.security import verify_bearer_auth, verify_loopback_host
from app.memory.exceptions import MemoryServiceError
from app.memory.normalizer import normalize_category_name
from app.memory.schemas import (
    MemoryCreateRequest,
    MemoryDeleteResponse,
    MemoryListResponse,
    MemoryResponse,
    MemorySearchRequest,
    MemorySearchResponse,
    MemoryStatus,
    MemoryUpdateRequest,
)
from app.memory.service import MemoryService
from app.storage.exceptions import StorageError

logger = logging.getLogger("saarthi.api.memories")

_MEMORY_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")

router = APIRouter(
    prefix="/api/v1/memories",
    tags=["memories"],
    dependencies=[Depends(verify_loopback_host), Depends(verify_bearer_auth)],
)


def _get_memory_service(request: Request) -> MemoryService:
    return request.app.state.memory_service  # type: ignore[no-any-return]


def _ensure_accepting(request: Request) -> None:
    if not getattr(request.app.state, "accepting_requests", True):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "SERVICE_SHUTTING_DOWN",
                "message": "Local AI sidecar is shutting down.",
            },
        )


def _parse_incognito_headers(
    x_saarthi_session_id: str | None,
    x_saarthi_incognito: str | None,
) -> tuple[str | None, bool]:
    claimed_incog = bool(
        x_saarthi_incognito is not None and x_saarthi_incognito.strip().lower() in ("1", "true")
    )
    cleaned_sid = x_saarthi_session_id.strip() if x_saarthi_session_id else None
    return cleaned_sid, claimed_incog


def _validate_memory_id(memory_id: str) -> str:
    if not _MEMORY_ID_RE.match(memory_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_MEMORY_ID", "message": "Malformed memory_id parameter."},
        )
    return memory_id


def _map_exception(exc: Exception) -> HTTPException:
    if isinstance(exc, MemoryServiceError):
        return HTTPException(
            status_code=exc.http_status,
            detail={"code": exc.code, "message": exc.message},
        )
    if isinstance(exc, StorageError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "STORAGE_ERROR", "message": "Database operation could not complete."},
        )
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail={"code": "INTERNAL_ERROR", "message": "Unexpected memory service error."},
    )


@router.post("", response_model=MemoryResponse, status_code=status.HTTP_201_CREATED)
async def create_memory(
    payload: MemoryCreateRequest,
    http_request: Request,
    x_saarthi_memory_action: str | None = Header(default=None),
    x_saarthi_session_id: str | None = Header(default=None),
    x_saarthi_incognito: str | None = Header(default=None),
) -> MemoryResponse:
    """Create a permanent memory item with strict authorization, validation, and secret checks."""
    _ensure_accepting(http_request)
    svc = _get_memory_service(http_request)
    sid, claimed_incog = _parse_incognito_headers(x_saarthi_session_id, x_saarthi_incognito)
    try:
        created = await svc.create_memory(
            payload,
            main_action_header=x_saarthi_memory_action,
            session_id=sid,
            claimed_incognito=claimed_incog,
        )
        # Never log raw memory content
        logger.info("Memory created id=%s category=%s", created.id, created.category)
        return created
    except (MemoryServiceError, StorageError) as exc:
        logger.warning("Memory create rejected code=%s", getattr(exc, "code", type(exc).__name__))
        raise _map_exception(exc) from exc


@router.get("", response_model=MemoryListResponse)
async def list_memories(
    http_request: Request,
    category: Annotated[str | None, Query(max_length=32)] = None,
    status_filter: Annotated[MemoryStatus | None, Query(alias="status")] = "active",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    x_saarthi_session_id: str | None = Header(default=None),
    x_saarthi_incognito: str | None = Header(default=None),
) -> MemoryListResponse:
    """Paginated filtered memory listing ordered by pinned priority and recency."""
    _ensure_accepting(http_request)
    svc = _get_memory_service(http_request)
    sid, claimed_incog = _parse_incognito_headers(x_saarthi_session_id, x_saarthi_incognito)

    normalized_category: str | None = None
    if category is not None:
        try:
            normalized_category = normalize_category_name(category)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "INVALID_MEMORY_CATEGORY", "message": str(exc)},
            ) from exc

    try:
        return await svc.list_memories(
            category=normalized_category,
            status=status_filter,
            page=page,
            page_size=page_size,
            session_id=sid,
            claimed_incognito=claimed_incog,
        )
    except (MemoryServiceError, StorageError) as exc:
        raise _map_exception(exc) from exc


@router.post("/search", response_model=MemorySearchResponse)
async def search_memories(
    payload: MemorySearchRequest,
    http_request: Request,
    x_saarthi_session_id: str | None = Header(default=None),
    x_saarthi_incognito: str | None = Header(default=None),
) -> MemorySearchResponse:
    """Safe parameterized FTS5 bilingual search with relevance score and provenance."""
    _ensure_accepting(http_request)
    svc = _get_memory_service(http_request)
    sid, claimed_incog = _parse_incognito_headers(x_saarthi_session_id, x_saarthi_incognito)
    try:
        res = await svc.search_memories(
            payload,
            session_id=sid,
            claimed_incognito=claimed_incog,
        )
        logger.info("Memory search completed hits=%d", res.total_returned)
        return res
    except (MemoryServiceError, StorageError) as exc:
        raise _map_exception(exc) from exc


@router.get("/{memory_id}", response_model=MemoryResponse)
async def get_memory(
    http_request: Request,
    memory_id: str = Path(..., min_length=4, max_length=64),
    x_saarthi_session_id: str | None = Header(default=None),
    x_saarthi_incognito: str | None = Header(default=None),
) -> MemoryResponse:
    """Fetch a single memory item by ID."""
    _ensure_accepting(http_request)
    validated_id = _validate_memory_id(memory_id)
    svc = _get_memory_service(http_request)
    sid, claimed_incog = _parse_incognito_headers(x_saarthi_session_id, x_saarthi_incognito)
    try:
        return await svc.get_memory(
            validated_id,
            session_id=sid,
            claimed_incognito=claimed_incog,
        )
    except (MemoryServiceError, StorageError) as exc:
        raise _map_exception(exc) from exc


@router.patch("/{memory_id}", response_model=MemoryResponse)
async def update_memory(
    payload: MemoryUpdateRequest,
    http_request: Request,
    memory_id: str = Path(..., min_length=4, max_length=64),
    x_saarthi_session_id: str | None = Header(default=None),
    x_saarthi_incognito: str | None = Header(default=None),
) -> MemoryResponse:
    """Update mutable fields on a memory item while preserving provenance."""
    _ensure_accepting(http_request)
    validated_id = _validate_memory_id(memory_id)
    svc = _get_memory_service(http_request)
    sid, claimed_incog = _parse_incognito_headers(x_saarthi_session_id, x_saarthi_incognito)
    try:
        updated = await svc.update_memory(
            validated_id,
            payload,
            session_id=sid,
            claimed_incognito=claimed_incog,
        )
        logger.info("Memory updated id=%s category=%s", updated.id, updated.category)
        return updated
    except (MemoryServiceError, StorageError) as exc:
        raise _map_exception(exc) from exc


@router.delete("/{memory_id}", response_model=MemoryDeleteResponse)
async def delete_memory(
    http_request: Request,
    memory_id: str = Path(..., min_length=4, max_length=64),
    x_saarthi_session_id: str | None = Header(default=None),
    x_saarthi_incognito: str | None = Header(default=None),
) -> MemoryDeleteResponse:
    """Permanently hard-delete one memory item and synchronize FTS5."""
    _ensure_accepting(http_request)
    validated_id = _validate_memory_id(memory_id)
    svc = _get_memory_service(http_request)
    sid, claimed_incog = _parse_incognito_headers(x_saarthi_session_id, x_saarthi_incognito)
    try:
        res = await svc.delete_memory(
            validated_id,
            session_id=sid,
            claimed_incognito=claimed_incog,
        )
        logger.info("Memory deleted id=%s", res.id)
        return res
    except (MemoryServiceError, StorageError) as exc:
        raise _map_exception(exc) from exc
