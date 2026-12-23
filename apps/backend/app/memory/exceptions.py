"""Typed domain exceptions for Saarthi Memory Service."""

from __future__ import annotations


class MemoryServiceError(Exception):
    """Base error mapped cleanly to HTTP error envelopes without leaking internals."""

    def __init__(self, *, code: str, message: str, http_status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


class MemoryNotFoundError(MemoryServiceError):
    def __init__(self, memory_id: str) -> None:
        super().__init__(
            code="MEMORY_NOT_FOUND",
            message=f"Memory record '{memory_id}' was not found.",
            http_status=404,
        )


class MemoryDuplicateError(MemoryServiceError):
    def __init__(self, existing_id: str) -> None:
        super().__init__(
            code="DUPLICATE_MEMORY",
            message=f"An equivalent active memory already exists ({existing_id}).",
            http_status=409,
        )


class MemoryValidationError(MemoryServiceError):
    def __init__(self, message: str, *, code: str = "INVALID_MEMORY_REQUEST") -> None:
        super().__init__(
            code=code,
            message=message,
            http_status=422,
        )


class MemorySensitiveRejectedError(MemoryServiceError):
    def __init__(self, message: str, *, code: str = "SENSITIVE_CONTENT_CONSENT_REQUIRED") -> None:
        super().__init__(
            code=code,
            message=message,
            http_status=422,
        )


class MemoryAuthorizationError(MemoryServiceError):
    def __init__(self, message: str, *, code: str = "MEMORY_AUTHORIZATION_REQUIRED") -> None:
        super().__init__(
            code=code,
            message=message,
            http_status=403,
        )


class MemoryConflictError(MemoryServiceError):
    def __init__(self, message: str, *, code: str = "PROPOSAL_CONFLICT") -> None:
        super().__init__(
            code=code,
            message=message,
            http_status=409,
        )


class MemoryPolicyUnavailableError(MemoryServiceError):
    def __init__(
        self,
        message: str = "Persisted memory retention policy is corrupted or cannot be verified.",
        *,
        code: str = "MEMORY_POLICY_UNAVAILABLE",
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            http_status=503,
        )
