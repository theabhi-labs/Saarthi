"""Typed storage, migration, secret-guard, and Incognito boundary exceptions."""

from __future__ import annotations


class StorageError(Exception):
    """Base error for Saarthi local SQLite storage operations."""


class StorageInitializationError(StorageError):
    """Raised when database path validation, PRAGMA checks, or startup fails (fail-closed)."""


class StorageMigrationError(StorageError):
    """Raised when schema migrations fail, checksums mismatch, or DB integrity fails."""


class StorageBusyError(StorageError):
    """Raised when the bounded DbWorker queue is saturated or shutting down."""


class StorageCancelledError(StorageError):
    """Raised when a queued database operation is cancelled before execution."""


class SecretStorageRejectedError(StorageError):
    """Raised when content containing secrets/credentials is blocked from SQLite storage."""


class StorageAccessDeniedError(StorageError):
    """Raised when database operations are denied (e.g., trusted Incognito session)."""


class CitationEligibilityStaleError(StorageAccessDeniedError):
    """Raised when policy or memory mutations invalidated citations while remaining Normal."""


class ApprovalAlreadyUsedStorageError(StorageError):
    """Raised atomically when a single-use approval token ID was already consumed."""
