"""Strict SAARTHI_DATA_DIR and database path validation helpers."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.storage.exceptions import StorageInitializationError

DATABASE_FILENAME = "saarthi.db"
BACKUPS_DIRNAME = "backups"

# Prevent accidental writes directly into Windows OS roots or arbitrary system directories.
_FORBIDDEN_WINDOWS_ROOTS = (
    "\\windows",
    "\\program files",
    "\\program files (x86)",
    "\\programdata",
)


@dataclass(frozen=True)
class ResolvedDatabasePaths:
    """Validated filesystem paths (or explicit ':memory:') for Saarthi SQLite storage."""

    is_memory: bool
    data_dir: Path | None
    db_file: Path | None
    backups_dir: Path | None

    @property
    def sqlite_target(self) -> str:
        """Return the string argument to pass into sqlite3.connect."""
        if self.is_memory or self.db_file is None:
            return ":memory:"
        return str(self.db_file)


def _reject_traversal_or_control(raw_value: str, label: str) -> None:
    if not raw_value or not raw_value.strip():
        raise StorageInitializationError(f"{label} must not be empty.")
    if "\x00" in raw_value:
        raise StorageInitializationError(f"{label} contains illegal null byte.")
    normalized = raw_value.replace("/", "\\")
    parts = [part for part in normalized.split("\\") if part]
    if ".." in parts:
        raise StorageInitializationError(f"{label} must not contain '..' path traversal segments.")


def _is_reparse_or_symlink(path_obj: Path) -> bool:
    if not path_obj.exists():
        return False
    if path_obj.is_symlink():
        return True
    is_junction = getattr(os.path, "isjunction", None)
    return bool(callable(is_junction) and is_junction(path_obj))


def _validate_directory_safety(dir_path: Path) -> None:
    if not dir_path.is_absolute():
        raise StorageInitializationError("SAARTHI_DATA_DIR must be an absolute directory path.")

    resolved = Path(os.path.realpath(dir_path))
    lower_str = str(resolved).lower().rstrip("\\")

    # Reject drive root directly (e.g. C:\) or Windows system directories.
    if len(resolved.parts) <= 1:
        raise StorageInitializationError("SAARTHI_DATA_DIR cannot be a filesystem root.")
    for forbidden in _FORBIDDEN_WINDOWS_ROOTS:
        if forbidden in lower_str and "temp" not in lower_str:
            raise StorageInitializationError("SAARTHI_DATA_DIR points to a protected OS directory.")

    if dir_path.exists():
        if _is_reparse_or_symlink(dir_path):
            raise StorageInitializationError(
                "SAARTHI_DATA_DIR must not be a symlink or Windows junction."
            )
        if not dir_path.is_dir():
            raise StorageInitializationError("SAARTHI_DATA_DIR must point to a directory.")


def resolve_database_paths(
    *,
    data_dir: str | None = None,
    db_path_override: str | None = None,
    allow_db_path_override: bool = False,
) -> ResolvedDatabasePaths:
    """
    Validate SAARTHI_DATA_DIR / SAARTHI_DB_PATH and create secure subdirectories.
    Production SAARTHI_DB_PATH overrides are rejected unless allow_db_path_override=True.
    Never exposes or reads arbitrary renderer-controlled paths.
    """
    if db_path_override is not None:
        if not allow_db_path_override:
            raise StorageInitializationError(
                "SAARTHI_DB_PATH override is blocked outside explicit dev/test configuration."
            )
        trimmed = db_path_override.strip()
        if trimmed == ":memory:":
            return ResolvedDatabasePaths(
                is_memory=True, data_dir=None, db_file=None, backups_dir=None
            )
        _reject_traversal_or_control(trimmed, "SAARTHI_DB_PATH")
        candidate = Path(trimmed)
        if not candidate.is_absolute():
            raise StorageInitializationError("SAARTHI_DB_PATH must be absolute or ':memory:'.")
        if candidate.name != DATABASE_FILENAME and not candidate.name.endswith(".db"):
            raise StorageInitializationError("SAARTHI_DB_PATH must point to a .db file.")
        parent = candidate.parent
        _validate_directory_safety(parent)
        parent.mkdir(parents=True, exist_ok=True)
        resolved_parent = Path(os.path.realpath(parent))
        resolved_db = resolved_parent / candidate.name
        if _is_reparse_or_symlink(resolved_db):
            raise StorageInitializationError("Database file must not be a symlink or junction.")
        backups = resolved_parent / BACKUPS_DIRNAME
        if _is_reparse_or_symlink(backups):
            raise StorageInitializationError("Backups directory must not be a symlink or junction.")
        backups.mkdir(parents=True, exist_ok=True)
        return ResolvedDatabasePaths(
            is_memory=False,
            data_dir=resolved_parent,
            db_file=resolved_db,
            backups_dir=backups,
        )

    if data_dir is not None:
        trimmed_dir = data_dir.strip()
        _reject_traversal_or_control(trimmed_dir, "SAARTHI_DATA_DIR")
        raw_dir = Path(trimmed_dir)
        _validate_directory_safety(raw_dir)
        try:
            raw_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageInitializationError(
                f"Unable to prepare database directory: {exc}"
            ) from exc
        resolved_dir = Path(os.path.realpath(raw_dir))
        db_file = resolved_dir / DATABASE_FILENAME
        if _is_reparse_or_symlink(db_file):
            raise StorageInitializationError("Database file must not be a symlink or junction.")
        backups = resolved_dir / BACKUPS_DIRNAME
        if _is_reparse_or_symlink(backups):
            raise StorageInitializationError("Backups directory must not be a symlink or junction.")
        backups.mkdir(parents=True, exist_ok=True)
        return ResolvedDatabasePaths(
            is_memory=False,
            data_dir=resolved_dir,
            db_file=db_file,
            backups_dir=backups,
        )

    # Standalone import / unit check without Main-provided SAARTHI_DATA_DIR uses ephemeral RAM only.
    return ResolvedDatabasePaths(is_memory=True, data_dir=None, db_file=None, backups_dir=None)
