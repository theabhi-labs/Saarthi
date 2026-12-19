# Saarthi — Phase 6 Stage 4 Test & Performance Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S4-TEST` |
| **Date** | 2026-12-19 |
| **Test Hardware** | Windows 11, Python `3.12.4`, SQLite `3.45.3` (WAL + FTS5) |
| **Test Scope** | Isolated `pytest` temporary SQLite databases & FastAPI `TestClient` (no user profile DB touched) |

---

## 1. Stage 4 Automated Test Matrix (`tests/test_memory_service_and_api.py`)

| # | Test Function | Coverage Verified | Result |
| :--- | :--- | :--- | :--- |
| 1 | `test_memory_crud_categories_update_provenance_and_delete` | Create/read/update/delete across all 8 canonical categories + label aliases, immutable provenance (`extra='forbid'` `422` on `source_conversation_id`/`approval_source`/`created_at`), FTS purge on delete, `404` on unknown ID | **PASSED** |
| 2 | `test_hinglish_devanagari_search_pagination_filtering_and_duplicates` | Hinglish (`pasnd`), Devanagari (`नाम`, `पसंद`), and synonym (`concise`/`chhota`) FTS5 recall, category/status filters, pagination, duplicate `409 DUPLICATE_MEMORY`, invalid category `422` | **PASSED** |
| 3 | `test_memory_security_auth_consent_secrets_sensitive_sqli_and_incognito` | `401` missing/invalid bearer token, `403` missing `X-Saarthi-Memory-Action` header, `manual_only` & `auto_preference` policy enforcement, `422 SECRET_DETECTED`, `422 SENSITIVE_CONTENT_CONSENT_REQUIRED`, `422 INVALID_SOURCE_CONVERSATION`, SQLi/FTSi resilience, Incognito header/session/spoofed `incog_` prefix denial (`403 INCOGNITO_PERSISTENCE_DENIED`) | **PASSED** |
| 4 | `test_shutdown_blocks_subsequent_memory_requests` | `503 SERVICE_SHUTTING_DOWN` enforcement once sidecar shutdown begins | **PASSED** |
| 5 | `test_stage4_memory_api_performance_10k_records_and_concurrency` | 10,000-record CRUD/pagination/FTS5 benchmark + `asyncio.gather` concurrent service searches (`25` parallel lookups, zero errors) | **PASSED** |

All `10` Stage 3 storage tests in `tests/test_storage_foundation.py` (with `0002` schema version expectations updated) also **PASSED** (`15 / 15` combined in focused run).

---

## 2. Measured Stage 4 Latency & Memory Benchmark (`10,000` Memory Records)

Measured directly on the Windows development host against a real temporary WAL-mode `saarthi.db` through FastAPI `TestClient` + `MemoryService`:

### API & Service Operation Latencies (`[STAGE4_BENCH]`)
| Operation | Observed Measurement | Notes |
| :--- | :--- | :--- |
| **Create Memory (`POST /api/v1/memories`)** | **`4.75 ms`** | Includes secret/sensitive checks, duplicate check, Hinglish keyword normalization, SQLite commit & FTS5 trigger |
| **Get Memory (`GET /api/v1/memories/{id}`)** | **`2.51 ms`** | Parameterized primary-key lookup |
| **Update Memory (`PATCH /api/v1/memories/{id}`)** | **`7.51 ms`** | Re-validates safety, normalizes keywords, updates SQLite + FTS5 trigger |
| **Delete Memory (`DELETE /api/v1/memories/{id}`)** | **`8.73 ms`** | Hard delete + FTS5 purge trigger |
| **Paginated List at 10,000 Rows (`page_size=50`)** | **`25.91 ms`** | `GET /api/v1/memories?page=1&page_size=50` over 10k active rows (`200 OK`) |
| **FTS5 Bilingual Search at 10,000 Rows (`limit=10`)** | **`21.54 ms`** (`25.41 ms` in memory harness) | `POST /api/v1/memories/search` with BM25 ordering + provenance (`200 OK`) |
| **Concurrent Searches (25 concurrent `asyncio.gather`)** | **`0` failures** | Serialized cleanly via `DbWorker` (`queue.Queue` + single worker thread) |

### Sidecar Memory Overhead (Windows `GetProcessMemoryInfo`)
Measured in a clean Python process hosting `create_app` + `TestClient` + Stage 4 `memories` router (`db_wal=wal`):
- **Before `create_app` baseline:** `63.39 MB` Working Set
- **Idle Sidecar (`DbWorker` + `memories` router active):** **`65.78 MB`** Working Set (`+2.39 MB` app initialization delta; `52.72 MB` Private Bytes / `PagefileUsage`)
- **After seeding `10,000` `memory_items` + `memory_fts` rows:** **`71.02 MB`** Working Set
- **After HTTP paginated list + FTS5 search over `10,000` rows:** **`71.26 MB`** Working Set (`+5.48 MB` delta over idle; `58.19 MB` Private Bytes)

---

## 3. Repository-Wide Validation & Remote CI Status

- **Local Validation:** See final Stage 4 summary for exact post-edit execution results of `powershell -ExecutionPolicy Bypass -File ".\scripts\validate.ps1"`, backend `ruff format`, `ruff check`, `mypy`, `pytest`, and desktop validation.
- **Remote GitHub Actions CI:** **Pending push.** Stage 3 and Stage 4 changes remain uncommitted locally; the last verified green remote CI run is Phase 5 commit `250dd49` (run `49745347788`).
