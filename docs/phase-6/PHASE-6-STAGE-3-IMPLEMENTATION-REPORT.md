# Saarthi — Phase 6 Stage 3 Implementation Report
## SQLite Database, DbWorker & Migration Foundation

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S3-IMPL` |
| **Date** | 2026-12-19 |
| **Scope** | Phase 6 Stage 3 Only (Storage, `DbWorker`, Migrations & Lifecycle Foundation) |
| **Dependencies Added** | **0 new pip/npm packages** (Python 3.12 stdlib `sqlite3` `3.45.3` + `FTS5` used) |

---

## 1. Files Created & Modified

### Electron Main (`apps/desktop`)
- `apps/desktop/src/main/security.ts`: Added `validateAndResolveDataDir(rawDir)` enforcing non-empty absolute path checks, rejecting null bytes, `..` traversal, filesystem roots, Windows protected folders (`\Windows`, `\Program Files`, `\ProgramData`), and symlinks/junctions before directory creation.
- `apps/desktop/src/main/sidecar.ts`: Added optional `dataDir` in `SidecarSupervisorOptions`, validating and injecting `SAARTHI_DATA_DIR` strictly into the spawned Python child environment (never exposed to Renderer).
- `apps/desktop/src/main/index.ts`: Configured `SidecarSupervisor` with `dataDir: path.join(app.getPath('userData'), 'data')`.
- `apps/desktop/tests/data-dir-security.test.ts`: Verified directory traversal denial and `SAARTHI_DATA_DIR` env injection.

### Python Backend (`apps/backend`)
- `apps/backend/pyproject.toml`: Added `[tool.setuptools.package-data]` (`"app.storage.migrations" = ["*.sql"]`) so SQL migrations distribute cleanly in packages/builds.
- `apps/backend/app/core/config.py`: Added `data_dir` (`SAARTHI_DATA_DIR`), `db_path_override` (`SAARTHI_DB_PATH`), and `db_queue_maxsize` (`128` default).
- `apps/backend/app/main.py`: Initialized `DbWorker`, `IncognitoSessionRegistry`, and `StorageRepository` at app creation (fail-closed on storage/migration errors), and hooked `await db_worker.close()` into both FastAPI `lifespan` teardown and `/api/v1/system/shutdown`.
- `apps/backend/app/storage/`:
  - `exceptions.py`: Typed exceptions (`StorageInitializationError`, `StorageMigrationError`, `StorageBusyError`, `StorageCancelledError`, `SecretStorageRejectedError`, `StorageAccessDeniedError`).
  - `paths.py`: Strict `resolve_database_paths()` targeting `saarthi.db` + `backups/` (ephemeral `:memory:` only when neither `SAARTHI_DATA_DIR` nor `SAARTHI_DB_PATH` is set).
  - `migrations/0001_initial_memory.sql`: Forward-only schema creating `schema_migrations`, `user_settings`, `conversations`, `messages`, `memory_items`, `memory_fts` (`unicode61 remove_diacritics 2`), and INSERT/UPDATE/DELETE FTS5 synchronization triggers.
  - `migrator.py`: SQL statement splitter preserving `BEGIN ... END;` trigger blocks cleanly inside atomic `BEGIN IMMEDIATE ... COMMIT` transactions (rolling back cleanly on mid-script failures), SHA-256 checksum validation, `PRAGMA quick_check` / `foreign_key_check` guards, and max-3 pre-migration `sqlite3.Connection.backup()` snapshots.
  - `db_worker.py`: Single dedicated daemon thread (`saarthi-db-worker`) opening/using/closing `sqlite3.Connection` (`check_same_thread=True`, `isolation_level=None`), verifying `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`, and `FTS5` availability; executing work items from bounded `queue.Queue` returning via `asyncio.Future` with cancellation safety, shutdown admission gating, and `PRAGMA wal_checkpoint(TRUNCATE)` on close.
  - `fts_safety.py`: Safe double-quoted FTS5 literal tokenizer (`build_safe_fts5_match_query`).
  - `secret_guard.py`: Pre-persistence credential/API key/token blocker (`assert_no_secrets`).
  - `incognito.py`: Backend-authoritative `IncognitoSessionRegistry` denying persistence without trusting raw client `incog_` strings.
  - `repository.py`: Internal database-level lifecycle primitives (conversation CRUD, message cascade delete, `source_conversation_id` `SET NULL` vs explicit cascade, memory CRUD/FTS search, `checkpoint_wal()`, internal `clear_all_data_internal()`).
- `apps/backend/tests/test_storage_foundation.py`: Automated verification of all Stage 3 requirements & 10k-row benchmark.

---

## 2. Deletion & WAL Guarantees Documented Honestly

- Deleting individual `memory_items` or `conversations` uses immediate transactional `DELETE FROM ...` statements, firing `trg_memory_ad` / `ON DELETE CASCADE` cleanly so no soft-deleted ghost text rows linger in SQLite or `memory_fts`.
- Shutdown executes `PRAGMA wal_checkpoint(TRUNCATE)` and closes the database cleanly on its owning thread, folding `-wal` frames into `saarthi.db` cleanly.
- `clear_all_data_internal()` deletes all persisted rows transactionally, clears the in-memory `IncognitoSessionRegistry`, runs `PRAGMA wal_checkpoint(TRUNCATE)` + `VACUUM` + final `wal_checkpoint(TRUNCATE)`, and deletes `.db` backup files in `backups/`.
- **Explicit Storage Limitation:** While `VACUUM` rebuilds active database pages cleanly at the SQLite file level, Saarthi **cannot guarantee forensic block-level erasure** on Windows SSDs with wear leveling, NTFS pagefile/hibernation artifacts, or Windows Volume Shadow Copy (`VSS`) snapshots.

---

## 3. Out-of-Scope Boundaries Respected

Zero Stage 4 or later features were implemented: no public HTTP memory/wipe/incognito endpoints, no Gemini prompt updates, no Gemini memory extraction or retrieval injection, no local embeddings/vectors, no UI views (`Memory Inspector` / `Conversations Archive` remain placeholders), and zero modifications to Phase 5 voice behavior.
