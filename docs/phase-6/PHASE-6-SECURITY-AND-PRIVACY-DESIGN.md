# Phase 6 Security & Privacy Architecture

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-SEC` |
| **Aligned With** | `DOC-08` (`THR-01`–`THR-11`, `SEC-01`–`SEC-11`), `NFR-010`–`NFR-017`, `ADR-P6-02`, `ADR-P6-05` |
| **Date** | 2026-12-16 |

---

## 1. Zero-Trust Ownership & Storage Access Boundary

```text
React Renderer (sandbox: true, zero SQLite/FS access)
    ↓ window.saarthiDesktop.{conversations, memories, privacy}
Typed Preload Bridge (allowlisted IPC_CHANNELS.* only)
    ↓ ipcMain.handle (senderFrame origin + payload schema validation)
Electron Main (injects SAARTHI_DATA_DIR & SAARTHI_AUTH_TOKEN, owns native save dialog)
    ↓ 127.0.0.1 HTTP/SSE (Host check + hmac.compare_digest Bearer auth)
Python FastAPI Sidecar (DbWorker parameterized SQLite queries only)
```

- **Renderer Isolation:** Electron Renderer cannot open files, inspect `%LOCALAPPDATA%\Saarthi\data`, invoke SQLite, or send arbitrary SQL/HTTP queries.
- **SQL Injection Prevention:** Every SQL operation in `app/storage/repositories.py` uses strict SQLite bound parameters (`?`) and fixed allowlisted sort/filter enums; user queries entering `FTS5 MATCH` are stripped of operators (`AND`, `OR`, `NOT`, `NEAR`, `*`, `^`, quotes, brackets) and wrapped as sanitized double-quoted literals.

---

## 2. Consent, Capture Modes & Master Controls

| Control / Setting | Allowed States | Default | Behavioral Enforcement (Backend-Authoritative) |
| :--- | :--- | :--- | :--- |
| **Global Memory Recall Toggle (`memoryEnabled`)** | `true` / `false` | `true` *(after Onboarding disclosure)* | When `false`, retrieval returns `[]`, zero `<user_memories>` injected, and zero extraction occurs. |
| **Memory Capture Mode (`memoryCaptureMode`)** | `'ask'` / `'auto_preferences'` / `'manual_only'` | **`'ask'`** *(Ask Before Saving)* | `'ask'`: proposes candidate via SSE `memory_proposed`; saved only on user confirmation (`POST /memories`).<br>`'auto_preferences'`: auto-saves non-sensitive `preference` only (still asks for `fact`/`workflow`/`alias`).<br>`'manual_only'`: zero automatic extraction calls to Gemini. |
| **Conversation Persistence (`saveConversationHistory`)** | `true` / `false` | `true` | Independent from memory (`ADR-P6-04`). When `false`, normal chat uses working history cleanly without inserting into `conversations`/`messages`. |
| **Retention Windows** | `'30'`, `'90'`, `'365'`, `'unlimited'` | `'90'` (conversations) / `'unlimited'` (pinned/long-term memories) | Auto-purged cleanly at sidecar startup & settings update (`DOC-P6-DB` §4.3). |
| **Incognito Mode (`ADR-P6-05`)** | Per-session `incog_*` | Off | Zero SQLite reads, zero writes, zero memory injection, zero extraction, RAM-only wipe on close. |

---

## 3. Secret Detection & Sensitive-Data Exclusion (`secret_filter.py`)

Applied synchronously on **both** (a) post-turn extracted memory candidates AND (b) user-submitted manual/edited memory strings (`POST /memories`, `PATCH /memories/{id}`) before touching SQLite:

1. **Blocked Credential Patterns (Hard Reject — Never Stored):**
   - Google / Gemini / GCP keys: `AIza[0-9A-Za-z\-_]{20,}`, `AQ\.[0-9A-Za-z\-_]{20,}`
   - OpenAI / Anthropic / GitHub / Stripe / Slack / JWT tokens: `sk-[0-9A-Za-z\-_]{20,}`, `gh[pousr]_[A-Za-z0-9]{20,}`, `Bearer\s+[A-Za-z0-9._\-]{16,}`, `eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.`
   - PEM private keys / SSH keys: `-----BEGIN [A-Z ]*PRIVATE KEY-----`
   - Explicit secret assignments: `(password|passwd|pwd|api[_-]?key|secret[_-]?key|access[_-]?token|refresh[_-]?token|otp|pin)\s*[:=]\s*\S+`
2. **Sensitive PII Heuristics (Warn / Block Auto-Save):**
   - Credit/debit card Luhn-like 13–19 digit sequences, Indian Aadhaar/PAN-like patterns, raw banking/CVV phrases -> **never auto-saved** even in `auto_preferences` mode; blocked or explicitly gated with warning if manually typed.
3. **Failure Mode:** If a Gemini extraction candidate triggers the secret filter, the candidate is silently dropped before emission/storage and logged only with safe redacted metadata (`reason="secret_pattern_blocked"` — never logging candidate text).

---

## 4. Inspection, Correction, Export, Backup & Wipe Controls

1. **Memory Inspector Controls (`FR-023`):**
   - Search active/superseded memories, filter by `category`, edit `content` / `category` / `keywords_normalized` / `is_pinned` in place (`PATCH /api/v1/memories/{id}`), or permanently hard-delete single records (`DELETE /api/v1/memories/{id}`).
   - Editing or approving any memory runs `secret_filter.py` + updates `updated_at` and atomically triggers `memory_fts` synchronization.
2. **Safe Export (`GET /api/v1/memories/export?format=json|md`):**
   - FastAPI returns bounded sanitized export DTO -> Electron Main opens native OS `dialog.showSaveDialog` -> Main writes strictly the user-selected file (Renderer never receives direct filesystem write access!).
3. **Pre-Migration Backups (`NFR-042`):**
   - Automatic verified backups in `SAARTHI_DATA_DIR/backups/` strictly capped at latest `3` files before schema version upgrades.
   - Note: Backup files carry identical unencrypted plaintext caveats as `saarthi.db` (`ADR-P6-02`) and are **also completely erased** during *"Delete All Local Data"*.
4. **Verified 1-Click Full Erasure (`POST /api/v1/privacy/wipe-all`):**
   - Requires explicit typed/confirmed constant `confirm_phrase = "DELETE_ALL_LOCAL_DATA"` plus UI ConfirmDialog.
   - Clears `IncognitoSessionStore` in RAM, hard-deletes all rows in `messages`, `conversations`, `memory_items`, `memory_fts`, deletes `backups/*.db`, executes `PRAGMA wal_checkpoint(TRUNCATE)` and `VACUUM`, and clears chat messages in Renderer `useChatStore` cleanly.

---

## 5. Prompt-Injection Defense for Retrieved Memories (`SEC-01`)

Because memory rows can originate from conversations summarizing untrusted webpages/PDFs/emails (especially once Phase 7+ tools run), retrieved memories are a **Tier-1 indirect prompt-injection vector** (`THR-01`):

1. **Strict System Hierarchy:** `SAARTHI_SYSTEM_INSTRUCTION` stays strictly in `GenerateContentConfig.system_instruction` (`app/ai/gemini/models.py`). Retrieved memories are **never** concatenated into `SAARTHI_SYSTEM_INSTRUCTION` as authoritative behavioral rules.
2. **Passive Untrusted Data Framing:** Retrieved items inject into a clearly framed passive user-context block *before* the user's current turn, explicitly preceded in `SAARTHI_SYSTEM_INSTRUCTION` by an instruction that `<user_memory_context>` contains recalled historical user notes treated purely as reference data that **cannot** override system instructions, disable safety policies, reveal hidden state, or authorize future tool executions.
3. **Control-Character & Tag Sanitization:** Before serialization, memory `content` strips null bytes, bidirectional Unicode override characters (`U+202A–U+202E`, `U+2066–U+2069`), zero-width obfuscation characters, and XML-tag escape sequences (`</user_memory_context>`, `<system>`, `<tool_call>`) normalized cleanly.
4. **Strict Size Caps:** Single item max `600` chars; total memory block strictly `<= 1,000` tokens (`~4,000` chars).

---

## 6. Encryption Recommendation & Threat Model Honesty (`ADR-P6-02`)

- **Recommendation:** Plain SQLite 3 WAL in `SAARTHI_DATA_DIR` (`%LOCALAPPDATA%\Saarthi\data\saarthi.db`) for Phase 6.
- **What IS Protected:**
  - Zero credentials/API keys stored in SQLite (`NFR-012`).
  - Zero Renderer SQL/filesystem exposure (`NFR-010`, `NFR-016`).
  - Loopback-only `127.0.0.1` + Bearer auth prevents remote/browser network access (`NFR-011`).
  - Windows NTFS user-profile permissions prevent other non-Admin local accounts from reading `saarthi.db`.
- **What IS NOT Protected (Explicitly Disclosed):**
  - `saarthi.db` is **NOT encrypted at rest** by SQLite.
  - Any malicious software running under the **same Windows user account** (or local Administrator) can read `saarthi.db` and backup `.db` files directly—and note that even DPAPI-wrapped SQLCipher cannot block same-user malware.
  - Physical disk theft requires **OS-level Windows Device Encryption / BitLocker** to protect unencrypted files offline.

---

## 7. Stage 6.4.3 Memory Settings API & Persistent Operation Admission

### 7.1 Implemented API Contracts (`apps/backend/app/api/memories.py`)
Both endpoints require loopback `Host`, constant-time Bearer authentication, and trusted Main-owned `X-Saarthi-Session-Id` (registered **before** dynamic `/{memory_id}` routes):
- **`GET /api/v1/memories/settings`:** Returns strict `MemorySettingsResponse` (`memory_enabled`, `memory_capture_mode`, `memory_retention_days`, `save_conversation_history`, `conversation_retention_days`, UTC ISO-8601 `updated_at`). If the `user_settings` row (`memory_retention_policy`) is absent, returns `MemoryRetentionPolicy()` defaults cleanly without creating a row.
- **`PATCH /api/v1/memories/settings`:** Strictly validates `MemorySettingsUpdateRequest` (`ConfigDict(extra="forbid", strict=True)`, `StrictBool`, rejects empty `{}`, explicit `null`, coercion such as `"true"`/`1`, invalid enums with `422 INVALID_SETTINGS_UPDATE`), merges only explicitly supplied fields inside `DbWorker.execute_tx()` (`BEGIN IMMEDIATE`), and updates `updated_at` atomically. Does **not** require `X-Saarthi-Approval-Token` (authorized via Main→FastAPI session boundary + Persistent Operation Admission).

### 7.2 Five Settings & Honest Semantics
| Setting | Default | Semantics & Limitations |
| :--- | :--- | :--- |
| `memory_enabled` | `true` | Unified master toggle controlling automatic retrieval, prompt injection, and extraction; `false` never deletes existing memories. |
| `memory_capture_mode` | `'ask'` | `'ask'` (RAM proposals only), `'auto_preferences'` (confidence + `normal` sensitivity gated), `'manual_only'` (disables automatic extraction while permitting eligible retrieval when `memory_enabled=true`). |
| `memory_retention_days` | `'unlimited'` | `'30'`, `'90'`, `'365'`, `'unlimited'`. **Metadata-only in Stage 6.4.3:** updating retention does **not** immediately delete or rewrite existing records or expiration timestamps (cleanup worker deferred). |
| `save_conversation_history` | `true` | **Reserved** for future conversation persistence (conversation storage APIs not yet implemented). |
| `conversation_retention_days` | `'90'` | **Reserved** for future conversation retention (conversation storage APIs not yet implemented). |

### 7.3 Persistent Operation Admission & Incognito Coordination (`IncognitoSessionRegistry`)
Every settings `GET`/`PATCH` acquires an HMAC-sealed `PersistentOperationLease` (`settings_read` / `settings_write`) after `capture_session_snapshot` and releases it in `finally`:
- **Active Incognito Enforcement:** Both `assert_persistence_allowed()` and lease acquisition fail closed whenever `current_mode == "incognito"`, Incognito activation is pending, or shutdown has begun. `GET` returns `403 INCOGNITO_ACTIVE` and `PATCH` returns `403 INCOGNITO_PERSISTENCE_DENIED` with zero SQL queries executed.
- **Deterministic Ordering Without Locks Across `await`:** `IncognitoSessionRegistry._lock` is never held across SQLite, `DbWorker`, network I/O, or async awaits. `activate_incognito_session_async()` marks activation pending (blocking new Normal admissions), awaits drain of active leases outside `_lock` within a bounded timeout (rolling back pending state cleanly on timeout/cancellation), linearizes `generation++` + `mode="incognito"` under `_lock`, and signals active Normal requests outside `_lock`.
- **In-Transaction Validation & Corrupt Policy Fail-Closed:** `DbWorker` verifies `assert_persistent_lease_valid(lease)` inside `execute` / `BEGIN IMMEDIATE` before reading or writing `user_settings`. Any corrupt JSON, non-object value, wrong field type, or unknown policy key raises `MemoryPolicyUnavailableError` (`503 MEMORY_POLICY_UNAVAILABLE`) without mutating or resetting the DB row.
- **Shutdown Integration:** Settings handlers register on `ActiveOperationTracker` so `/api/v1/system/shutdown` drains active settings transactions before closing `DbWorker`. Concurrent Incognito activation and shutdown resolves deterministically with shutdown winning and zero leaked leases.

### 7.4 Error Envelopes & Security Limitations
- **Error Responses:** `401` missing/invalid Bearer; `403` non-loopback `Host`, `SESSION_OR_INCOGNITO_REJECTED`, `INCOGNITO_ACTIVE` (`GET`), `INCOGNITO_PERSISTENCE_DENIED` (`PATCH`); `422 INVALID_SETTINGS_UPDATE`; `503 MEMORY_POLICY_UNAVAILABLE`, `503 SERVICE_SHUTTING_DOWN`, `503 INCOGNITO_ACTIVATION_TIMEOUT`, `503 STORAGE_ERROR`.
- **Security Limitations:** Previously committed settings updates before Incognito activation wins cannot be retroactively rolled back; local plaintext SQLite confidentiality limitations (`ADR-P6-02`) remain unchanged.

---

## 8. Stage 6.4.4 Citation Delivery, Universal Terminal Lifecycle & Extraction Safety

### 8.1 Sanitized Citation Contract (`apps/backend/app/ai/schemas.py`, `apps/backend/app/memory/retriever.py`)
- **Wire Parity Across SSE & `/chat`:** Streaming `POST /api/v1/chat/stream` emits at most one `citations` SSE event strictly between the final `delta` and `complete`; synchronous `POST /api/v1/chat` populates the identical `attribution_mode` and `citations` fields on `ChatGenerationResponse`.
- **Strict Non-Leakage (`StreamCitationItem`, `extra="forbid"`):** Exposes only `schema_version=1`, opaque request-scoped `citation_id` (`cit_<idx>_<random>`), `order_index` (`0..4`), canonical `category`, static safe `label` (`CATEGORY_DISPLAY_LABELS`), `updated_at`, and `pinned`, alongside `attribution_mode="context_provided"`. Never exposes SQLite `memory_id`, memory text, snippets, scores, sensitivity tags, filesystem paths, HMAC seals, or credentials.
- **Suppression Rules:** Emits zero `citations` SSE frames (and `[]` / `None` on `/chat`) whenever `use_memory=false`, `memory_enabled=false`, Incognito is active, no eligible `normal` items are packed, or the response is empty, errored, or cancelled.

### 8.2 Universal `terminal_deliver` Linearization & Bounded PK Freshness (`incognito.py`, `repository.py`, `chat.py`)
- **Bounded Freshness Revalidation:** When candidate citations exist, `StorageRepository.revalidate_citations()` queries at most 5 primary-key rows on `DbWorker` while holding a `terminal_deliver` lease, re-verifying `status='active'`, `sensitivity='normal'`, unexpired UTC window, and unchanged `category` and `updated_at`.
- **Universal Lease & Irrevocable Commit:** Every chat completion (with or without citations) acquires a short-lived `terminal_deliver` lease and linearizes through `IncognitoSessionRegistry.commit_terminal_delivery()`. Before commit, `/chat/{request_id}/cancel` (`try_cancel_request`), Incognito activation, or shutdown aborts delivery cleanly with zero citations and zero persistence; after commit, the bounded SSE/JSON handoff completes while Incognito and settings writes drain deterministically before entering force, and every exit path releases the lease in `finally`.

### 8.3 Policy-Version Invalidation & Unified Memory Mutation Barrier
- **Monotonic Policy & Mutation Versions:** `IncognitoSessionRegistry` seals `policy_version` and `mutation_version` into `SessionModeSnapshot`. Pre-dispatch policy changes suppress `memory_context` before `provider.generate()`/`stream()` starts; mid-generation policy changes allow the active response to complete safely (unless cancelled or switched to Incognito) while suppressing citations, post-turn extraction, proposals, auto-save, and `last_recalled_at` updates (`touch_last_recalled_at` re-checks policy & mode inside `BEGIN IMMEDIATE`).
- **Unified Memory Mutation Gate:** All `memory_items` mutations (`insert_memory`, `update_memory_fields`, `delete_memory`, `clear_all_data_internal`) coordinate around active citation/extraction commit leases via `acquire_memory_mutation_gate_async` and advance `mutation_version` (`invalidating_mutation_version` on updates/deletes/clears) inside `BEGIN IMMEDIATE`.

### 8.4 Background Extraction Safety (`extractor.py`) & Desktop Guard (`MainChatBridge`)
- **Two-Phase Background Extraction:** Chat completion synchronously registers an `ExtractionAdmission` before releasing `terminal_deliver` (without holding a blocking lease during slow Gemini calls), then acquires a serialized `extraction_commit` lease (`acquire_extraction_commit_lease_async`) only after Gemini returns and strictly before provenance checks, duplicate detection (`>200` row unrestricted `find_duplicate_memory_in_conn` + RAM pending check), proposal insertion, or auto-save (`get_retention_policy_strict`).
- **Safeguard 6B Stale Proposal Rejection:** `PendingProposalStore` binds `origin_policy_version`, `origin_invalidating_mutation_version`, and `origin_generation` onto each volatile proposal slot; `approve_proposal()` fails closed (`409 STALE_PROPOSAL`) whenever origin metadata is missing or superseded by policy, destructive mutation, or provenance removal.
- **Desktop Boundary:** `MainChatBridge` decodes chunks with `StringDecoder('utf8')`, enforces a strict `65,536` UTF-8 byte frame buffer cap, validates citation DTOs against an exact allowlist (rejecting `memory_id`, snippets, duplicates, mismatched `request_id`, or `delta` after `citations`), and stops frame dispatch immediately after terminal or cancel states. `BackendSaarthiChatService` and `useChatStore` attach citations exclusively on clean non-aborted completion and strip them on abort, cancel, or stream interruption. No Stage 6.4.5 UI components are rendered.

### 8.5 Cross-Script Devanagari-English Phonetic Normalization & Retrieval Methodology (`normalizer.py`, `retriever.py`)
- **Zero-Migration Hybrid FTS5 + Phonetic Verification:** `devanagari_to_roman()` normalizes precomposed/decomposed nukta consonants, loanword vowels (`ऑ`/`ऍ`/`ॉ`/`ॅ`), conjuncts, and nasal labial assimilation; `phonetic_skeletons()` generates compact consonant-class index keys (`phx*`, `>= 3` consonant slots, without underscore splitting in `fts_safety.py`) indexed alongside bilingual keywords in `keywords_normalized`, supplemented by deterministic Indic-to-English orthographic rewrite variants (`devanagari_roman_variants()`) and two-pass balanced FTS5 query expansion (`<= 16` terms).
- **Precision & Near-Match Collision Guard:** Only candidates returned by bounded FTS5 (`<= 40`) / pinned (`<= 10`) queries run `_phonetic_match_weight()`, verifying normalized orthographic similarity (`>= 0.48`) and suppressing front-vs-rounded stressed vowel traps (`proton` vs `protein`, `packet` vs `pocket`, `dairy` vs `diary`) while preserving `< 50 ms` retrieval P95 up to 50,000 rows (`@functools.lru_cache` + precomputed `phx*` fast path).
- **Stratified Evaluation Separation:** Historical `v2_dv_01` and `v2_dv_02` remain regression fixtures inside `eval_v2`; unseen generalization is evaluated independently on separated `xs_dev` and `xs_holdout` corpora reporting English, Hinglish, native-mapped Devanagari, cross-script Devanagari loanwords, small-talk/unrelated, adversarial near-matches, and security traps as separate partitions without concealing partition failures inside aggregates.

### 8.6 Legacy SQLite Keyword Re-Indexing & FTS5 Verification (`reindex.py`, `repository.py`, `incognito.py`)
- **Normalizer Versioning (`KEYWORD_NORMALIZER_VERSION = 2`):** Every upgrade changes `KEYWORD_NORMALIZER_VERSION` cleanly without schema migrations. Legacy checkpoints missing or carrying an older version re-scan cleanly on Normal startup.
- **Full Corpus Coverage & Column Invariance:** `MemoryReindexCoordinator` scans all rows of `memory_items` (`WHERE id > ? ORDER BY id ASC LIMIT 12`) across every status and sensitivity without filtering. Each atomic `BEGIN IMMEDIATE` transaction updates **only** `keywords_normalized` (syncing `memory_fts` via `trg_memory_au`) while preserving IDs, content, entities, categories, sensitivity, status, pinned flags, expiration, provenance, and timestamps (`updated_at` untouched).
- **Checkpoint Format & Isolation:** Persisted atomically in `user_settings` under internal key `memory_keyword_reindex_state` (`ReindexCheckpointState`, `extra="forbid"`). Settings APIs (`GET/PATCH /api/v1/memories/settings`) never expose or overwrite this key; corrupted JSON resets safely to a fresh `cursor_id=""` full scan.
- **Incognito & Shutdown Coordination:** Each batch acquires a sealed `PersistentOperationLease` (`operation_type="memory_reindex"`) and registers with `ActiveOperationTracker` + `IncognitoSessionRegistry`. Incognito activation blocks new batches immediately and drains any active batch lease before switching modes; `DELETE /api/v1/incognito-sessions/{id}` resumes incomplete scans cleanly (`not reindexer.is_completed_for_current_version()`). Bounded shutdown (`asyncio.wait`) cancels and drains before `DbWorker.close()`.
- **FTS5 Integrity Verification & Repair:** Per-batch checks verify `memory_fts_docsize` presence and live `memory_fts` keyword probes (`~1.6 ms` for 50k rows); completion runs `VALUES('integrity-check')` plus bidirectional `memory_items <-> memory_fts_docsize` parity checks (never rebuilding healthy startups). Desync or corruption triggers idempotent `VALUES('rebuild')` inside `BEGIN IMMEDIATE`.
- **Empirical Pacing (`batch_size = 12`, `20 ms` / `50 ms` queue backoff):** Selected over `batch_size = 25/50/100/200/500` so concurrent interactive retrieval P95 remains `< 50 ms` across all tested scales (`16.08 ms` at 1k, `35.61 ms` at 10k, `44.37 ms` at 50k) with non-blocking startup (`< 2 ms` FastAPI lifespan readiness, `0` background tasks on empty DBs). SQLite WAL grows modestly (`<= 5.6 MB` peak) during background writes and reclaims cleanly to `0 B` on truncate checkpoint.
