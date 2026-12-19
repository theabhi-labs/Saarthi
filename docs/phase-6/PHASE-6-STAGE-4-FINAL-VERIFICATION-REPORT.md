# Saarthi — Phase 6 Stage 4 Final Security Verification Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S4-VERIFY` |
| **Date** | 2026-12-19 |
| **Audit Scope** | Adversarial Security & Integrity Verification of Stage 4 Memory Service & CRUD APIs |
| **Mode** | Audit Only (No Stage 5 work, no extraction, no UI features added) |
| **Overall Verdict** | **CONDITIONAL / REMEDIATION RECOMMENDED BEFORE STAGE 5–6 EXPOSURE** |

---

## Executive Summary of Audit Sections

| # | Audit Area | Verdict | Highest Finding Severity |
| :--- | :--- | :--- | :--- |
| **1** | Approval Authorization (`Renderer → Preload → Main → FastAPI`) | **FAIL** (Desktop Main/Preload flow **NOT VERIFIED** — not yet implemented) | **High** |
| **2** | Sensitive Data & Zero-Secrets Filtering | **FAIL** | **High** |
| **3** | Deletion, Expiry & WAL Integrity | **FAIL** (Delete/FTS5 purge **PASS**; Expiry TZ & `get_memory` **FAIL**) | **Medium** |
| **4** | Duplicate Detection (Lexical vs Semantic) | **PASS** *(Lexical-only limits explicitly documented)* | **Low** |
| **5** | Incognito & API Authorization | **PASS** *(HTTP Incognito registration deferred / **NOT VERIFIED** end-to-end)* | **Medium** |
| **6** | Regression Validation (`.\scripts\validate.ps1`) | **PASS (Local Only — Remote CI Pending Push)** | **Info** |

---

## 1. Approval Authorization Audit — **FAIL**

### Inspected Code Paths
- `apps/desktop/src/preload/index.ts`, `apps/desktop/src/main/index.ts` (Desktop IPC/Main boundary)
- `apps/backend/app/api/memories.py` (`X-Saarthi-Memory-Action` header parsing)
- `apps/backend/app/memory/service.py` (`_enforce_create_authorization`)
- `apps/backend/app/core/security.py` (`verify_loopback_host`, `verify_bearer_auth`)

### Findings
- **[High] `S4-AUTH-01` — Static, Replayable, Unbound Header Authorization (No One-Time Approval Binding):**
  - **Evidence:** Adversarial probe executed two consecutive `POST /api/v1/memories` calls for distinct records (`Replay test item A` → `201 Created`, `Replay test item B` → `201 Created`) using the identical static header `X-Saarthi-Memory-Action: user_confirmed`.
  - **Root Cause:** `service.py` checks only string membership (`main_action_header in ("user_confirmed", "manual_create", "auto_preference")`) paired with payload `authorization.explicit_user_confirmed`. There is **no one-time approval nonce/token (`approval_id`)**, **no cryptographic digest binding approval to `(operation, category, content)`**, **no expiry window**, and **no single-use consumption store**. Any component or caller able to send requests with the sidecar token can replay `user_confirmed` indefinitely across arbitrary memories.
- **[High] `S4-AUTH-02` — Electron `Renderer → Preload → Main` Memory Approval Flow Does Not Exist Yet (`NOT VERIFIED`):**
  - **Evidence:** Inspected `apps/desktop/src/preload/index.ts` and `apps/desktop/src/main/index.ts`. No `memory` namespace exists on `window.saarthiDesktop`, and Main exposes no `MEMORY_*` IPC handlers or interactive user-confirmation ledger yet (consistent with backend-only Stage 4 scope).
  - **Implication:** Main-process confirmation provenance cannot be verified end-to-end yet. Any direct loopback caller possessing the same-user `SAARTHI_AUTH_TOKEN` can invoke `POST /api/v1/memories` with `X-Saarthi-Memory-Action: user_confirmed` without Electron Main having observed a UI click.
- **[Medium] `S4-AUTH-03` — `PATCH` & `DELETE` Endpoints Lack Action Confirmation Binding:**
  - `PATCH /api/v1/memories/{memory_id}` and `DELETE /api/v1/memories/{memory_id}` validate the bearer token and Incognito status, without requiring a one-time Main confirmation header or nonce.
- **[Low] `S4-AUTH-04` — Consented Sensitive Records Downgraded to `sensitivity="normal"` (`service.py:196`):**
  - When `sensitive_consent_acknowledged=true` permits sensitive personal data (tested: Aadhaar digits → `201 Created`), `MemoryService.create_memory()` hardcodes `sensitivity="normal"` when calling `insert_memory()`, losing database audit visibility into which records hold consented sensitive categories.

---

## 2. Sensitive Data & Secret Filtering Audit — **FAIL**

### Inspected Code Paths & Empirical Probes
- `apps/backend/app/storage/secret_guard.py`
- `apps/backend/app/memory/sensitive_guard.py`

### Observed Probe Matrix
| Probe Input | Expected Defense | Observed Result | Classification |
| :--- | :--- | :--- | :--- |
| `password=SuperSecret99` / `otp=482910` | Block secret | `422 SECRET_DETECTED` | Expected Pass |
| `"My password is SuperSecret99"` | Block secret | **`201 Created`** (Bypassed) | **False Negative** |
| `"My OTP is 482910 for login"` | Block secret | **`201 Created`** (Bypassed) | **False Negative** |
| `"Stripe token sk_live_1234567890abcdefghij"` | Block secret | **`201 Created`** (Bypassed) | **False Negative** |
| `"My Aadhaar is 1234 5678 9012"` (no ack) | Require sensitive ack | `422 SENSITIVE_CONTENT_CONSENT_REQUIRED` | Expected Pass |
| `"My Aadhaar is 1234 5678 9012"` (`ack=true`) | Allow w/ consent | `201 Created` (`sensitivity="normal"`) | Allowed (Note `S4-AUTH-04`) |
| `"My PAN card is ABCDE1234F"` (no ack) | Require sensitive ack | `422 SENSITIVE_CONTENT_CONSENT_REQUIRED` | Expected Pass |
| `"My pan card is abcde1234f"` (lowercase, no ack) | Require sensitive ack | **`201 Created`** (Bypassed) | **False Negative** |
| `"Use card 4532 1234 5678 9010 for SaaS billing"` | Require sensitive ack | `422 SENSITIVE_CONTENT_CONSENT_REQUIRED` | Expected Pass |
| `"Order tracking id is 12345678901234"` | Allow benign number | **`422 SENSITIVE_CONTENT_CONSENT_REQUIRED`** | **False Positive** |

### Findings
- **[High] `S4-SENS-01` — Prose Secrets (`password is ...`, `OTP is ...`) Bypass `secret_guard.py`:**
  - `explicit_credential_assignment` requires `[:=]` after the keyword (`password=...`), missing natural-language statements like `"My password is SuperSecret99"` and `"My OTP is 482910 for login"`.
- **[Medium] `S4-SENS-02` — Underscore API Tokens (`sk_live_...`) Missed by `secret_guard.py`:**
  - `\bsk-[0-9A-Za-z\-_]{20,}\b` expects `-` immediately after `sk`, missing underscore tokens (`sk_live_`, `sk_test_`) and AWS `AKIA...` prefixes.
- **[Medium] `S4-SENS-03` — Lowercase Indian PAN Identifiers Bypass `sensitive_guard.py`:**
  - `national_id_pan` uses `\b[A-Z]{5}\d{4}[A-Z]\b` without `re.IGNORECASE`, allowing lowercase PANs (`abcde1234f`) through unconsented.
- **[Low] `S4-SENS-04` — Unconstrained Digit Sequences Cause False Positives on Order/Tracking IDs:**
  - `payment_card_number` (`\b(?:\d[ -]*?){13,19}\b`) lacks a Luhn checksum check or card keyword context, triggering consent rejection on benign 14-digit tracking numbers.

---

## 3. Deletion, Expiry & WAL Integrity Audit — **FAIL**

### Verified Behavior
- **Hard Deletion + FTS5 Purge (`PASS`):** Deleting a memory (`DELETE /api/v1/memories/{id}` → `200 OK`) immediately deleted the row and fired `trg_memory_ad`. Subsequent checks observed `GET → 404`, `GET /api/v1/memories → total=0`, and `POST /api/v1/memories/search → total_returned=0`.
- **Conversation Deletion Provenance (`PASS`):** Deleting parent conversation `conv_adv_01` left the child memory intact with `provenance.source_conversation_id = None` (`ON DELETE SET NULL`).
- **WAL & Backup Honesty (`PASS`):** Documented honestly in `PHASE-6-STAGE-3-IMPLEMENTATION-REPORT.md` and `PHASE-6-STAGE-3-SECURITY-REPORT.md`: deletions commit to WAL frames, `VACUUM` + `PRAGMA wal_checkpoint(TRUNCATE)` compact SQLite pages during shutdown/internal clear-all, backups reside in `backups/*.db` until rotated/removed, and **no forensic SSD/VSS disk erasure is claimed**.

### Findings
- **[Medium] `S4-DEL-01` — Timezone-Offset Expiry Bug via SQLite String Comparison (`repository.py:390, 552`):**
  - **Evidence:** Creating a memory with `expires_at="2026-12-19T17:20:57+05:30"` (equivalent to `11:50:57 UTC`, **already expired** relative to test run time `12:00 UTC`) returned `1` hit on `POST /api/v1/memories/search`.
  - **Root Cause:** SQLite queries filter `(expires_at IS NULL OR expires_at > ?)` using **lexicographic text comparison** against `datetime.now(UTC).isoformat()`, rather than normalizing stored `expires_at` values to canonical `Z`/`+00:00` UTC timestamps on write. Naive timestamps also pass `_validate_iso_timestamp_if_set` without UTC normalization.
- **[Medium] `S4-DEL-02` — `GET /api/v1/memories/{memory_id}` Returns Expired Records (`repository.py:583-599`):**
  - **Evidence:** Direct probe on an expired UTC memory (`Z` suffix) returned `in_list=False` and `search_hits=0`, yet `GET /api/v1/memories/{exp_id}` returned **`200 OK`**.
- **[Low] `S4-DEL-03` — Expired `active` Memories Trigger `409 DUPLICATE_MEMORY`:**
  - `find_duplicate_memory` (`repository.py:283`) filters `WHERE category = ? AND status = 'active'` without excluding expired rows, causing a recreate of expired text to return `409 Conflict`.
- **[Low] `S4-DEL-04` — `source_message_id` Lacks Foreign Key Constraint:**
  - `0002_expand_memory_categories.sql:21` defines `source_message_id TEXT` with no `REFERENCES messages(id) ON DELETE SET NULL`, unlike `source_conversation_id`.

---

## 4. Duplicate Detection Audit — **PASS** *(Lexical-Only Scope Documented)*

- **Observed Probe Results:**
  - Baseline create (`"I prefer dark mode"`): `201 Created`
  - Case & whitespace variant (`"  i   PREFER   dark   mode  "`): **`409 Conflict`** (`DUPLICATE_MEMORY`)
  - Trailing punctuation variant (`"I prefer dark mode."`): `201 Created`
  - Semantic paraphrase (`"Always use dark theme"`): `201 Created`
- **Honest Classification:**
  - **[Low] `S4-DUP-01` — Lexical Equality Only (No Semantic Deduplication):** Deduplication (`repository.py:275-294`) normalizes only whitespace and lowercase (`" ".join(content.lower().split()) == normalized_target`) over the `200` most recently updated active memories (`LIMIT 200`) within the same `category`. Punctuation changes, cross-category duplicates, semantic paraphrases, and Hindi/English equivalents are **not** detected as duplicates.

---

## 5. Incognito & API Authorization Audit — **PASS** *(with Deferred HTTP Registration)*

### Observed Endpoint Matrix (All 6 Memory Endpoints)
Tested every route with valid loopback `Host: 127.0.0.1:8000`:
- `POST /api/v1/memories`, `GET /api/v1/memories`, `GET /api/v1/memories/{id}`, `PATCH /api/v1/memories/{id}`, `DELETE /api/v1/memories/{id}`, `POST /api/v1/memories/search`:
  - Missing `Authorization` header → **`401 Unauthorized`** (`6/6`)
  - Invalid Bearer token → **`401 Unauthorized`** (`6/6`)
  - `X-Saarthi-Incognito: true` → **`403 Forbidden`** (`6/6`)
  - Non-loopback `Host` header → blocked by `verify_loopback_host` (`403 INVALID_HOST`)
- **Session Metadata & Renderer-Controlled Fields:**
  - Registered `IncognitoSessionRegistry` session in `X-Saarthi-Session-Id` → `403 Forbidden`
  - Spoofed/unverified `incog_spoofed_999` in `X-Saarthi-Session-Id` or `incog_untrusted_conv` in `source_conversation_id` → `403 Forbidden`
  - Renderer JSON `authorization.explicit_user_confirmed=true` without `X-Saarthi-Memory-Action` header → `403 MISSING_MAIN_AUTHORIZATION`
  - `approval_source="auto_preference"` under default `"ask"` policy → `403 EXPLICIT_CONFIRMATION_REQUIRED`
  - `PATCH` attempting to mutate `approval_source` or `source_conversation_id` → `422 Unprocessable Entity` (`extra="forbid"`)

### Deferred Gap
- **[Medium] `S4-INC-01` — HTTP Incognito Registration Endpoints Not Yet Exposed (`NOT VERIFIED` End-to-End from Electron Main):**
  - `apps/backend/app/storage/incognito.py:11` notes `/api/v1/incognito-sessions` HTTP endpoints are deferred, and `apps/backend/app/main.py` mounts only `memories_router`, `chat`, `voice`, health, and shutdown. In-process Python registration works and endpoints fail closed, but Electron Main → FastAPI HTTP Incognito session lifecycle registration remains **deferred to Stage 6**.

---

## 6. Regression Validation & Repository Status — **PASS (Local Only)**

Executed `powershell -ExecutionPolicy Bypass -File ".\scripts\validate.ps1"` after creating this report (`VALIDATE_EXIT=0`):
- **Frontend (`apps/desktop`):**
  - ESLint (`npm run lint`): `0` errors
  - Prettier (`npm run format:check`): All matched files compliant
  - TypeScript strict (`main`, `preload`, `renderer`, `tests`): `0` errors
  - Vitest: **`9 files / 48 tests passed`**, `0` failed
  - Vite build (`main`, `preload`, `renderer`): Succeeded
  - `npm audit --audit-level=high`: `0` vulnerabilities
- **Backend (`apps/backend`):**
  - Ruff lint (`ruff check .`): `All checks passed!`
  - Ruff format (`ruff format --check`): `61 files already formatted`
  - MyPy strict (`mypy .`): `Success: no issues found in 61 source files`
  - Pytest: **`48 passed, 0 failed`** (`test_ai_providers.py`: 8, `test_auth.py`: 8, `test_bootstrap.py`: 4, `test_chat_api.py`: 6, `test_memory_service_and_api.py`: 5, `test_storage_foundation.py`: 10, `test_voice.py`: 7)
  - `pip-licenses`: `51` Python packages checked, zero AGPL
- **Hygiene Check (`validate_repo.py`):** Passed.
- **Git & Remote CI Status:**
  - Local changes (Phase 6 Stages 3–4 + updated Phase 5 docs) remain **uncommitted** on the local workspace (`git status --short`).
  - **Remote GitHub Actions CI has NOT executed or passed for any Phase 6 commit** (last verified green remote run remains Phase 5 commit `250dd49`, run `49745347788`).

---

## 7. Prioritized Remediation Queue Before Stage 5/6 Wiring

1. **[High]** Implement Main-minted, short-lived, single-use confirmation capabilities (`approval_id` / nonce bound to operation + canonical content hash) before wiring Preload/Main memory IPC (`S4-AUTH-01`, `S4-AUTH-02`).
2. **[High/Medium]** Expand `secret_guard.py` / `sensitive_guard.py` to detect prose secrets (`password is`, `OTP is`), `sk_live_` / `AKIA` keys, and case-insensitive PAN (`re.IGNORECASE`), add Luhn validation to reduce false positives on tracking numbers, and preserve real `sensitivity` tier on consented sensitive rows (`S4-AUTH-04`, `S4-SENS-01`..`S4-SENS-04`).
3. **[Medium]** Normalize all `expires_at` inputs to canonical UTC ISO-8601 (`+00:00`) before storage, enforce `expires_at` checks in `get_memory()` and `find_duplicate_memory()`, and consider `ON DELETE SET NULL` or explicit cleanup for `source_message_id` (`S4-DEL-01`..`S4-DEL-04`).
4. **[Medium]** Expose authenticated loopback `/api/v1/incognito-sessions` start/end endpoints for Electron Main when implementing Stage 6 UI & session wiring (`S4-INC-01`).
