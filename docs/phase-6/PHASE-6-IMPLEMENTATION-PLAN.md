# Saarthi — Phase 6 Implementation Plan (Stage 2 Finalized Blueprint)

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-PLAN` |
| **Version** | `2.0.0-stage2-proposal` |
| **Date** | 2026-12-16 |
| **Status** | Stage 2 Complete — **Awaiting Owner Review & Explicit Approval Before Stage 3** |

---

## 1. Stage 2 Architectural Summary

Phase 6 introduces **Working Memory**, **Long-Term Memory**, **Episodic Memory**, **English/Hindi/Hinglish Semantic FTS5 Retrieval**, **Persisted Conversations Archive**, **Memory Inspector UI**, and **Backend-Enforced Incognito Mode** cleanly inside one local SQLite 3 WAL + FTS5 engine:

- **Single Database, Logical Layers:** One database (`saarthi.db` in `SAARTHI_DATA_DIR`) accessed strictly by FastAPI via a dedicated single-thread serialized `DbWorker` (`ADR-P6-01`, Python 3.12 stdlib `sqlite3` 3.45.3 + FTS5).
- **Zero New Dependencies:** No `aiosqlite`, no `sqlcipher3-wheels`, no local embedding models, no vector daemon (`0` new npm/pip runtime packages; zero PyInstaller C/OpenSSL wheel risk).
- **Independent Retention & Consent (`ADR-P6-04`):** `saveConversationHistory`, `conversationRetentionDays`, `memoryCaptureMode` (`'ask'` default / `'auto_preferences'` / `'manual_only'`), and `memoryRetentionDays` operate independently.
- **Strict Incognito Isolation (`ADR-P6-05`):** Enforced in FastAPI `IncognitoSessionStore` (`incog_*` sessions never read `memory_fts`, never write SQLite, never emit `memory_proposed`, clear completely on close/shutdown).

---

## 2. Measurable Resource & Performance Targets (8 GB Windows Host)

Baseline reference hardware: Windows 10/11, Ryzen 5 class CPU (`6C/12T`), `8 GB` system RAM (`5.85 GB` usable verified on dev host), integrated GPU.

| Metric | Target | Enforcement / Validation Plan |
| :--- | :--- | :--- |
| **Database Startup & Migration Time** | `<= 100 ms` warm start (`0` extra threads idling after startup) | Benchmark `DbWorker` startup + migration check across cold & populated DBs |
| **Memory Insertion Latency** | `<= 15 ms` P95 per single `memory_items` + `memory_fts` trigger write | Timed Pytest microbenchmark across sequential inserts |
| **Memory Retrieval + Normalization + Ranking (`NFR-005`)** | `<= 50 ms` P95 across **`10,000` `memory_items` rows** | Dedicated Stage 3 10k-row FTS5 benchmark test in Pytest |
| **Database Growth Budget** | `< 25 MB` for 10,000 memories + 1,000 multi-turn threads | Concise summary cap (`<= 600` chars/memory) + retention auto-purge + manual `VACUUM` |
| **Memory RAM Overhead (`NFR-001`)** | **`+5 to +15 MB` Python sidecar working set delta** (`0 MB` idle embedding overhead; combined app settled idle remains `< 400 MB`, peak startup `< 500 MB`) | Sidecar before/after DB population & query working-set measurement in Stage 4 |
| **Graceful Shutdown & WAL Checkpoint (`NFR-023`)** | `<= 250 ms` WAL `TRUNCATE` + clean DB close inside existing `3.5s` shutdown window | Integration test verifying `.db-wal` flushed (`0` bytes / removed) & zero open lock handles on sidecar exit |

---

## 3. Staged Build Sequence (Starts Only After Stage 2 Sign-Off)

### Stage 3 — Python Backend Storage, Memory Engine & Unit/Security Verification
1. Update `AppSettings` (`SAARTHI_DATA_DIR`, optional `SAARTHI_DB_PATH`) cleanly without modifying Phase 5 voice or existing auth behavior.
2. Implement `apps/backend/app/storage/`:
   - `db.py` (`DbWorker` single-owner `sqlite3` thread, WAL/FK/busy_timeout PRAGMAs, WAL checkpoint & close)
   - `migrations/` (`0001_initial_memory.sql` + backup-before-migrate runner `NFR-042`)
   - `repositories.py` (`ConversationRepo`, `MessageRepo`, `MemoryRepo`, `SettingsRepo`, `PrivacyWipeRepo`)
3. Implement `apps/backend/app/memory/`:
   - `normalizer.py` (English/Hinglish normalization dictionary + safe FTS5 literal tokenizer)
   - `secret_filter.py` (API keys, Bearer tokens, JWTs, passwords, PEM keys, PII auto-save blocks)
   - `retriever.py` (10-step FTS5 + BM25 + pinned/metadata scorer within `<= 1,000` token cap)
   - `extractor.py` (decoupled non-blocking post-turn extraction + deduplication)
   - `incognito.py` (in-memory `IncognitoSessionStore`)
4. Update `AIProvider` (`GeminiProvider`, `MockAIProvider`) + `SAARTHI_SYSTEM_INSTRUCTION` (passive `<user_memory_context>` awareness + structured `extract_memories`), `chat.py` (persistence, retrieval injection, `citation` & `memory_proposed` SSE events), and add `conversations.py`, `memories.py`, `privacy.py` routers.
5. Stage 3 Pytest Suite:
   - Migration + rollback/backup integrity tests
   - `DbWorker` concurrency & clean shutdown WAL-truncate tests
   - 10k-row FTS5 `<= 50 ms` latency benchmark
   - English + Hindi + Hinglish recall corpus suite
   - Secret-filter adversarial suite (`AIza*`, `Bearer`, passwords rejected)
   - Prompt-injection containment & tag-escaping tests
   - Incognito zero-DB-side-effects guarantee assertions

### Stage 4 — Electron Main/Preload Bridge, Memory & Conversations UI, E2E & Benchmarks
1. Update `SidecarSupervisor` (`SAARTHI_DATA_DIR`), `shared/contracts.ts`, `main/security.ts`, `main/memoryBridge.ts`, `main/ipc.ts`, `preload/index.ts`.
2. Implement Renderer UI & Zustand stores:
   - `Conversations Archive` view (replacing Phase 3 Coming Soon view: list/search/switch/rename/archive/delete + cascade option)
   - `Memory Inspector` view (replacing Phase 3 Coming Soon view: search, category tabs, manual create, inline edit, pin, individual delete, JSON/MD export via Main Save Dialog, confirmed `DELETE_ALL_LOCAL_DATA` wipe)
   - `ChatWorkspace`: Incognito mode session toggle/banner, `memory_proposed` approval pill, recalled memory `citation` pills
   - `SettingsView`: Memory & Retention controls (`memoryEnabled`, `memoryCaptureMode`, `saveConversationHistory`, retention windows) + honest unencrypted-at-rest disclosure
3. Stage 4 Verification & Deliverables:
   - Vitest unit, Main IPC security, UI, and controlled live-sidecar E2E tests
   - Real Windows RAM benchmark across Startup / Idle / Active Retrieval / Extraction / Shutdown
   - `PHASE-6-IMPLEMENTATION-REPORT.md`, `PHASE-6-TEST-REPORT.md`, `PHASE-6-SECURITY-REPORT.md`.

---

## 4. Windows Packaging & Dependency Impact

- **Backend (`apps/backend/pyproject.toml` & `requirements.lock`):** **Zero new packages** required under `ADR-P6-01` & `ADR-P6-02` (`sqlite3` + `FTS5` are compiled into official Windows Python 3.12). Only SQL migration `.sql` data files must be bundled (`--add-data` / package data) when PyInstaller builds arrive in later distribution phases.
- **Desktop (`apps/desktop/package.json`):** **Zero new npm dependencies** required (React, Zustand, Tailwind, Lucide already installed).

---

## 5. Residual Risks & Explicit Owner Approval Checklist

1. **Unencrypted Disk Files (`ADR-P6-02`):** Plain SQLite WAL requires clear user disclosure + OS Device Encryption/BitLocker reliance; same-user malware remains outside local user-mode confidentiality protection.
2. **Hinglish Lexical Recall Ceiling (`ADR-004`):** Novel unseen slang/transliterations without synonym overlap may require expanding `normalizer.py` rules cleanly or re-evaluating `FR-025` hybrid vectors in Phase 8+ if `< 80%` recall benchmark triggers.
3. **Gemini Extraction Cost/Availability:** Post-turn extraction stays decoupled, pre-filtered for trivial chitchat, and gracefully fault-tolerant (`503`/timeout never fails user chat).

**Stage 2 Exit Gate — Confirm Approval Before Stage 3:**
- [ ] Approve `ADR-P6-01`: Stdlib `sqlite3` + Dedicated Single-Thread `DbWorker` (`0` new deps)
- [ ] Approve `ADR-P6-02`: Plain SQLite 3 WAL + Zero-Secrets Filter + Honest Disclosure
- [ ] Approve `ADR-P6-03`: Separate Non-Blocking Post-Turn Structured Extraction (`Ask Before Saving` default)
- [ ] Approve `ADR-P6-04`: Persisted Conversations + Long-Term Memories with Independent Retention & Hard Delete
- [ ] Approve `ADR-P6-05`: Backend-Enforced Zero-Disk / Zero-Recall Incognito Mode Included in Phase 6
