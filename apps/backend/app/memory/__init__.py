"""Saarthi Phase 6 Stage 4 Memory Service package."""

from app.memory.exceptions import (
    MemoryAuthorizationError,
    MemoryDuplicateError,
    MemoryNotFoundError,
    MemorySensitiveRejectedError,
    MemoryServiceError,
    MemoryValidationError,
)
from app.memory.normalizer import (
    CANONICAL_MEMORY_CATEGORIES,
    build_normalized_keywords,
    expand_search_query_for_fts,
    normalize_category_name,
)
from app.memory.schemas import (
    MemoryCategory,
    MemoryConsentAuthorization,
    MemoryCreateRequest,
    MemoryDeleteResponse,
    MemoryListResponse,
    MemoryResponse,
    MemoryRetentionPolicy,
    MemorySearchHit,
    MemorySearchRequest,
    MemorySearchResponse,
    MemorySettingsResponse,
    MemorySettingsUpdateRequest,
    MemoryUpdateRequest,
)
from app.memory.service import MemoryService

__all__ = [
    "CANONICAL_MEMORY_CATEGORIES",
    "MemoryAuthorizationError",
    "MemoryCategory",
    "MemoryConsentAuthorization",
    "MemoryCreateRequest",
    "MemoryDeleteResponse",
    "MemoryDuplicateError",
    "MemoryListResponse",
    "MemoryNotFoundError",
    "MemoryResponse",
    "MemoryRetentionPolicy",
    "MemorySearchHit",
    "MemorySearchRequest",
    "MemorySearchResponse",
    "MemorySensitiveRejectedError",
    "MemoryService",
    "MemoryServiceError",
    "MemorySettingsResponse",
    "MemorySettingsUpdateRequest",
    "MemoryUpdateRequest",
    "MemoryValidationError",
    "build_normalized_keywords",
    "expand_search_query_for_fts",
    "normalize_category_name",
]
