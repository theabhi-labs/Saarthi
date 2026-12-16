"""Standardized AI provider error taxonomy and safe application exceptions."""

from __future__ import annotations

from enum import StrEnum


class AIErrorCode(StrEnum):
    """Safe error codes returned across backend API and Electron IPC."""

    MISSING_CREDENTIALS = "MISSING_CREDENTIALS"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    RATE_LIMITED = "RATE_LIMITED"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    NETWORK_TIMEOUT = "NETWORK_TIMEOUT"
    NETWORK_INTERRUPTED = "NETWORK_INTERRUPTED"
    INVALID_REQUEST = "INVALID_REQUEST"
    CONTEXT_TOO_LARGE = "CONTEXT_TOO_LARGE"
    REQUEST_CANCELLED = "REQUEST_CANCELLED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class AIProviderError(Exception):
    """Exception mapping upstream SDK/network errors to safe client messages."""

    def __init__(
        self,
        code: AIErrorCode,
        safe_message: str,
        http_status: int = 502,
        retryable: bool = False,
    ) -> None:
        super().__init__(safe_message)
        self.code = code
        self.safe_message = safe_message
        self.http_status = http_status
        self.retryable = retryable
