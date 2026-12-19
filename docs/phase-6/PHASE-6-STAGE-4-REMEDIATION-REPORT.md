# Saarthi — Phase 6 Stage 4 Security Remediation Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S4-REM` |
| **Date** | 2026-12-19 |
| **Scope** | Remediation of High & Medium Findings from `DOC-P6-S4-VERIFY` |
| **Out of Scope Respected** | No Stage 5 auto-extraction, no chat prompt memory injection, no UI Memory Inspector views |

---

## 1. Summary of Remediated Findings

| Audit Finding | Severity | Remediation Implemented | Status |
| :--- | :--- | :--- | :--- |
| `S4-AUTH-01`, `S4-AUTH-02`, `S4-AUTH-03` | **High / Medium** | Replaced static `X-Saarthi-Memory-Action` header with Main-exclusive 256-bit single-use HMAC-signed approval envelopes (`X-Saarthi-Approval-Token` + Main-owned `X-Saarthi-Session-Id`) across `CREATE`, `PATCH`, and `DELETE`, verified against canonical payload SHA-256 hashes and consumed atomically in `consumed_memory_approvals` inside a single `DbWorker.execute_tx()` (`BEGIN IMMEDIATE`) transaction alongside `memory_items` mutations. Added typed `Renderer → Preload → MainMemoryBridge` IPC boundary with native Electron `dialog.showMessageBox` confirmation gate, authoritative Main `approvalSource` enforcement, and immutable cross-session proposal ownership (`owner_session_id`). | **FIXED & VERIFIED** |
| `S4-AUTH-04` | **Low** | Expanded `memory_items.sensitivity` CHECK in migration `0003` to include `'sensitive_consented'`, preserved across create and update. | **FIXED & VERIFIED** |
| `S4-SENS-01`, `S4-SENS-02` | **High / Medium** | Replaced single-layer regexes in `secret_guard.py` with 3-layer detection (token signatures including `sk_live_`/`sk_test_`/`whsec_`/`AKIA`/`gh*`/`github_pat_`, key-value assignments, and natural-language English/Hinglish prose credential statements) with safe non-secret word filtering and zero secret logging. | **FIXED & VERIFIED** |
| `S4-SENS-03`, `S4-SENS-04` | **Medium / Low** | Added case-insensitive Indian PAN detection (`_PAN_RE` on `A-Za-z`) and Luhn checksum validation (`is_valid_luhn()`) on 13–19 digit payment-card candidates in `sensitive_guard.py` so benign tracking numbers no longer false-positive. | **FIXED & VERIFIED** |
| `S4-DEL-01`, `S4-DEL-02`, `S4-DEL-03` | **Medium / Low** | Added `normalize_utc_iso()` normalizing all `expires_at` inputs (`Z`, `+05:30`, `-07:00`, naive) to canonical fixed-width UTC (`%Y-%m-%dT%H:%M:%S.%fZ`), and updated `get_memory`, `list_memories`, `find_duplicate_memory`, and `search_memories_fts_ranked` to filter `(expires_at IS NULL OR julianday(expires_at) > julianday(?))`. | **FIXED & VERIFIED** |
| `S4-DEL-04` | **Low** | Added forward-only migration `0003_security_remediation.sql` adding `REFERENCES messages(id) ON DELETE SET NULL` for `source_message_id` plus `message_exists()` pre-insert validation (`422 INVALID_SOURCE_MESSAGE`). Preserved `0001` and `0002` checksums untouched. | **FIXED & VERIFIED** |
| `S4-INC-01` | **Medium** | Maintained fail-closed `IncognitoSessionRegistry` and forged-prefix denial across both Python and Main→Sidecar tests; dedicated HTTP `/api/v1/incognito-sessions` registration routes remain deferred to Stage 6 Main session wiring. | **DOCUMENTED** |

---

## 2. Files Added & Modified During Remediation

### Python Backend (`apps/backend`)
- `apps/backend/app/storage/migrations/0003_security_remediation.sql`: Forward-only v3 migration adding `consumed_memory_approvals`, enforcing `memory_items.source_message_id REFERENCES messages(id) ON DELETE SET NULL`, expanding `sensitivity` CHECK (`'normal'`, `'sensitive_consented'`, `'sensitive_blocked'`), and rebuilding `memory_fts`.
- `apps/backend/app/core/config.py` & `app/main.py`: Added `approval_secret` (`SAARTHI_APPROVAL_SECRET`) and `memory_approval_ttl_seconds` (`60`s default, `1..600`s bounded), wiring `approval_secret` cleanly into `MemoryService`.
- `apps/backend/app/memory/approval.py`: Created cryptographic one-time envelope verifier (`verify_approval_header`), canonical SHA-256 hash builders (`canonical_create_payload_hash`, `canonical_update_payload_hash`, `canonical_delete_payload_hash`), and UTC normalization helpers (`normalize_utc_iso`).
- `apps/backend/app/storage/secret_guard.py`: Implemented 3-layer token signature, key-value assignment, and natural-language prose credential blocking without logging rejected input.
- `apps/backend/app/memory/sensitive_guard.py`: Added case-insensitive PAN detection, `is_valid_luhn()` payment-card filtering, and `'sensitive_consented'` state return.
- `apps/backend/app/storage/repository.py`: Added single-transaction `_consume_approval_in_tx()` + `_execute_mutation_tx()` (`BEGIN IMMEDIATE` + `PRIMARY KEY` atomic replay guard rolled back atomically with `memory_items` mutations on constraint/trigger errors or missing targets), `message_exists()`, `sensitivity` updates, and UTC `julianday()` expiry exclusion across `get_memory`, `list_memories`, `find_duplicate_memory`, and `search_memories_fts_ranked`.
- `apps/backend/app/memory/service.py` & `app/api/memories.py`: Removed static `X-Saarthi-Memory-Action` header; enforced `X-Saarthi-Approval-Token` + `X-Saarthi-Session-Id` on `POST`, `PATCH`, and `DELETE`; never trusts Renderer `explicit_user_confirmed`.
- `apps/backend/tests/test_storage_foundation.py` & `tests/test_memory_service_and_api.py`: Updated v3 schema assertions and added comprehensive adversarial test suites.

### Electron Desktop (`apps/desktop`)
- `apps/desktop/src/shared/contracts.ts`: Added typed memory DTOs, `IPC_CHANNELS.MEMORY_*`, and `SaarthiDesktopApi['memory']`; removed Renderer-controlled `approvalSource` from `MemoryCreateInput`.
- `apps/desktop/src/main/sessionIdentity.ts`: Created frozen Main-owned `MainSessionIdentity` (`createMainSessionIdentity()`, `assertValidMainSessionId()`) shared cleanly across Main bridges (`MainChatBridge` and `MainMemoryBridge`).
- `apps/desktop/src/main/sidecar.ts`: Generates a distinct 256-bit `SAARTHI_APPROVAL_SECRET` per launch alongside `SAARTHI_AUTH_TOKEN`, scrubs it from error logs, and holds it exclusively in Electron Main memory.
- `apps/desktop/src/main/memoryBridge.ts`: Implemented `MainMemoryBridge` using injected `MainSessionIdentity`, assigning `approvalSource` authoritatively (`'manual'` / `'user_confirmed'`), and generating 256-bit random single-use HMAC-signed approval tokens bound to operation, target ID, canonical SHA-256 payload hash, Main session ID, and TTL — gated on Main-side interactive confirmation.
- `apps/desktop/src/main/security.ts`, `ipc.ts`, `index.ts`, and `src/preload/index.ts`: Added strict key-allowlisted IPC validators rejecting forged approval/confirmation keys from Renderer, wired `dialog.showMessageBox` native confirmation prompts in `index.ts`, and exposed typed Preload `memory` methods with zero secret or token exposure.
- `apps/desktop/tests/memory-bridge-integration.test.ts` (+ stubs in `e2e-integration.test.ts`, `phase4-streaming-ui.test.tsx`, `voice-ui-and-e2e.test.tsx`): Added real `SidecarSupervisor` + `MainMemoryBridge` → real Python FastAPI SQLite integration & boundary tests.
