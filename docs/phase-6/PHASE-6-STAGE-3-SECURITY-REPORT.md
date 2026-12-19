# Saarthi — Phase 6 Stage 3 Security Report

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-S3-SEC` |
| **Date** | 2026-12-19 |
| **Related Design** | `DOC-P6-SEC`, `ADR-P6-01`, `ADR-P6-02`, `ADR-P6-05` |

---

## 1. Implemented Security Controls

1. **Trusted Main-to-Sidecar Database Path Injection:**
   - Only Electron Main computes `path.join(app.getPath('userData'), 'data')` and validates it via `validateAndResolveDataDir()` before injecting `SAARTHI_DATA_DIR` into Python's process environment.
   - Electron Renderer has zero filesystem APIs, zero database configuration controls, and never receives database paths over Preload IPC.
   - Backend `resolve_database_paths()` independently validates paths (rejecting relative paths, `..` traversal, null bytes, Windows OS roots, symlinks/junctions) and fails closed with `StorageInitializationError`.

2. **Parameterized SQL & FTS5 Injection Immunity:**
   - Every relational query in `migrator.py` and `repository.py` uses strict SQLite bound parameters (`?`).
   - User search text passed to `FTS5 MATCH` flows through `build_safe_fts5_match_query()`, stripping FTS operators (`AND`, `OR`, `NOT`, `NEAR`), wildcards (`*`), quotes, column filters (`:`), and grouping tokens into double-quoted safe literals.

3. **Zero Plaintext Secrets in SQLite (`secret_guard.py`):**
   - `assert_no_secrets()` blocks persistence when input matches Google API keys (`AIza*`), `AQ.*` tokens, OpenAI/Anthropic `sk-*` keys, GitHub `gh*_*` tokens, `Bearer` credentials, JWTs (`eyJ...`), PEM private key headers, or `password=...` / `api_key=...` / `otp=...` assignments.

4. **Backend-Authoritative Incognito Session Boundary (`incognito.py`):**
   - `IncognitoSessionRegistry.register_incognito_session()` requires `trusted_boundary_verified=True` (rejecting untrusted callers).
   - `assert_persistence_allowed()` denies all conversation, message, memory write, and FTS5 read operations whenever a server-registered Incognito `TrustedSessionContext` OR `claimed_incognito=True` is active.
   - Crucially, passing an unverified client string prefixed with `"incog_"` (e.g., `conversation_id="incog_spoofed_123"`) is **explicitly rejected** rather than treated as trusted Incognito proof or leaked into `conversations`.

5. **Fail-Closed Startup & Integrity Verification:**
   - Corrupt SQLite files (`PRAGMA quick_check` failure), unknown schema versions, tampered migration checksums, unavailable `FTS5`, or `WAL`/`foreign_keys=ON` verification failures immediately raise startup errors (`StorageInitializationError` / `StorageMigrationError`) without silently destroying existing user data.
   - No new public HTTP/IPC endpoints exposing DB access or `DELETE_ALL_LOCAL_DATA` exist in Stage 3.

---

## 2. Documented Threat-Model Limitations (`ADR-P6-02`)

- **Unencrypted at Rest:** `saarthi.db` and `backups/*.bak.db` are **plain unencrypted SQLite WAL files**.
- They rely on Windows per-user NTFS ACLs (and optional OS BitLocker volume encryption) and are **not** protected against malicious processes executing under the same Windows user account or local Administrators.
- As noted in `PHASE-6-STAGE-3-IMPLEMENTATION-REPORT.md`, SQLite `VACUUM` removes deleted records cleanly from database pages, not from Windows Volume Shadow Copies or underlying SSD blocks.
