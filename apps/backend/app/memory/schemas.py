"""Strict Pydantic v2 schemas (extra='forbid') for Saarthi Memory Service & CRUD API."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

from app.memory.normalizer import normalize_category_name
from app.storage.repository import MemoryRecord

MemoryCategory = Literal[
    "preference",
    "personal_context",
    "project_context",
    "goal",
    "fact",
    "workflow",
    "alias",
    "other",
]
MemoryStatus = Literal["pending", "active", "superseded"]
ApprovalSource = Literal["user_confirmed", "auto_preference", "manual"]
MemoryCaptureMode = Literal["ask", "auto_preferences", "manual_only"]
RetentionOption = Literal["30", "90", "365", "unlimited"]

MAX_MEMORY_CONTENT_CHARS = 600


class MemoryConsentAuthorization(BaseModel):
    """Explicit authorization metadata checked alongside Main boundary action headers."""

    model_config = ConfigDict(extra="forbid")

    approval_source: ApprovalSource
    explicit_user_confirmed: bool = False
    sensitive_consent_acknowledged: bool = False


class MemoryCreateRequest(BaseModel):
    """Validated payload for POST /api/v1/memories."""

    model_config = ConfigDict(extra="forbid")

    category: MemoryCategory
    content: str = Field(min_length=1, max_length=MAX_MEMORY_CONTENT_CHARS)
    entities: list[str] = Field(default_factory=list, max_length=12)
    source_conversation_id: str | None = Field(
        default=None,
        min_length=4,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    source_message_id: str | None = Field(
        default=None,
        min_length=4,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
    )
    is_pinned: bool = False
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    expires_at: str | None = Field(default=None, max_length=64)
    authorization: MemoryConsentAuthorization

    @field_validator("category", mode="before")
    @classmethod
    def validate_category(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Category must be a string.")
        return normalize_category_name(value)

    @field_validator("content")
    @classmethod
    def validate_clean_content(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Memory content must not contain null bytes.")
        trimmed = " ".join(value.split())
        if not trimmed:
            raise ValueError("Memory content cannot be blank.")
        if len(trimmed) > MAX_MEMORY_CONTENT_CHARS:
            raise ValueError(f"Memory content exceeds {MAX_MEMORY_CONTENT_CHARS} character limit.")
        return trimmed

    @field_validator("entities")
    @classmethod
    def clean_entities(cls, values: list[str]) -> list[str]:
        out: list[str] = []
        for item in values:
            trimmed = item.strip()
            if "\x00" in trimmed:
                raise ValueError("Entity tag must not contain null bytes.")
            if trimmed:
                out.append(trimmed[:64])
        return out


class MemoryUpdateRequest(BaseModel):
    """
    Validated payload for PATCH /api/v1/memories/{memory_id}.
    Immutable provenance fields (id, source_conversation_id, source_message_id,
    approval_source, created_at) are forbidden here by extra='forbid'.
    """

    model_config = ConfigDict(extra="forbid")

    category: MemoryCategory | None = None
    content: str | None = Field(default=None, min_length=1, max_length=MAX_MEMORY_CONTENT_CHARS)
    entities: list[str] | None = Field(default=None, max_length=12)
    is_pinned: bool | None = None
    status: Literal["active", "superseded"] | None = None
    expires_at: str | None = Field(default=None, max_length=64)
    clear_expires_at: bool = False
    sensitive_consent_acknowledged: bool = False

    @field_validator("category", mode="before")
    @classmethod
    def validate_optional_category(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Category must be a string.")
        return normalize_category_name(value)

    @field_validator("content")
    @classmethod
    def validate_optional_content(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if "\x00" in value:
            raise ValueError("Memory content must not contain null bytes.")
        trimmed = " ".join(value.split())
        if not trimmed:
            raise ValueError("Memory content cannot be blank.")
        return trimmed


class MemorySearchRequest(BaseModel):
    """Validated payload for POST /api/v1/memories/search."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=256)
    category: MemoryCategory | None = None
    status: MemoryStatus | None = "active"
    limit: int = Field(default=10, ge=1, le=25)

    @field_validator("category", mode="before")
    @classmethod
    def normalize_opt_category(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Category must be a string.")
        return normalize_category_name(value)

    @field_validator("query")
    @classmethod
    def clean_query(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Search query cannot be blank.")
        return trimmed


class MemoryProvenanceResponse(BaseModel):
    """Provenance metadata exposed safely without internal DB internals."""

    source_conversation_id: str | None = None
    source_message_id: str | None = None
    approval_source: str


class MemoryResponse(BaseModel):
    """Typed external Memory item representation."""

    id: str
    category: MemoryCategory
    content: str
    entities: list[str]
    is_pinned: bool
    confidence: float
    status: MemoryStatus
    sensitivity: str
    expires_at: str | None = None
    last_recalled_at: str | None = None
    created_at: str
    updated_at: str
    provenance: MemoryProvenanceResponse


class MemoryListResponse(BaseModel):
    """Paginated listing response."""

    items: list[MemoryResponse]
    page: int
    page_size: int
    total: int
    total_pages: int


class MemorySearchHit(BaseModel):
    """Single FTS5 search hit with normalized BM25 relevance score & provenance."""

    memory: MemoryResponse
    relevance_score: float


class MemorySearchResponse(BaseModel):
    """Bounded search response."""

    query: str
    items: list[MemorySearchHit]
    total_returned: int


class MemoryDeleteResponse(BaseModel):
    """Explicit single-record deletion acknowledgment."""

    id: str
    deleted: bool


class MemoryRetentionPolicy(BaseModel):
    """
    Independent consent & retention state (persisted in user_settings).
    Conversation history consent/retention stays strictly separate from long-term memory.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    memory_enabled: StrictBool = True
    memory_capture_mode: MemoryCaptureMode = "ask"
    memory_retention_days: RetentionOption = "unlimited"
    save_conversation_history: StrictBool = True
    conversation_retention_days: RetentionOption = "90"


class MemorySettingsResponse(BaseModel):
    """Sanitized external representation of persistent memory settings."""

    model_config = ConfigDict(extra="forbid")

    memory_enabled: StrictBool
    memory_capture_mode: MemoryCaptureMode
    memory_retention_days: RetentionOption
    save_conversation_history: StrictBool
    conversation_retention_days: RetentionOption
    updated_at: str


class MemorySettingsUpdateRequest(BaseModel):
    """
    Strict partial update payload for PATCH /api/v1/memories/settings.
    Rejects unknown keys, type coercion ('true'/1 -> bool), explicit nulls, and empty {}.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    memory_enabled: StrictBool | None = None
    memory_capture_mode: MemoryCaptureMode | None = None
    memory_retention_days: RetentionOption | None = None
    save_conversation_history: StrictBool | None = None
    conversation_retention_days: RetentionOption | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_empty_or_null_values(cls, data: object) -> object:
        if not isinstance(data, dict):
            raise ValueError("Settings update payload must be a JSON object.")
        if not data:
            raise ValueError("At least one memory setting field must be provided.")
        for key, val in data.items():
            if val is None:
                raise ValueError(f"Setting '{key}' cannot be null.")
        return data


def memory_record_to_response(record: MemoryRecord) -> MemoryResponse:
    """Map internal StorageRepository record cleanly into external MemoryResponse DTO."""
    try:
        parsed_entities = json.loads(record.entities_json)
        entities = (
            [str(item) for item in parsed_entities] if isinstance(parsed_entities, list) else []
        )
    except json.JSONDecodeError:
        entities = []

    return MemoryResponse(
        id=record.id,
        category=record.category,  # type: ignore[arg-type]
        content=record.content,
        entities=entities,
        is_pinned=record.is_pinned,
        confidence=record.confidence,
        status=record.status,  # type: ignore[arg-type]
        sensitivity=record.sensitivity,
        expires_at=record.expires_at,
        last_recalled_at=record.last_recalled_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
        provenance=MemoryProvenanceResponse(
            source_conversation_id=record.source_conversation_id,
            source_message_id=record.source_message_id,
            approval_source=record.approval_source,
        ),
    )
