# Saarthi — Phase 6 Stage 4 Remediation Security Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S4-REM-SEC` |
| **Date** | 2026-12-19 |
| **Security Posture** | Remediated — All Audit High & Medium Exploitable Deficiencies Closed |

---

## 1. Security Architecture After Remediation

```text
React Renderer (Untrusted)
   │  Typed IPC only (strict key allowlist; explicitUserConfirmed / approval tokens disallowed)
   ▼
Preload Bridge (window.saarthiDesktop.memory.*)
   │
   ▼
Electron Main Process (MainSessionIdentity + MainMemoryBridge + MainChatBridge + SidecarSupervisor)
   ├─ 1. Validates trusted origin & IPC arguments (rejects session/approval forgery)
   ├─ 2. Prompts OS native confirmation dialog (dialog.showMessageBox, Cancel default)
   ├─ 3. Mints 256-bit single-use HMAC-SHA256 token bound to:
   │       (op, memory_id, SHA-256 canonical payload, MainSessionIdentity, short TTL)
   └─ 4. Sends Bearer + X-Saarthi-Session-Id + X-Saarthi-Approval-Token over 127.0.0.1
   ▼
Authenticated FastAPI Sidecar (/api/v1/memories*)
   ├─ 1. Constant-time Bearer auth + Loopback Host verification
   ├─ 2. IncognitoSessionRegistry fail-closed check
   ├─ 3. Cryptographic HMAC + TTL + op + memory_id + session + payload hash verification
   ├─ 4. Atomic SQLite single-writer consumption (`consumed_memory_approvals` PK inside BEGIN IMMEDIATE)
   └─ 5. 3-layer Secret Guard + Sensitivity + Luhn + UTC expiry + Parameterized FTS5 SQL
```

---

## 2. Security Properties Achieved

1. **Zero Renderer Token, Session, or Approval Forgery:**
   - Renderer JavaScript has zero access to `SAARTHI_AUTH_TOKEN`, `SAARTHI_APPROVAL_SECRET`, `MainSessionIdentity`, or any issued `X-Saarthi-Approval-Token`.
   - `validateMemoryCreatePayload()`, `validateMemoryUpdatePayload()`, `validateMemoryProposalApprovePayload()`, and `validateChatStreamPayload()` explicitly reject unknown/forged keys (`explicitUserConfirmed`, `approvalToken`, `approvalSource`, `sessionId`, `session_id`, `ownerSessionId`, `owner_session_id`, `X-Saarthi-Session-Id`, provenance keys).
   - FastAPI ignores JSON `authorization.explicit_user_confirmed` for authorization decisions (`explicit_user_confirmed` cannot authorize writes), assigns `owner_session_id` exclusively from authenticated `X-Saarthi-Session-Id` on volatile proposals, and assigns `approvalSource` authoritatively in Electron Main.

2. **Single-Use Atomic Enforcement & Concurrency Immunity:**
   - Every token carries >= 256 bits of random entropy (`token_id` 64 hex chars), expires within the bounded TTL (`SAARTHI_MEMORY_APPROVAL_TTL_SECONDS`, default `60`s), and is recorded atomically inside the exact same `DbWorker.execute_tx()` (`BEGIN IMMEDIATE`) transaction as the `memory_items` SQL mutation (`consumed_memory_approvals` PK + `_NothingModifiedRollback` + `StorageError` rollback wrapping on `sqlite3.Error`).
   - Concurrent `asyncio.gather` replay races deterministically allow strictly 1 execution and fail closed (`403 APPROVAL_ALREADY_USED`) on all replicas.

3. **Layered Zero-Secrets & Reduced False Positives:**
   - Prose statements (`My password is ...`, `My OTP is ...`, `My pin is 4921 for phone`, `mera pin 4921 hai phone ke liye`), imperative credential requests (`Store my password for later`, `Save secret token ...`), provider prefixes (`AIza`, `sk_live_`, `sk_test_`, `whsec_`, `AKIA`, `gh*`, `github_pat_`), and key-value forms (`pin_code=1234`, `password=...`, `api_key=...`) block storage (`422 SECRET_DETECTED`) without logging rejected user text.
   - Case-insensitive PAN (`[A-Za-z]{5}\d{4}[A-Za-z]`), Luhn-validated payment cards, and plausible Aadhaar disclosures require `sensitive_consent_acknowledged=true`, while postal PIN addresses (`My postal pin code is 560001 in Bengaluru`) and prefixed 12-digit order/tracking IDs avoid false positives.

4. **Strict Timezone-Independent Expiry & Provenance Integrity:**
   - All `expires_at` values normalize to canonical UTC (`...Z`), SQLite compares via `julianday()`, and expired memories are invisible across `GET`, `list`, `search`, and duplicate checks.
   - `source_message_id` is protected by `FOREIGN KEY ... ON DELETE SET NULL` and verified at insert time.

---

## 3. Honest Remaining Limitations & Threat Model Boundaries

- **Same-User Windows Process & Shared-Bearer Boundary (`SESS-BEARER-01`):** As established across Phases 1–6, Electron Main and Python Sidecar share launch secrets in OS process memory/environment, and `saarthi.db` is unencrypted SQLite protected by NTFS ACLs; malicious code executing under the identical Windows user context remains outside isolation. FastAPI trusts `X-Saarthi-Session-Id` on loopback HTTP when presented with Main's `SAARTHI_AUTH_TOKEN`, which is acceptable strictly under the current single-user local desktop trust boundary; per-session cryptographic credentials (e.g., per-session JWT/mTLS) would be required before supporting multiple users or remote clients.
- **Natural-Language Heuristic Limits:** Contextual secret detection blocks common English/Hinglish credential phrasing (`"my password is ..."`, `"my OTP is ..."`, `"my pin is 4921 for phone"`, `"Store my password for later"`), while avoiding common adjectives (`"strong"`, `"weak"`, `"expired"`). It is a defense-in-depth heuristic, not full NLP semantic secrecy classification—novel phrasing without credential keywords or multi-sentence indirection cannot be guaranteed 100% caught. Similarly, payment-card Luhn validation and `_detect_aadhaar()` contextual prefix checks reduce false positives on tracking numbers, while any coincidental Luhn-valid 13–19 digit non-card number or bare 12-digit number outside order/tracking context remains conservatively flagged as sensitive.
- **Lexical Duplicate Detection Scope:** Duplicate detection remains normalized lexical equality bounded to the 200 most recent active records per category; semantic paraphrase deduplication is out of scope until Stage 6+.
- **Deferred HTTP Incognito Registration (`S4-INC-01`):** Backend `IncognitoSessionRegistry` and forged `incog_` rejection fail closed and were tested in both Python and Main→Sidecar tests, but dedicated HTTP `/api/v1/incognito-sessions` registration routes between Electron Main and FastAPI remain deferred to Stage 6. Full HTTP Incognito registration is therefore not complete yet.
