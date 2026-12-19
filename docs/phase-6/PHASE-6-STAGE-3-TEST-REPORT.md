# Saarthi — Phase 6 Stage 3 Test & Performance Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S3-TEST` |
| **Date** | 2026-12-19 |
| **Test Hardware** | Windows 11 (`10.0.26300`), AMD Ryzen 5 5500U (`6C/12T`), `5.85 GB` usable RAM |

---

## 1. Functional, Security & Migration Test Matrix

All automated storage tests execute exclusively against ephemeral `pytest` `tmp_path` directories (`0` reads/writes to any real user profile directory):

| # | Requirement Coverage | Automated Test (`test_storage_foundation.py` / `data-dir-security.test.ts`) | Result |
| :--- | :--- | :--- | :--- |
| 1 | `DbWorker` single-thread ownership (`check_same_thread=True`) | `test_db_worker_thread_ownership_and_wal_fk_fts5_configuration` | **PASSED** |
| 2 | Serialized concurrent async writes (40 parallel tasks) | `test_serialized_concurrent_operations_and_queue_limit` | **PASSED** |
| 3 | Bounded queue saturation (`max_queue_size=2` -> `StorageBusyError`) | `test_serialized_concurrent_operations_and_queue_limit` | **PASSED** |
| 4 | Task cancellation without breaking active transactions | `test_worker_cancellation_and_clean_shutdown` | **PASSED** |
| 5 | Clean shutdown (reject new work, flush WAL, close owning thread) | `test_worker_cancellation_and_clean_shutdown` | **PASSED** |
| 6 | WAL mode, `synchronous=NORMAL`, `busy_timeout=5000` | `test_db_worker_thread_ownership_and_wal_fk_fts5_configuration` | **PASSED** |
| 7 | `foreign_keys=ON` enforcement (`IntegrityError` on orphan message) | `test_foreign_key_enforcement_and_conversation_deletion_propagation` | **PASSED** |
| 8 | FTS5 probe active + fail-closed when missing | `test_corrupt_database_and_missing_fts5_fail_closed` | **PASSED** |
| 9–11 | Fresh `0001_initial_memory.sql`, repeated idempotency, mid-v2 rollback, backup & SHA-256 tamper rejection | `test_migrations_fresh_repeated_rollback_and_checksum_validation` | **PASSED** |
| 12 | Corrupt DB header rejected fail-closed by `DbWorker` & `create_app` | `test_corrupt_database_and_missing_fts5_fail_closed` | **PASSED** |
| 13 | FTS5 `INSERT`, `UPDATE` (old token removed), `DELETE` (zero stale hits), safe query escaping | `test_fts5_insert_update_delete_sync_and_safe_query_escaping` | **PASSED** |
| 14 | Conversation `ON DELETE CASCADE` messages & `SET NULL` vs explicit cascade memory delete | `test_foreign_key_enforcement_and_conversation_deletion_propagation` | **PASSED** |
| 15 | Backend + Electron Main path validation & `SAARTHI_DATA_DIR` env injection | `test_database_path_validation_...` + `data-dir-security.test.ts` | **PASSED** |
| 16 | Incognito DB denial & forged `incog_` prefix / untrusted context rejection | `test_incognito_security_boundary_and_secret_rejection` | **PASSED** |
| 17 | Zero secrets (`AIza*`, `sk-*`, `Bearer`, JWT, PEM, passwords) stored + internal `clear_all_data_internal` | `test_incognito_security_boundary_...` + `test_clear_all_data_internal_and_10k_fts5_benchmark` | **PASSED** |

---

## 2. Measured Performance Results vs Stage 2 Targets

Measured directly on the Windows 11 host (`Python 3.12.4`, `SQLite 3.45.3` WAL, temporary local NVMe directory):

| Metric | Stage 2 Target | Observed Actual Measurement | Status |
| :--- | :--- | :--- | :--- |
| **Database Startup & `0001` Migration** | `<= 100 ms` | **`44.69–74.46 ms`** (`worker_init = 43.35–70.71 ms`) | **MEETS TARGET** |
| **Single Memory Insert Latency** | `<= 15 ms` P95 | **`0.61 ms`** (`1.18 ms` P95 over 25 sequential writes) | **MEETS TARGET** |
| **Concurrent Batch (50 async writes)** | Serialized cleanly without locks | **`20.36 ms`** (`0` errors, `50/50` committed) | **MEETS TARGET** |
| **FTS5 Retrieval across 10,000 rows (`NFR-005`)** | `<= 50 ms` P95 | **`15.95 ms`** single benchmark / **`29.18 ms`** P95 over 20 queries (`4.00 MB` DB size for 10k rows) | **MEETS TARGET** |
| **Python Sidecar RAM Overhead (In-Memory vs File DB `DbWorker`)** | `+5 to +15 MB` | **`+0.15 MB`** (`78.88 MB` -> `79.03 MB` FastAPI Uvicorn working set) | **MEETS TARGET** |
| **Graceful Shutdown & WAL Checkpoint (`NFR-023`)** | `<= 250 ms` | **`2.55–7.65 ms`** (`WAL_LEFT=False` — `.db-wal` truncated & removed cleanly) | **MEETS TARGET** |

---

## 3. Repository Validation Results

Executed `powershell -ExecutionPolicy Bypass -File ".\scripts\validate.ps1"` after all Stage 3 edits:
- **Desktop (`apps/desktop`):** ESLint `0`, Prettier `0`, TypeScript (`main`/`preload`/`renderer`/`tests`) `0`, Vitest **`9 files / 48 tests passed`**, Vite build clean, `npm audit --audit-level=high` **`0` vulnerabilities**.
- **Backend (`apps/backend`):** Ruff lint & format `0` errors across `53` Python files, MyPy `--strict` `0` errors across `53` files, Pytest **`43 / 43 passed`**, `pip-licenses` **`51` packages checked, `0` AGPL**.
- **Hygiene (`validate_repo.py`):** Passed.
