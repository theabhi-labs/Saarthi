# Saarthi — Phase 6 Stage 4 Implementation Report
## Memory Service & Authenticated CRUD API

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S4-IMPL` |
| **Date** | 2026-12-19 |
| **Scope** | Phase 6 Stage 4 Only (Backend Memory Service, Schema `0002`, Parameterized CRUD/Search API) |
| **Dependencies Added** | **0 new pip/npm packages** (Python stdlib `sqlite3`, FastAPI, Pydantic v2) |

---

## 1. Pre-Implementation Audit & Carry-Forward Items

Before Stage 4 implementation:
- **Stage 3 Storage Foundation:** Verified `DbWorker`, `migrator.py`, `fts_safety.py`, `secret_guard.py`, `incognito.py`, and `StorageRepository` (`0001_initial_memory.sql`) in `apps/backend/app/storage/`.
- **Git & Remote CI Status:** Both Stage 3 and Stage 4 changes reside on the local working tree and have **not yet been pushed** to GitHub; the latest pushed remote GitHub Actions verification remains Phase 5 commit `250dd49` (workflow run `49745347788`). Remote CI for Phase 6 Stages 3–4 remains pending owner push approval.

---

## 2. Schema Migration (`0002_expand_memory_categories.sql`)

To support all approved Phase 6 Stage 4 categories alongside Stage 3's initial schema without modifying `0001_initial_memory.sql` (preserving existing SHA-256 migration checksums):
- Added forward-only migration `apps/backend/app/storage/migrations/0002_expand_memory_categories.sql`.
- Rebuilds `memory_items` atomically inside `run_migrations()` (`BEGIN IMMEDIATE ... COMMIT`) with expanded category constraint:
  `preference`, `personal_context`, `project_context`, `goal`, `fact`, `workflow`, `alias`, and `other`.
- Re-attaches all `memory_items` indexes and FTS5 INSERT/UPDATE/DELETE triggers (`trg_memory_ai`, `trg_memory_au`, `trg_memory_ad`) and rebuilds `memory_fts`.
- Existing Stage 3 test expectation in `apps/backend/tests/test_storage_foundation.py` updated from schema version `1` to `2` (synthetic rollback test bumped to `0003`).

---

## 3. Files Created & Modified

### Storage Layer Extensions (`apps/backend/app/storage/`)
- `apps/backend/app/storage/migrations/0002_expand_memory_categories.sql`: Forward-only category expansion migration.
- `apps/backend/app/storage/repository.py`:
  - Extended `MemoryRecord` DTO cleanly with `source_message_id`, `sensitivity`, `approval_source`, `superseded_by`, `expires_at`, and `last_recalled_at`.
  - Added `conversation_exists`, `find_duplicate_memory`, `list_memories` (paginated, filtered, ordered by `is_pinned DESC, updated_at DESC`), `update_memory_fields` (updating mutable fields while preserving immutable provenance: `id`, `source_conversation_id`, `source_message_id`, `approval_source`, `created_at`), `search_memories_fts_ranked` (BM25 + expiry filter), `get_setting`, and `set_setting`.
  - Wired `_guard_session` across `get_memory`, `list_memories`, `update_memory_fields`, `delete_memory`, `search_memories_fts`, and `search_memories_fts_ranked`.

### Domain Memory Service (`apps/backend/app/memory/`)
- `apps/backend/app/memory/exceptions.py`: Typed error hierarchy (`MemoryServiceError`, `MemoryNotFoundError` `404`, `MemoryDuplicateError` `409`, `MemoryValidationError` `422`, `MemorySensitiveRejectedError` `422`, `MemoryAuthorizationError` `403`).
- `apps/backend/app/memory/normalizer.py`:
  - `normalize_category_name()` supporting canonical labels and human-friendly aliases (e.g., `"Personal Context"` → `"personal_context"`, `"Project Context"` → `"project_context"`).
  - `build_normalized_keywords()` and `expand_search_query_for_fts()` providing bounded deterministic Hinglish / English / Devanagari normalization and bilingual synonyms (`naam`/`name`, `kaam`/`project`, `pasand`/`prefer`, `chhota`/`short`/`concise`, Devanagari mappings) before `build_safe_fts5_match_query()`.
- `apps/backend/app/memory/sensitive_guard.py`: Enforces `assert_no_secrets()` (`SECRET_DETECTED` `422`) unconditionally and gates sensitive categories (national IDs such as Aadhaar/PAN/SSN-like patterns, payment cards, financial account terms, medical/health terms) behind `sensitive_consent_acknowledged=True`, while rejecting sensitive auto-capture outright.
- `apps/backend/app/memory/schemas.py`: Strict Pydantic v2 DTOs (`extra="forbid"`, max `600` chars content, null-byte rejection, entity trimming, `MemoryRetentionPolicy` keeping `memory_retention_days` independent from `save_conversation_history` / `conversation_retention_days`).
- `apps/backend/app/memory/service.py`: `MemoryService` implementing create, read, list, update, delete, bilingual FTS5 search, consent enforcement, source conversation verification, duplicate prevention, retention policy persistence in `user_settings`, and fail-closed Incognito gating.

### FastAPI Endpoints & App Wiring (`apps/backend/app/api/memories.py`, `app/main.py`)
Added authenticated, loopback-bound endpoints under `/api/v1/memories`:
- `POST /api/v1/memories` (`201 Created`) — Requires `X-Saarthi-Memory-Action` header (`user_confirmed`, `manual_create`, or `auto_preference` when policy allows) matching `authorization` payload.
- `GET /api/v1/memories` (`200 OK`) — Paginated (`page <= 10000`, `page_size <= 100`) and category/status-filtered listing.
- `GET /api/v1/memories/{memory_id}` (`200 OK`) — Fetch single memory record with strict ID regex validation (`^[A-Za-z0-9_-]{4,64}$`).
- `PATCH /api/v1/memories/{memory_id}` (`200 OK`) — Partial mutable update preserving provenance; unknown keys rejected (`422`).
- `DELETE /api/v1/memories/{memory_id}` (`200 OK`) — Hard delete with FTS5 synchronization.
- `POST /api/v1/memories/search` (`200 OK`) — Safe parameterized FTS5 bilingual search (`limit <= 25`) returning relevance scores and provenance.
- Wired `app.state.memory_service` and `memories_router` into `apps/backend/app/main.py`.

---

## 4. Scope Boundaries Preserved

- **No Gemini Automatic Extraction:** No chat completion prompt hooks, background memory capture, or Gemini extraction calls added.
- **No Prompt Memory Injection:** Normal chat responses (`POST /api/v1/chat/stream`) remain unaltered.
- **No Vector Store / Local Embeddings:** Uses SQLite `FTS5` + deterministic Hinglish/Devanagari normalization only.
- **No UI Views or Electron Memory IPC Yet:** `Memory Inspector` and `Conversations Archive` UI components remain deferred to later stages; no unapproved bulk delete-all endpoint was exposed.
