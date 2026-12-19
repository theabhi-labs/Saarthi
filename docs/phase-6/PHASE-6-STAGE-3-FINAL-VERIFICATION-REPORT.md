# Saarthi — Phase 6 Stage 3 Final Independent Verification Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S3-VERIFICATION` |
| **Date** | 2026-12-19 |
| **Scope Audited** | Phase 6 Stage 3 SQLite Database, `DbWorker`, Migrations, Incognito Foundation & Path Security |
| **Stage 4 Status** | Not Started (Blocked on Owner Sign-Off) |

---

## 1. Executive Summary & Audit Section Verdicts

An independent adversarial inspection of the Stage 3 implementation uncovered **1 High**, **2 Medium**, and **1 Low** security/correctness defects in the initial Stage 3 draft. All 4 findings were patched within Stage 3 scope and re-verified with targeted adversarial tests plus full repository validation (`.\scripts\validate.ps1`).

| Audit Section | Status | Summary Basis |
| :--- | :--- | :--- |
| **1. Migration Atomicity** | **PASS** | Uses explicit `BEGIN IMMEDIATE` + statement-by-statement execution (`split_sql_statements`), NOT `sqlite3.executescript()`; trigger `BEGIN ... END;` blocks handled intact; deliberate v2 mid-migration failures rolled back cleanly preserving v1 data, pre-migration backup (`sqlite3.Connection.backup`), and allowing clean retry of a corrected v2 script. |
| **2. Database Path Security** | **PASS** *(after fix)* | Initial draft allowed inherited `SAARTHI_DB_PATH` in `process.env` to override `SAARTHI_DATA_DIR`, and relied solely on `is_symlink()` without explicit Windows NTFS junction checks. Patched `sidecar.ts` (`delete childEnv['SAARTHI_DB_PATH']`, `delete childEnv['SAARTHI_ALLOW_DB_PATH_OVERRIDE']`), gated `SAARTHI_DB_PATH` behind explicit `allow_db_path_override=True`, and added NTFS junction (`os.path.isjunction` + `realpathSync`) rejection + spaced path tests (`User  With Spaces`). |
| **3. Incognito Trust Boundary** | **PASS (Stage 3 Scope — Partial Workflow)** *(after fix)* | Initial draft accepted raw boolean `trusted_boundary_verified=True`. Patched `IncognitoSessionRegistry` to require constant-time verification against Main's injected `SAARTHI_AUTH_TOKEN` and per-registry 256-bit HMAC sealing (`registry_seal`), rejecting forged `TrustedSessionContext` objects, cross-registry tokens, and spoofed `incog_*` IDs. **Explicit Limitation:** End-to-end authenticated HTTP registration (`/api/v1/incognito-sessions`) is intentionally not implemented until Stage 4. |
| **4. `DbWorker` Cancellation & Shutdown** | **PASS** | Verified queued job cancellation (skipped cleanly), active in-flight SQLite cancellation (returns `CancelledError` to caller without `InvalidStateError` or unhandled exception when worker finishes returning a value or raising an error), bounded queue rejection (`StorageBusyError`), shutdown admission gating (`StorageBusyError`), and connection closing strictly on `_owning_thread_id`. |
| **5. FTS5 & Deletion Integrity** | **PASS** | Verified external-content triggers (`INSERT`, `UPDATE`, `DELETE` leaving 0 stale matches), parameterized `build_safe_fts5_match_query` resilience against quotes, Hindi Devanagari Unicode, diacritics (`café`/`cafe`), Hinglish tokens, and malicious FTS operators (`NEAR/2`, `content:"..."`, `*`), plus WAL `TRUNCATE` & `VACUUM` cleanup without claiming forensic SSD erasure. |
| **6. Validation & CI Status** | **PASS (Local)** / **PENDING PUSH (Remote CI)** | Full local `.\scripts\validate.ps1` passed cleanly (`0` exit code). Remote GitHub Actions has **not** been executed against Stage 3 changes yet (Phase 5 commit `250dd49` was the last pushed CI run). |

---

## 2. Adversarial Findings Log (Severity Classified)

| ID | Severity | Finding & Impact | Resolution Applied in Stage 3 |
| :--- | :--- | :--- | :--- |
| **`AUD-S3-01`** | **High** | **`SAARTHI_DB_PATH` Environment Override Bypass:** `SidecarSupervisor` spread `{ ...process.env }` cleanly without stripping inherited `SAARTHI_DB_PATH`, and `resolve_database_paths()` prioritized `db_path_override` over `SAARTHI_DATA_DIR` unconditionally. An inherited environment variable could redirect production DB storage away from `app.getPath('userData')`. | **Fixed:** Deleted `SAARTHI_DB_PATH` and `SAARTHI_ALLOW_DB_PATH_OVERRIDE` in `apps/desktop/src/main/sidecar.ts`; added explicit `allow_db_path_override: bool = False` gate in `config.py` / `paths.py` failing closed unless explicitly enabled for dev/test. Verified in `data-dir-security.test.ts` & `test_storage_foundation.py`. |
| **`AUD-S3-02`** | **Medium** | **Windows NTFS Junction / Reparse Bypass:** Checking only `.is_symlink()` in Python or `lstatSync().isSymbolicLink()` in Node can miss Windows NTFS Directory Junctions (`mklink /J`). | **Fixed:** Added `os.path.isjunction()` in `paths.py` and case-normalized `fs.realpathSync !== path.resolve` comparison in `apps/desktop/src/main/security.ts`; verified with real `mklink /J` NTFS junction rejection tests on Windows 11. |
| **`AUD-S3-03`** | **Medium** | **Boolean Incognito Trust Bypass:** `IncognitoSessionRegistry.register_incognito_session(trusted_boundary_verified=bool)` accepted an unauthenticated Python boolean flag and unsealed dataclass contexts. | **Fixed:** Replaced boolean trust flag with constant-time `SAARTHI_AUTH_TOKEN` verification (`hmac.compare_digest`) + per-registry 256-bit HMAC `registry_seal` validation failing closed on forged or cross-registry contexts (`apps/backend/app/storage/incognito.py`). |
| **`AUD-S3-04`** | **Low** | **SQL Trigger Splitter Heuristic Tightening:** `split_sql_statements()` detected trigger mode via trailing `\bBEGIN\s*$` alone rather than requiring `\bCREATE\s+(?:TEMP(?:ORARY)?\s+)?TRIGGER\b`. | **Fixed:** Scoped trigger state detection to `CREATE [TEMP|TEMPORARY] TRIGGER ... BEGIN` in `apps/backend/app/storage/migrator.py`. |

---

## 3. Cancellation & Lifecycle Semantics Clarified

- **Queued Cancellation:** If an awaiting caller cancels its `asyncio.Task` while the operation is still sitting in `DbWorker._queue`, the worker checks `item.future.cancelled()` before invoking `fn(conn)` and skips touching SQLite completely.
- **In-Flight Cancellation:** Once `DbWorker` begins executing `fn(conn)` on `saarthi-db-worker`, **cancellation aborts only the caller's `asyncio.Future` wait (`CancelledError`)**, NOT the active SQLite step mid-call (`C`-level `sqlite3` is never torn down asynchronously). Instead, the worker finishes the atomic `BEGIN IMMEDIATE ... COMMIT` or `ROLLBACK` cleanly and discards completion/errors harmlessly via `if fut.done(): return` (`0` `InvalidStateError`).
- **Database Shutdown:** `await worker.close()` sets `_closing=True` (new calls immediately raise `StorageBusyError`), waits for queued accepted work behind sentinel `None`, checkpoints `-wal` via `PRAGMA wal_checkpoint(TRUNCATE)`, and closes `sqlite3.Connection` on `_owning_thread_id`.

---

## 4. Unresolved Limitations & Deferrals (Expected for Stage 4)

1. **No End-to-End HTTP Incognito Workflow Yet:** `IncognitoSessionRegistry` provides authenticated backend verification primitives only; `/api/v1/incognito-sessions` REST route, Main chat session plumbing, and Incognito UI toggle remain deferred to Stage 4.
2. **Unencrypted Local SQLite Files (`ADR-P6-02`):** `saarthi.db` and `backups/*.bak.db` remain plaintext WAL files under Windows per-user NTFS ACLs (subject to same-user malware and OS snapshot caveats).
3. **Remote CI Status:** Remote GitHub Actions has **not** yet run on uncommitted Stage 3 changes (`250dd49` was Phase 5).
