"""Forward-only atomic SQLite migration runner with backup & integrity checks (NFR-042)."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.storage.exceptions import StorageMigrationError

_MIGRATION_FILE_RE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")
_DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
MAX_PRE_MIGRATION_BACKUPS = 3


@dataclass(frozen=True)
class MigrationScript:
    """Validated immutable migration script metadata."""

    version: int
    name: str
    sql: str
    checksum_sha256: str


@dataclass(frozen=True)
class MigrationSummary:
    """Outcome summary returned after verifying and running migrations."""

    current_version: int
    newly_applied: list[int]
    backup_created: Path | None


def load_migration_scripts(migrations_dir: Path | None = None) -> list[MigrationScript]:
    """Discover, validate, and checksum numbered SQL migrations in ascending order."""
    directory = migrations_dir or _DEFAULT_MIGRATIONS_DIR
    if not directory.is_dir():
        raise StorageMigrationError(f"Migrations directory missing: {directory}")

    scripts: list[MigrationScript] = []
    seen_versions: set[int] = set()
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix != ".sql":
            continue
        match = _MIGRATION_FILE_RE.match(path.name)
        if not match:
            raise StorageMigrationError(f"Invalid migration filename format: {path.name}")
        version = int(match.group(1))
        if version <= 0 or version in seen_versions:
            raise StorageMigrationError(f"Duplicate or invalid migration version: {path.name}")
        seen_versions.add(version)
        raw_sql = path.read_text(encoding="utf-8")
        digest = hashlib.sha256(raw_sql.encode("utf-8")).hexdigest()
        scripts.append(
            MigrationScript(
                version=version,
                name=path.name,
                sql=raw_sql,
                checksum_sha256=digest,
            )
        )

    scripts.sort(key=lambda item: item.version)
    return scripts


def split_sql_statements(sql_script: str) -> list[str]:
    """
    Split SQL into individual executable statements while keeping BEGIN ... END; triggers intact.
    Avoids sqlite3.executescript()'s implicit auto-commit so migrations roll back atomically.
    """
    statements: list[str] = []
    buffer: list[str] = []
    in_single_quote = False
    in_double_quote = False
    in_line_comment = False
    in_trigger_body = False
    i = 0
    n = len(sql_script)

    while i < n:
        ch = sql_script[i]
        nxt = sql_script[i + 1] if i + 1 < n else ""

        if in_line_comment:
            buffer.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue

        if not in_single_quote and not in_double_quote and ch == "-" and nxt == "-":
            in_line_comment = True
            buffer.append(ch)
            i += 1
            continue

        if ch == "'" and not in_double_quote:
            in_single_quote = not in_single_quote
            buffer.append(ch)
            i += 1
            continue

        if ch == '"' and not in_single_quote:
            in_double_quote = not in_double_quote
            buffer.append(ch)
            i += 1
            continue

        buffer.append(ch)

        if not in_single_quote and not in_double_quote:
            joined = "".join(buffer)
            if (
                not in_trigger_body
                and re.search(r"\bCREATE\s+(?:TEMP(?:ORARY)?\s+)?TRIGGER\b", joined, re.IGNORECASE)
                and re.search(r"\bBEGIN\s*$", joined, re.IGNORECASE)
            ):
                in_trigger_body = True
            if ch == ";":
                if in_trigger_body:
                    if re.search(r"\bEND\s*;\s*$", joined, re.IGNORECASE):
                        stmt = joined.strip()
                        if stmt:
                            statements.append(stmt)
                        buffer = []
                        in_trigger_body = False
                else:
                    stmt = joined.strip()
                    if stmt:
                        statements.append(stmt)
                    buffer = []
        i += 1

    trailing = "".join(buffer).strip()
    if trailing:
        statements.append(trailing)
    return [stmt for stmt in statements if not _is_comment_only(stmt)]


def _is_comment_only(stmt: str) -> bool:
    for line in stmt.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("--"):
            return False
    return True


def verify_sqlite_integrity(conn: sqlite3.Connection) -> None:
    """Run SQLite quick_check and verify clean status, failing closed on corruption."""
    try:
        rows = conn.execute("PRAGMA quick_check;").fetchall()
    except sqlite3.DatabaseError as exc:
        raise StorageMigrationError(f"Database file is unreadable or corrupt: {exc}") from exc
    if not rows or rows[0][0] != "ok":
        detail = rows[0][0] if rows else "unknown error"
        raise StorageMigrationError(f"Database integrity check failed: {detail}")


def _create_pre_migration_backup(
    conn: sqlite3.Connection,
    *,
    backups_dir: Path,
    from_version: int,
) -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup_path = backups_dir / f"saarthi.pre-v{from_version:04d}-{timestamp}.bak.db"
    backup_conn = sqlite3.connect(str(backup_path))
    try:
        conn.backup(backup_conn)
    finally:
        backup_conn.close()

    # Keep only the latest MAX_PRE_MIGRATION_BACKUPS pre-migration files
    existing = sorted(backups_dir.glob("saarthi.pre-v*.bak.db"), key=lambda p: p.name, reverse=True)
    for stale in existing[MAX_PRE_MIGRATION_BACKUPS:]:
        stale.unlink(missing_ok=True)
    return backup_path


def run_migrations(
    conn: sqlite3.Connection,
    *,
    backups_dir: Path | None = None,
    scripts: list[MigrationScript] | None = None,
) -> MigrationSummary:
    """
    Execute pending forward-only SQL migrations atomically inside explicit transactions.
    Rejects unknown applied versions or tampered/mismatched migration checksums.
    """
    verify_sqlite_integrity(conn)
    available = load_migration_scripts() if scripts is None else scripts
    by_version = {item.version: item for item in available}

    has_table = (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        is not None
    )

    applied: dict[int, str] = {}
    if has_table:
        rows = conn.execute(
            "SELECT version, checksum_sha256 FROM schema_migrations ORDER BY version ASC"
        ).fetchall()
        for ver, checksum in rows:
            if not isinstance(ver, int) or ver not in by_version:
                raise StorageMigrationError(
                    f"Unknown or unsupported applied schema version in database: {ver}"
                )
            if checksum != by_version[ver].checksum_sha256:
                raise StorageMigrationError(
                    f"Migration checksum mismatch for version {ver} ({by_version[ver].name})."
                )
            applied[ver] = str(checksum)

    pending = [item for item in available if item.version not in applied]
    if not pending:
        current = max(applied.keys(), default=0)
        return MigrationSummary(current_version=current, newly_applied=[], backup_created=None)

    backup_path: Path | None = None
    if backups_dir is not None and has_table and applied:
        backup_path = _create_pre_migration_backup(
            conn,
            backups_dir=backups_dir,
            from_version=max(applied.keys(), default=0),
        )

    applied_now: list[int] = []
    for script in pending:
        statements = split_sql_statements(script.sql)
        conn.execute("BEGIN IMMEDIATE;")
        try:
            for stmt in statements:
                conn.execute(stmt)
            now_iso = datetime.now(UTC).isoformat()
            conn.execute(
                """
                INSERT INTO schema_migrations (version, name, checksum_sha256, applied_at)
                VALUES (?, ?, ?, ?)
                """,
                (script.version, script.name, script.checksum_sha256, now_iso),
            )
            conn.execute("COMMIT;")
            applied_now.append(script.version)
        except Exception as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise StorageMigrationError(
                f"Migration v{script.version} ({script.name}) failed and rolled back: {exc}"
            ) from exc

    # Verify foreign-key invariants cleanly after migration
    fk_issues = conn.execute("PRAGMA foreign_key_check;").fetchall()
    if fk_issues:
        raise StorageMigrationError("Foreign key check failed immediately after migration.")

    current_version = max(applied_now, default=max(applied.keys(), default=0))
    return MigrationSummary(
        current_version=current_version,
        newly_applied=applied_now,
        backup_created=backup_path,
    )
