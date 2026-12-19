# Saarthi — Phase 6 Stage 5 Implementation & Security Report
## Gemini Memory Extraction Pipeline & Volatile Proposal Approval Workflow

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S5-IMPL` |
| **Date** | 2026-12-19 |
| **Scope** | Phase 6 Stage 5 Only (Decoupled Post-Turn Structured Memory Extraction) |
| **Out of Scope / Future Stages** | Memory retrieval/ranking injection into chat prompts, new Incognito registration HTTP routes, UI Memory Inspector views (`NOT COMPLETE` — deferred to Stage 6+) |

---

## 1. Extraction Architecture & Data Flow

```text
Electron Main Startup (apps/desktop/src/main/index.ts)
   │  Generates ONE frozen MainSessionIdentity ("main_<32 hex>", never exposed to Renderer)
   ├─► MainChatBridge (GET /ai/status, POST /chat/stream, POST /chat/{id}/cancel)
   │      Sends Authorization: Bearer + X-Saarthi-Session-Id
   └─► MainMemoryBridge (GET/POST/PATCH/DELETE /memories*, /proposals*)
          Sends Authorization: Bearer + X-Saarthi-Session-Id (+ X-Saarthi-Approval-Token)
   ▼
Completed Chat Turn (/api/v1/chat or /api/v1/chat/stream BEFORE yielding SSE complete)
   │  _schedule_post_turn_extraction() enqueues non-blocking asyncio.Task;
   │  logs sanitized WARNING diagnostics + stats on SESSION_ID_REQUIRED without failing chat
   ▼
MemoryExtractionOrchestrator._check_eligibility()
   ├─ 1. Session Identity & Incognito Gate (_require_proposal_session_id + IncognitoSessionRegistry)
   ├─ 2. Turn Completion & Per-Session Deduplication (bounded (owner_sid, turn_id))
   ├─ 3. Consent Policy Gate (disabled / manual_only)               ──► skip (0 DB, 0 LLM)
   ├─ 4. Triviality Pre-Filter (greetings, < 12 chars, short Qs)    ──► skip (0 LLM)
   └─ 5. Pre-Gemini Secret & Sensitive Filter (is_auto_capture=True)──► block PII/secrets locally
   ▼
AIProvider.extract_memories() (existing GeminiProvider / MockAIProvider client & model)
   ├─ Case/whitespace-insensitive <untrusted_conversation_turn> escaping + system boundary instruction
   ├─ JSON schema output (temperature=0.1, max_output_tokens=768, timeout <= 10s, max 1 transient retry)
   ▼
Strict Validation & Quality Pipeline
   ├─ Reject > 16 KB output, malformed JSON, or schema extra='forbid' (rejects forged IDs/tokens/owners)
   ├─ Category normalization across canonical 8 slugs (preference..other)
   ├─ Prompt-injection leak (incl. delimiter echoes), triviality & confidence (>= 0.55) filtering
   ├─ Post-Gemini Secret & Sensitive Filter (blocks secret/pin_code=/intent/PAN/card output)
   └─ Stage 4 lexical duplicate check (per-owner in-batch RAM + SQLite memory_items)
   ▼
Disposition by MemoryRetentionPolicy
   ├─ Ask Before Saving (default): stored ONLY in volatile RAM PendingProposalStore (<= 50, 15m TTL)
   │     bound to immutable owner_session_id (404 non-disclosure to foreign sessions)
   ├─ Auto-Save Preferences: non-preference -> RAM proposal; normal preference >= 0.75 ->
   │     single-TX atomic approval consumption + insert_memory(approval_source='auto_preference')
   └─ User Confirmation (POST /api/v1/memories/proposals/{id}/approve):
         Renderer -> Preload -> Electron Main (dialog.showMessageBox + 256-bit single-use HMAC token)
         -> FastAPI ownership check -> atomic consumed_memory_approvals + SQLite persistence
```

---

## 2. Consent, Approval, Secret & Reliability Safeguards

- **Main-Owned Session Identity & Cross-Session Proposal Isolation:** Electron Main creates one runtime-frozen CSPRNG `MainSessionIdentity` (`apps/desktop/src/main/sessionIdentity.ts`) at startup and injects it into both `MainChatBridge` and `MainMemoryBridge`. Neither bridge creates its own session ID, and Renderer/Preload payloads attempting to inject `sessionId`, `session_id`, `ownerSessionId`, `owner_session_id`, or `X-Saarthi-Session-Id` are rejected. Every volatile `MemoryProposal` and `_ProposalSlot` stores an immutable `owner_session_id` assigned strictly from authenticated `X-Saarthi-Session-Id` (`403 SESSION_ID_REQUIRED` when missing/malformed); foreign sessions cannot list, retrieve (`GET /api/v1/memories/proposals/{id}`), approve, or dismiss another session's proposals (returning `404` non-disclosing even while an owner commit is active).
- **Pre-`complete` Extraction Scheduling & Sanitized Diagnostics:** `apps/backend/app/api/chat.py` schedules post-turn extraction cleanly before yielding SSE `complete` on `/api/v1/chat/stream` and after completion on `/api/v1/chat`. Scheduling/authorization failures (`SESSION_ID_REQUIRED`, task exceptions) increment safe diagnostic counters (`app.state.extraction_schedule_stats`) and emit sanitized `WARNING` logs (`request_id`, error `code`/`type` only — never conversation text, keys, tokens, session IDs, or candidates) without disrupting completed chat responses.
- **Consent Isolation:** `memory_enabled=false` and `memory_capture_mode="manual_only"` short-circuit extraction with zero Gemini API calls. Memory consent never enables saving full conversation history (`save_conversation_history` / `conversation_retention_days` remain independent).
- **Incognito Boundary:** Registered `IncognitoSessionRegistry` sessions, `X-Saarthi-Incognito: true`, and spoofed `incog_*` prefixes skip extraction with zero SQLite queries and zero Gemini calls. *(Dedicated `/api/v1/incognito-sessions` HTTP routes remain deferred to Stage 6; HTTP Incognito registration is NOT complete.)*
- **Secret & Sensitive Filtering:** Stage 4/5 layered `secret_guard.py` (provider prefixes, `pin_code=`/assignment variants, English & Hinglish prose/PIN disclosures, credential storage intent like `"Store my password for later"`) and `sensitive_guard.py` (case-insensitive PAN, contextual Aadhaar avoiding 12-digit order/tracking ID false positives, Luhn payment cards) execute **both before calling Gemini** (`is_auto_capture=True`) and **on every extracted model candidate**. Rejected input is never logged.
- **No Unapproved Persistence:** Pending proposals reside strictly in `PendingProposalStore` (RAM, max `50`, `15`m TTL) and are discarded on expiry or `/api/v1/system/shutdown`. Approving via Main IPC (`MainMemoryBridge.approveProposal`) mints a single-use 256-bit HMAC-SHA256 `X-Saarthi-Approval-Token` bound to `operation="create"`, canonical payload SHA-256 hash, Main `session_id`, and 60s TTL; Renderer booleans/consent flags are ignored, and ledger consumption + `memory_items` insert execute in one `DbWorker.execute_tx()` transaction.
- **Failure Isolation & Bounded Retries:** `GeminiProvider.extract_memories()` retries at most once solely on transient timeout/`503`/network errors (never retrying `401` auth, `429` quota, invalid requests, or malformed JSON). Case/whitespace-insensitive escaping (`_escape_untrusted_turn_text`) hardens `<untrusted_conversation_turn>` prompt framing. Shutdown cancels active extraction tasks cleanly (`extractor.shutdown()`).

---

## 3. Security Remediation & Hardening Notes

See [PHASE-6-STAGE-5-REMEDIATION-REPORT.md](./PHASE-6-STAGE-5-REMEDIATION-REPORT.md) for the security remediation addressing:
- Atomic per-proposal `PendingProposalStore.claim_for_commit()` commit serialization (`committing` state, `409 PROPOSAL_COMMIT_IN_PROGRESS` conflict handling, synchronized `dismiss()`, and eviction protection).
- Single-transaction `DbWorker.execute_tx()` approval consumption (`_consume_approval_in_tx`) + memory mutation + SQLite error wrapping (`StorageError` on rolled-back `sqlite3.Error`).
- Layered `secret_guard.py` prose PIN (`prose_pin_disclosure`) and action-phrase (`action_credential_phrase`) detection, paired with `sensitive_guard.py` distinguishing postal `pin code` from financial PIN terms.
- Authoritative Electron Main `approvalSource` enforcement (`apps/desktop/src/shared/contracts.ts`, `security.ts`, `memoryBridge.ts`).
- Honest documentation of deferred HTTP Incognito session registration (`S4-INC-01`).

---

## 4. Independent Audit Findings & Known Limitations

1. **`CHAT-SESS-01` (Verified Fixed):** Shared Main-owned `MainSessionIdentity` across `MainChatBridge` and `MainMemoryBridge`, `X-Saarthi-Session-Id` propagation on chat status/stream/cancel and memory endpoints, and sanitized pre-`complete` scheduling diagnostics were verified across code inspection, runtime probes, and live integration tests.
2. **`GAP-TEST-01` (Low — Test Coverage Gap):** Code inspection and a standalone early-disconnect SSE probe (`ORDER_AT_COMPLETE: ((1, 1), 1)`) confirmed extraction is scheduled before SSE `complete`, though persisted automated tests read the entire stream before asserting, so an early-disconnect regression test remains recommended.
3. **`SESS-BEARER-01` (Trust Boundary Assumption):** FastAPI trusts `X-Saarthi-Session-Id` when presented with Main's shared `SAARTHI_AUTH_TOKEN`. Acceptable strictly under the current single-user local desktop boundary where Renderer has no token/header access; per-session cryptographic credentials (e.g., per-session tokens/mTLS) are required before supporting multiple independent users or remote clients.
4. **Heuristic Secret Filtering & Numeric Context Limits:** Pattern-based guards remain defense-in-depth heuristics rather than semantic NLP classifiers.
5. **Lexical Deduplication Only:** Semantic paraphrase deduplication is deferred; Stage 5 filters exact normalized lexical duplicates within the owner session and SQLite `memory_items`.
6. **Unverified External Integrations & Pending Remote CI:** Live Gemini extraction with external credentials, interactive OS `dialog.showMessageBox` UI clicks, and remote GitHub Actions CI for the current uncommitted working tree remain **unverified** (`MockAIProvider` and Main confirmation stubs used locally).
7. **Deferred Stage 6+ Features:** Prompt memory retrieval injection, Memory Inspector UI, Conversations Archive UI, and Electron Main → FastAPI HTTP `/api/v1/incognito-sessions` registration (`S4-INC-01`) remain deferred and incomplete.

---

## 5. Test Coverage & Local Validation Results

*(All checks below are **local validation results**, not remote CI results.)*

- **Backend Extraction, Security & Chat Wiring Tests (`apps/backend/tests/test_memory_extraction.py` — 9 tests):** Covers all 8 categories, Ask Before Saving zero-persistence, malformed/oversized/extra-field schema rejection, consent gating (`memory_enabled=false`, `manual_only`, `auto_preferences`), Incognito fail-closed checks, pre/post-Gemini secret & sensitive filtering (English, Hinglish, `pin_code=`, credential intent, contextual Aadhaar vs tracking IDs), case-insensitive `<untrusted_conversation_turn>` boundary containment, Gemini error retry isolation, shutdown cleanup, Main one-time approval replay/tampering, deterministic concurrency/rollback checks (`test_remediation_concurrent_proposal_races_atomic_tx_and_secret_prose`), cross-session proposal isolation (`test_audit2_cross_session_isolation_pin_code_escaping_and_numeric_context`), and `/chat` + `/chat/stream` session wiring & failure diagnostics (`test_chat_to_extraction_session_wiring_non_blocking_and_diagnostics`).
- **Desktop Main → Real FastAPI Integration (`apps/desktop/tests/memory-bridge-integration.test.ts`, `sidecar-and-bridge.test.ts`, `e2e-integration.test.ts`):** Verified shared `MainSessionIdentity` across `MainChatBridge` and `MainMemoryBridge`, exact `X-Saarthi-Session-Id` propagation, Renderer payload forgery rejection, live chat stream → automatic extraction → Main one-time approval persistence into SQLite WAL, foreign session `0`/`404` isolation, and deterministic `SAARTHI_AI_PROVIDER=mock` test isolation.
- **Full Repository Local Validation (`.\scripts\validate.ps1` → `exit code 0`):**
  - Vitest: **`52 passed`** (`10` test files)
  - Pytest: **`59 passed`** (`0` skipped; `1` non-fatal Starlette deprecation warning)
  - Ruff lint & format check: **Passed** (`64` files)
  - MyPy strict: **Passed** (`0` issues across `64` source files)
  - TypeScript (`tsc --noEmit`), ESLint, Prettier (`format:check`), Frontend Vite build: **Passed**
  - `npm audit --audit-level=high`: **`0` high+ vulnerabilities**
  - `pip-licenses` (`51` packages, zero AGPL) & `validate_repo.py` repository hygiene: **Passed**
  - **Remote CI:** Not yet verified for these uncommitted changes.
- **Initial Stage 5 Baseline Overhead Measurement:** Sidecar idle working set `66.82 MB` (`54.18 MB` private bytes); post-extraction `67.06 MB` (`+0.24 MB` delta, `6.74 ms` offline mock extraction latency).
