# Saarthi — Phase 6 Stage 4 Security Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S4-SEC` |
| **Date** | 2026-12-19 |
| **Related Design** | `DOC-P6-SEC`, `PHASE-6-STAGE-3-SECURITY-REPORT.md`, `PHASE-6-STAGE-3-FINAL-VERIFICATION-REPORT.md` |

---

## 1. Stage 4 Security Controls Implemented & Verified

1. **Loopback & Bearer Authentication on All Memory Endpoints:**
   - Every route on `/api/v1/memories` enforces `verify_loopback_host` and constant-time `verify_bearer_auth` dependencies, plus shutdown gating (`503 SERVICE_SHUTTING_DOWN`).
   - Direct requests without a valid session token return `401 Unauthorized`.
   - Electron Renderer retains zero SQLite access, zero filesystem path access, and zero backend bearer tokens.

2. **Trusted Authorization Boundary for Permanent Memory Writes:**
   - `POST /api/v1/memories` never trusts raw JSON booleans (`explicit_user_confirmed: true`) on their own.
   - Creation requires BOTH a valid `X-Saarthi-Memory-Action` Main-boundary header (`user_confirmed`, `manual_create`, or `auto_preference`) AND satisfaction of backend `MemoryRetentionPolicy` persisted in `user_settings` (`ask` default, `auto_preferences` allowing preference-only low-sensitivity auto-save, `manual_only` blocking `user_confirmed`/`auto_preference` capture).

3. **Zero-Secrets & Sensitive-Category Filtering (`sensitive_guard.py`):**
   - `assert_no_secrets()` rejects API keys, bearer credentials, JWTs, PEM private keys, and inline password/API key/OTP assignments with `422 SECRET_DETECTED` across both `create_memory` and `update_memory`.
   - Sensitive patterns (national IDs such as Aadhaar/PAN/SSN-like sequences, payment cards, bank/IFSC/CVV/IBAN financial identifiers, and medical/health terms) are unconditionally blocked during automatic capture (`422 SENSITIVE_AUTO_CAPTURE_BLOCKED`) and require explicit `sensitive_consent_acknowledged=true` for manual/confirmed storage (`422 SENSITIVE_CONTENT_CONSENT_REQUIRED`).

4. **Strict DTO Boundaries & Immutable Provenance (`schemas.py`, `repository.py`):**
   - All request schemas use `ConfigDict(extra="forbid")`, max `600`-character bounded content, null-byte rejection, and strict ID pattern validation (`^[A-Za-z0-9_-]{4,64}$`).
   - `PATCH /api/v1/memories/{memory_id}` rejects attempts to overwrite `id`, `source_conversation_id`, `source_message_id`, `approval_source`, or `created_at` with `422`.
   - References to unknown `source_conversation_id` values fail closed with `422 INVALID_SOURCE_CONVERSATION` rather than silently storing dangling provenance or auto-creating conversations.

5. **Parameterized SQL & Safe Bilingual FTS5 Search:**
   - All `StorageRepository` queries use bound SQLite parameters (`?`).
   - User search input flows through `expand_search_query_for_fts()` and `build_safe_fts5_match_query()`, stripping FTS5 operators, wildcards, column qualifiers, and quotes so SQL injection and malformed FTS operator injection fail harmlessly without errors or leaked schema details.

6. **Fail-Closed Incognito Enforcement (`IncognitoSessionRegistry`):**
   - All CRUD and search operations invoke `_assert_not_incognito()` before reading or writing SQLite.
   - Requests carrying an authenticated registered Incognito `session_id` OR `X-Saarthi-Incognito: true` are denied (`403 INCOGNITO_PERSISTENCE_DENIED`).
   - Spoofed `incog_` strings passed as `source_conversation_id` or `session_id` are never trusted as authorization and are explicitly blocked.

7. **Safe Logging & Minimal Exposure:**
   - `apps/backend/app/api/memories.py` logs only opaque metadata (`id`, `category`, `hits`, error `code`), never raw memory content, entities, queries, or secrets.
   - No `DELETE /api/v1/memories` unrestricted bulk-wipe endpoint is exposed.

---

## 2. Explicit Scope Notes & Carried-Forward Limitations

- **Main-to-Sidecar Incognito Registration Wiring:** The HTTP endpoints enforce `IncognitoSessionRegistry` checks against registered backend sessions and `X-Saarthi-Incognito` claims, while end-to-end Electron Main session-mode registration/UI wiring remains deferred to the Stage 6 UI & chat integration milestone (fail-closed behavior preserved).
- **HTTP Header Trust Scope:** `X-Saarthi-Memory-Action` and `X-Saarthi-Incognito` are accepted only over authenticated loopback requests holding Main's launch-scoped 256-bit bearer token (`SAARTHI_AUTH_TOKEN`). Same-user malicious local processes running under the identical Windows user context remain outside SQLite/DPAPI threat isolation, consistent with Phase 1–6 threat model documentation.
- **Unencrypted SQLite WAL:** As established in `ADR-P6-02` and `PHASE-6-STAGE-3-SECURITY-REPORT.md`, `saarthi.db` remains plain unencrypted SQLite protected by per-user Windows NTFS ACLs (and optional OS BitLocker).
