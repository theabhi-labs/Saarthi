# Saarthi — Phase 6 Stage 5 Security Remediation Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S5-REMED` |
| **Date** | 2026-12-19 |
| **Scope** | Remediation of Stage 5 Audit 1, Audit 2, and `CHAT-SESS-01` Independent Audit Findings |
| **Out of Scope** | Phase 6 Stage 6 memory retrieval/prompt injection, HTTP Incognito session registration routes (`S4-INC-01`), UI Memory Inspector |

---

## 1. Remediated Findings

### 1.1 HIGH — Concurrent Double Approval Race (`extractor.py`)
- **Vulnerability Fixed:** Two concurrent `approve_proposal()` calls could previously read the same proposal from `PendingProposalStore` before either deleted it, leading to duplicate persisted memory writes.
- **Remediation Implemented:**
  - Replaced plain proposal storage in `PendingProposalStore` (`apps/backend/app/memory/extractor.py`) with `threading.Lock`-synchronized `_ProposalSlot` entries (`state: Literal["pending", "committing"]`).
  - Added `claim_for_commit(proposal_id)` called before the first `await` in `MemoryExtractionOrchestrator.approve_proposal()`. Only the winning call transitions the slot to `"committing"` and receives an isolated deep copy; concurrent callers immediately receive `MemoryConflictError` (`HTTP 409`, `PROPOSAL_COMMIT_IN_PROGRESS`).
  - `finalize_commit(proposal_id)` removes the slot only after persistence succeeds; `release_claim(proposal_id)` in `except BaseException:` restores `"pending"` (or removes expired entries) cleanly on failure, cancellation, or shutdown without leaving permanently locked proposals.
  - `_evict_expired_locked()` and capacity eviction explicitly skip `"committing"` slots so active commits cannot be evicted mid-flight.

### 1.2 MEDIUM — Approve vs. Dismiss Race (`extractor.py`, `PendingProposalStore`)
- **Vulnerability Fixed:** Dismissal could report success while an approval commit was in flight, or vice versa.
- **Remediation Implemented:**
  - Synchronized `PendingProposalStore.dismiss(proposal_id)` under the same `self._lock`.
  - Dismissal while a slot is `"committing"` raises `MemoryConflictError` (`HTTP 409`, `PROPOSAL_COMMIT_IN_PROGRESS`).
  - Approval after completed dismissal raises `MemoryNotFoundError` (`HTTP 404`).

### 1.3 MEDIUM — Atomic Single-Transaction Approval Consumption & Persistence (`repository.py`, `service.py`)
- **Vulnerability Fixed:** Approval token ledger consumption and memory persistence previously executed in separate database transactions.
- **Remediation Implemented:**
  - Added `ApprovalConsumeRecord`, `_NothingModifiedRollback`, `_consume_approval_in_tx()`, and `_execute_mutation_tx()` in `apps/backend/app/storage/repository.py`.
  - Updated `StorageRepository.insert_memory()`, `update_memory_fields()`, and `delete_memory()`, plus `MemoryService.create_memory()`, `update_memory()`, and `delete_memory()` in `apps/backend/app/memory/service.py`, so non-DB validation runs up front and `_consume_approval_in_tx` + DB checks (`in_tx_guard` / `resolve_in_tx`) + the `memory_items` SQL mutation run atomically inside a single `DbWorker.execute_tx()` (`BEGIN IMMEDIATE`) transaction.
  - Unexpected `sqlite3.Error` (e.g., DB constraint/trigger aborts) triggers `DbWorker` `ROLLBACK` for both `consumed_memory_approvals` and `memory_items` and maps cleanly to `StorageError` (`HTTP 503`). `_NothingModifiedRollback` rolls back cleanly when `UPDATE`/`DELETE` affects zero rows (`HTTP 404`).

### 1.4 MEDIUM — Natural-Language Secret & PIN Filtering (`secret_guard.py`, `sensitive_guard.py`)
- **Vulnerability Fixed:** `"my pin is 4921 for phone"` and `"Save secret token tok_abcdef123456"` previously bypassed prose secret filters.
- **Remediation Implemented:**
  - Added `prose_pin_disclosure` and `action_credential_phrase` patterns in `apps/backend/app/storage/secret_guard.py`, covering English & Hinglish PIN disclosures (4–8 digits) and imperative `"Save/Store/Remember ... secret token/api key ..."` statements while filtering non-secret adjectives/policy nouns via `_PROSE_NON_SECRET_WORDS`.
  - Refined `_FINANCIAL_TERMS_RE` in `apps/backend/app/memory/sensitive_guard.py` so financial PIN checks target `(?:atm|upi|bank|card|debit|credit)\s+pin\s*code` rather than flagging benign postal addresses such as `"My postal pin code is 560001 in Bengaluru"` as financial accounts (key/value `pin_code=...` assignments remain blocked by `secret_guard.py`).

### 1.5 LOW — Renderer `approvalSource` Hardening (`contracts.ts`, `security.ts`, `memoryBridge.ts`)
- **Vulnerability Fixed:** Renderer could pass `approvalSource` in `MemoryCreateInput`.
- **Remediation Implemented:**
  - Removed `approvalSource` from `MemoryCreateInput` in `apps/desktop/src/shared/contracts.ts`.
  - Updated `validateMemoryCreatePayload()` in `apps/desktop/src/main/security.ts` to reject any Renderer-supplied `approvalSource` key.
  - Updated `MainMemoryBridge.createMemory()` in `apps/desktop/src/main/memoryBridge.ts` to assign `const approvalSource = 'manual' as const` authoritatively (`approveProposal()` sets `'user_confirmed'`).

### 1.6 MEDIUM (`MED-02`) — Cross-Session Proposal Isolation (`extractor.py`, `memories.py`)
- **Vulnerability Fixed:** Volatile proposals in `PendingProposalStore` were not scoped to an owning session, allowing another session to enumerate, approve, or dismiss them.
- **Remediation Implemented:**
  - Enforced runtime-immutable `owner_session_id` (`ConfigDict(frozen=True, extra="forbid")`, `exclude=True`) on `MemoryProposal` and `_ProposalSlot`, assigned exclusively from validated HTTP `X-Saarthi-Session-Id` (`_require_proposal_session_id()`, `403 SESSION_ID_REQUIRED` when missing/malformed).
  - Scoped `PendingProposalStore` deduplication, `list_all()`, `get()`, `claim_for_commit()`, `finalize_commit()`, `release_claim()`, `dismiss()`, and `pop()` strictly by `owner_session_id`, and keyed turn deduplication by `(owner_sid, turn_id)`.
  - Added `GET /api/v1/memories/proposals/{proposal_id}` in `memories.py`; foreign-owned proposals consistently return `404` even while the owner holds `'committing'`.

### 1.7 MEDIUM (`MED-01`) & LOW (`LOW-02`) — Underscore `pin_code=`, Credential Intent, and Numeric Context (`secret_guard.py`, `sensitive_guard.py`)
- **Vulnerability Fixed:** `pin_code=1234` and `"Store my password for later."` bypassed prose filters, while unspaced 12-digit order tracking IDs (`"My Amazon order tracking id is 987654321012"`) triggered `_AADHAAR_RE`.
- **Remediation Implemented:**
  - Updated `_ASSIGNMENT_PATTERNS` in `secret_guard.py` (`pin(?:[_\s-]*code)?`, plus `api[_-]?token|secret[_-]?token`) and added `_CREDENTIAL_INTENT_PATTERNS` covering English/Hinglish storage requests (`"Store my password for later."`, `"Remember my password."`, `"Save my API key."`, `"Keep my secret token."`, `"Mera password yaad rakhna."`) while preserving harmless educational phrasing.
  - Added `_detect_aadhaar()` in `sensitive_guard.py` distinguishing unspaced 12-digit numbers immediately preceded by order/tracking/shipment/invoice/reference labels (`_NON_SENSITIVE_NUMERIC_PREFIX_RE`), while continuing to block grouped `4-4-4` Aadhaar, Aadhaar-keyword contexts, and bare 12-digit IDs.

### 1.8 LOW (`LOW-01`) — Case/Whitespace-Insensitive Trust Delimiter Escaping (`models.py`, `extractor.py`)
- **Remediation Implemented:** Updated `build_extraction_contents()` in `apps/backend/app/ai/gemini/models.py` (`_CLOSING_UNTRUSTED_TAG_RE`, `_OPENING_UNTRUSTED_TAG_RE`, `re.IGNORECASE`) and `_INJECTION_LEAK_RE` in `extractor.py` to neutralize and filter `<untrusted_conversation_turn>` / `</untrusted_conversation_turn>` casing/whitespace variants (`[tag]`).

### 1.9 MEDIUM (`MED-03`) — Deterministic Mock Provider in Integration Tests (`memory-bridge-integration.test.ts`)
- **Remediation Implemented:** Set `process.env['SAARTHI_AI_PROVIDER'] = 'mock'` before `SidecarSupervisor.start()` in `memory-bridge-integration.test.ts`, asserted `GET /api/v1/ai/status` reports `provider === 'mock'`, and restored the original env var in `afterAll`'s `finally` block without altering production defaults.

### 1.10 Verified Fix (`CHAT-SESS-01`) — Shared Main Session Identity & Chat-to-Extraction Wiring (`sessionIdentity.ts`, `index.ts`, `chatBridge.ts`, `memoryBridge.ts`, `chat.py`)
- **Vulnerability Fixed:** `MainChatBridge` previously omitted `X-Saarthi-Session-Id`, causing `_schedule_post_turn_extraction()` in `chat.py` to fail with `SESSION_ID_REQUIRED` (silently swallowed at `DEBUG` level) and drop desktop post-chat memory extraction.
- **Remediation Implemented:**
  - Created runtime-frozen `MainSessionIdentity` (`apps/desktop/src/main/sessionIdentity.ts`) instantiated once in `apps/desktop/src/main/index.ts` and injected into both `MainChatBridge` and `MainMemoryBridge` (neither bridge generates its own ID; Renderer/Preload cannot access or forge it).
  - Updated `MainChatBridge` to send `'X-Saarthi-Session-Id': this.mainSessionId` on `GET /api/v1/ai/status`, `POST /api/v1/chat/stream`, and `POST /api/v1/chat/{id}/cancel`.
  - Updated `chat.py` to schedule non-blocking extraction **before** yielding SSE `complete`, emit sanitized `WARNING` diagnostics and counters (`app.state.extraction_schedule_stats`) on missing/invalid session identity or task errors without leaking content/tokens/secrets, and keep chat responses resilient.

---

## 2. Independent Audit Findings, Limitations & Local Validation

- **`CHAT-SESS-01` (Verified Fixed):** Shared `MainSessionIdentity`, `X-Saarthi-Session-Id` propagation, Renderer forgery rejection, and chat-to-extraction proposal ownership verified end-to-end.
- **`GAP-TEST-01` (Low Coverage Gap):** Pre-`complete` extraction scheduling was verified by code inspection and a standalone early-disconnect SSE probe (`ORDER_AT_COMPLETE: ((1, 1), 1)`); persisted automated tests read the entire stream before asserting, so a dedicated early-disconnect regression test remains recommended.
- **`SESS-BEARER-01` (Trust Boundary Assumption):** FastAPI trusts `X-Saarthi-Session-Id` on loopback HTTP authenticated with Main's shared `SAARTHI_AUTH_TOKEN`. This is acceptable strictly under the single-user local desktop trust boundary; per-session cryptographic credentials (e.g., per-session tokens/mTLS) would be required before supporting multiple users or remote clients.
- **`S4-INC-01` (Deferred to Stage 6+):** Backend `IncognitoSessionRegistry` enforces fail-closed persistence blocking whenever sessions are marked Incognito or carry spoofed `incog_*` prefixes, but dedicated Electron Main → FastAPI HTTP `/api/v1/incognito-sessions` registration routes remain incomplete/deferred to Stage 6+.
- **Unverified External Execution:** Live Gemini extraction, interactive OS `dialog.showMessageBox` UI clicks, and remote GitHub Actions CI for this uncommitted working tree remain unverified (`MockAIProvider` and Main confirmation stubs used locally).
- **Latest Local Validation Results (`powershell -ExecutionPolicy Bypass -File ".\scripts\validate.ps1"`, `exit code 0` — NOT remote CI):**
  - Vitest: **`52 passed`** (`10` test files)
  - Pytest: **`59 passed`** (`0` skipped)
  - Ruff lint & format check: **Passed** (`64` files)
  - MyPy strict: **Passed** (`64` source files, `0` errors)
  - TypeScript (`tsc --noEmit`), ESLint, Prettier (`format:check`), Frontend Vite build: **Passed**
  - `npm audit --audit-level=high`: **`0` high+ vulnerabilities**
  - Repository hygiene (`validate_repo.py`) & Python license check (`51` packages, zero AGPL): **Passed**
  - **Remote CI:** Not yet verified for these uncommitted changes.
