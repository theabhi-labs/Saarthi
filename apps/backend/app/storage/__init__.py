"""Saarthi Phase 6 Stage 3 local SQLite persistence, DbWorker, and migration package."""

from app.storage.db_worker import DbStatus, DbWorker
from app.storage.exceptions import (
    SecretStorageRejectedError,
    StorageAccessDeniedError,
    StorageBusyError,
    StorageCancelledError,
    StorageError,
    StorageInitializationError,
    StorageMigrationError,
)
from app.storage.fts_safety import build_safe_fts5_match_query
from app.storage.incognito import IncognitoSessionRegistry, TrustedSessionContext
from app.storage.migrator import MigrationSummary, load_migration_scripts, run_migrations
from app.storage.paths import DATABASE_FILENAME, ResolvedDatabasePaths, resolve_database_paths
from app.storage.repository import (
    ConversationRecord,
    MemoryRecord,
    MessageRecord,
    StorageRepository,
)
from app.storage.secret_guard import assert_no_secrets, contains_secret_pattern

__all__ = [
    "ConversationRecord",
    "DATABASE_FILENAME",
    "DbStatus",
    "DbWorker",
    "IncognitoSessionRegistry",
    "MemoryRecord",
    "MessageRecord",
    "MigrationSummary",
    "ResolvedDatabasePaths",
    "SecretStorageRejectedError",
    "StorageAccessDeniedError",
    "StorageBusyError",
    "StorageCancelledError",
    "StorageError",
    "StorageInitializationError",
    "StorageMigrationError",
    "StorageRepository",
    "TrustedSessionContext",
    "assert_no_secrets",
    "build_safe_fts5_match_query",
    "contains_secret_pattern",
    "load_migration_scripts",
    "resolve_database_paths",
    "run_migrations",
]
