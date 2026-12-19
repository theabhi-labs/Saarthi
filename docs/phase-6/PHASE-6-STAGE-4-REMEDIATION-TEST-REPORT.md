# Saarthi — Phase 6 Stage 4 Remediation Test Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S4-REM-TEST` |
| **Date** | 2026-12-19 |
| **Test Hardware / Runtime** | Windows 11, Node/Vitest `5.1.2`, Python `3.12.4`, SQLite `3.45.3` (WAL + FTS5) |

---

## 1. Adversarial Backend & Real-Sidecar Test Coverage

### Python Backend Tests (`apps/backend/tests/test_memory_service_and_api.py` & `test_storage_foundation.py`)
- **Static Header & Renderer Boolean Replay:** Legacy `X-Saarthi-Memory-Action: user_confirmed` + `explicit_user_confirmed: true` rejected `403 MISSING_MEMORY_APPROVAL`.
- **Single-Use Approval Reuse:** Valid CREATE, PATCH, and DELETE one-time approvals succeed once (`201`/`200`), and immediate replay returns `403 APPROVAL_ALREADY_USED`.
- **Concurrent Approval Consumption Race:** `asyncio.gather` launching `10` concurrent creates with the identical signed approval token yields strictly `1` `"OK"` and `9` `"APPROVAL_ALREADY_USED"`.
- **Expired Approval:** Backdated envelope (`issued_at` 120s ago, 10s TTL) fails closed `403 APPROVAL_EXPIRED`.
- **Binding Tamper Checks:** Modified content (`403 APPROVAL_PAYLOAD_MISMATCH`), wrong `X-Saarthi-Session-Id` (`403 APPROVAL_SESSION_MISMATCH`), wrong `memory_id` (`403 APPROVAL_TARGET_MISMATCH`), wrong operation (`403 APPROVAL_OPERATION_MISMATCH`), and missing PATCH/DELETE approval tokens (`403`) all fail closed.
- **Natural-Language & Token Secret Detection:** Rejected `422 SECRET_DETECTED` across `"My password is SuperSecret99"`, `"My OTP is 482910 for login"`, `"My API key is ..."`, `"My bearer token is ..."`, `"My Stripe secret is sk_live_..."`, `"My GitHub token is ghp_..."`, `"password: ..."`, `"password=..."`, and Hinglish `"mera password ... hai"`; verified non-secret `"My password is strong and unique."` succeeds (`201`).
- **Sensitive Data, Luhn & Audit Metadata:** Lowercase PAN (`"abcde1234f"`) and Luhn-valid Visa card (`4111 1111 1111 1111`) blocked `422 SENSITIVE_CONTENT_CONSENT_REQUIRED` without consent; 14-digit non-Luhn tracking ID (`12345678901234`) allowed (`201`, `sensitivity="normal"`); consented PAN saved with `sensitivity="sensitive_consented"`.
- **UTC Timezone Expiry (`Z`, `+05:30`, `-07:00`):** Equivalent expired instants across all three formats excluded from `GET` (`404`), `list`, `search` (`0` hits), and duplicate detection (recreating identical active memory returns `201`).
- **Schema Migration `0003` & Provenance FK:** Confirmed `0001`–`0003` run cleanly on fresh/repeated start, `v4` rollback preserves data, invalid `source_message_id` returns `422 INVALID_SOURCE_MESSAGE`, and deleting the parent message sets `provenance.source_message_id = None` via `ON DELETE SET NULL`.

### Electron Main → Real FastAPI Integration Tests (`apps/desktop/tests/memory-bridge-integration.test.ts`)
- Verified `validateMemoryCreatePayload`, `validateMemoryUpdatePayload`, `validateMemoryProposalApprovePayload`, and `validateChatStreamPayload` reject Renderer-supplied `explicitUserConfirmed`, `approvalToken`, `approvalSource`, `sourceConversationId` (in updates), `sessionId`, `session_id`, `ownerSessionId`, `owner_session_id`, and `X-Saarthi-Session-Id` keys, and `scrubSensitiveOutput` scrubs `SAARTHI_APPROVAL_SECRET`.
- Verified real `SidecarSupervisor` (`SAARTHI_AI_PROVIDER=mock` pinned deterministically with env restore) + shared `MainSessionIdentity` across `MainChatBridge` and `MainMemoryBridge` → spawned Python FastAPI sidecar:
  - Distinct 256-bit `token` and `approvalSecret` generated per launch and hidden from Renderer responses; single Main-owned `MainSessionIdentity` shared across chat and memory bridges.
  - Denied Main confirmation (`confirmMemoryAction` returns `false`) aborts before calling FastAPI (`0` persisted rows).
  - Real CREATE (with `+05:30` `expiresAt` normalized byte-for-byte to `...Z` matching canonical payload SHA-256) → GET → FTS5 SEARCH → UPDATE → spoofed `incog_` prefix denial (`403`) → DELETE lifecycle verified end-to-end against real SQLite WAL.
  - Direct loopback bypass without `X-Saarthi-Approval-Token` and tampered delete approval rejected `403`.

---

## 2. Measured Stage 4 Latency After Remediation (`10,000` SQLite WAL Rows)

Observed directly on Windows (`[STAGE4_BENCH]`):
- **Create Memory (incl. HMAC verify + atomic `consumed_memory_approvals` write + FTS5):** `5.93 ms`
- **Get Memory:** `3.74 ms`
- **Update Memory:** `8.85 ms`
- **Delete Memory:** `9.95 ms`
- **Paginated List (`page=50`, `page_size=25` over `10,000` rows):** `27.12 ms`
- **FTS5 Search (`limit=10` over `10,000` rows):** `21.55 ms`

---

## 3. Repository Local Validation Summary & CI Distinction

Latest local validation executed via `powershell -ExecutionPolicy Bypass -File ".\scripts\validate.ps1"` (`exit code 0`, covering combined Stage 4 remediation + Stage 5 implementation; **local validation only, not remote CI**):
- **Desktop (`apps/desktop`):** ESLint `0` errors, Prettier `format:check` passed, TypeScript strict (`tsc --noEmit` across main/preload/renderer/tests) passed, Vitest **`10 files / 52 tests passed`**, Vite build (main + preload + renderer) passed, and `npm audit --audit-level=high` reported `0` high+ vulnerabilities.
- **Backend (`apps/backend`):** Ruff lint & format check passed across **`64` Python files**, MyPy strict passed with **`0` issues across `64` source files**, Pytest passed **`59 passed, 0 failed`** (`1` non-fatal Starlette `BlockingPortal` deprecation warning), `pip-licenses` (`51` packages, zero AGPL) passed, and `validate_repo.py` repository hygiene passed.
- **Unverified / Remote CI Status:** Remote GitHub Actions has **not** yet executed or been verified against these uncommitted edits. Live Gemini extraction with external credentials and interactive Electron `dialog.showMessageBox` UI clicks also remain unverified locally (`MockAIProvider` and Main confirmation stubs were used in automated suites).
