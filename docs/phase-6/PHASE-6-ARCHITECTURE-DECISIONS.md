# Phase 6 Architecture Decisions — Memory & Personalization Engine

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-ADR` |
| **Phase / Stage** | Phase 6 — Memory & Personalization Engine (Stage 2 Architecture & ADRs) |
| **Version** | `1.0.0-stage2-proposal` |
| **Status** | Proposed for Owner Review (**No Code Implemented Yet**) |
| **Aligned With** | `DOC-03`, `DOC-06`, `DOC-07`, `DOC-08`, `DOC-10`, `ADR-002`, `ADR-003`, `ADR-004` |

---

## 1. Architectural Synthesis: Logical Memory Model in One Store

All four cognitive memory categories required for Saarthi (**Working**, **Long-Term**, **Episodic**, and **Semantic Retrieval**) are modeled cleanly as **logical layers over one SQLite 3 WAL + FTS5 database** (`%LOCALAPPDATA%\Saarthi\data\saarthi.db` / `userData\data\saarthi.db`) plus volatile in-memory state — **not** four separate databases:

| Cognitive Category | Storage & Lifetime Representation | Key Guarantees |
| :--- | :--- | :--- |
| **Working Memory** | Ephemeral RAM per turn + sliding history window (`build_bounded_context`), transient voice review drafts, active retrieved memory subset (`<= 1,000` tokens), and in-memory Incognito maps | Bounded token/turn caps; automatic expiration; zero unneeded DB writes for ephemeral turn state |
| **Long-Term Memory** | `memory_items` rows (`category IN ('preference', 'fact', 'workflow', 'alias')`, `is_pinned`, `confidence`, `status`) | Consent-gated persistence (`Ask Before Saving` default); explicit edit/pin/delete |
| **Episodic Memory** | `conversations` + `messages` (retained per consent & retention policy) + `memory_items.source_conversation_id` + `last_recalled_at` | Preserves provenance & decisions; supports search, archive, hard/cascade delete |
| **Semantic Retrieval** | `memory_fts` (`FTS5`, `unicode61 remove_diacritics 2`) + write-time bilingual `keywords_normalized` + deterministic Hinglish/English query normalization + metadata/BM25 hybrid scorer | Sub-50 ms P95 offline lookup across 10k rows; untrusted-data framing to Gemini |

---

## 2. Architecture Decision Records (`ADR-P6-01` to `ADR-P6-05`)

> [!IMPORTANT]
> Every ADR below addresses one of the open questions (`P6-OQ-01`–`P6-OQ-05`) from Stage 1 and **requires explicit Owner Sign-Off** before Stage 3 implementation begins.

---

### `ADR-P6-01` (`P6-OQ-01`): SQLite Access Strategy — Serialized Dedicated DB Worker (`sqlite3`) vs `aiosqlite`

- **Status:** Proposed (`PENDING OWNER APPROVAL`)

#### Context
FastAPI + Uvicorn runs an `asyncio` event loop handling concurrent SSE chat streams (`AIProvider`), PyWinRT TTS synthesis, Gemini STT calls, health checks, and authenticated shutdown. Python 3.12 stdlib `sqlite3` (verified `SQLite 3.45.3` with `FTS5` enabled) enforces strict thread affinity (`check_same_thread=True` by default) and is synchronous C-level I/O. Arbitrary `asyncio.to_thread` dispatch across arbitrary threadpool threads causes `ProgrammingError` or silent corruption if connections cross threads.

#### Options Considered
1. **Option A (Selected Recommendation): Python stdlib `sqlite3` owned by a Dedicated Single-Thread Serialized DB Worker (`DbWorker`)**
   - One dedicated daemon worker thread (`Thread(name="saarthi-db-worker")`) owns the **sole write/read `sqlite3.Connection`** (opened inside that worker thread with `check_same_thread=True`), processing typed commands from an internal `queue.Queue` and resolving `asyncio.Future` objects on the caller's loop (`loop.call_soon_threadsafe`), optionally paired with short read-only `WAL` connection pooling only if ever benchmark-needed (unnecessary for <50 ms P95 single-user desktop load).
2. **Option B (Rejected): `aiosqlite` (MIT License)**
   - Wraps `sqlite3` with an internal background thread + queue (`pip` extra package).
3. **Option C (Rejected): Raw `sqlite3` (`check_same_thread=False`) + `asyncio.to_thread` with external lock**
   - Error-prone across concurrent tasks; risks sqlite3 statement state races and leaked transactions.

#### Evaluation Criteria
| Criterion | Option A (`sqlite3` + Dedicated `DbWorker`) | Option B (`aiosqlite`) | Option C (`to_thread` + `check_same_thread=False`) |
| :--- | :--- | :--- | :--- |
| **Thread Safety** | Guaranteed (`1` owner thread; `check_same_thread=True`) | Guaranteed (`1` internal thread per connection) | Fragile; relies on every caller holding lock cleanly |
| **Connection Lifecycle** | Explicit deterministic `open()`, `migrate()`, `checkpoint()`, `close()` in owner thread | Async context manager (`async with`); hidden thread teardown bugs during abrupt shutdown if tasks cancel | Unbounded worker pool affinity risk |
| **Transaction Safety** | Explicit `with conn:` / `BEGIN IMMEDIATE` serialized FIFO inside single worker | Async serialized queue; nested caller await yields risk interleaved writes | High race risk under concurrent extraction + chat |
| **Concurrency / Event Loop** | Non-blocking `await worker.execute(...)` keeps FastAPI SSE/voice loop unblocked; WAL allows concurrent reads if needed later | Non-blocking `await` | Blocks threadpool threads under load |
| **Shutdown Behavior** | Sentinel flush executes `PRAGMA wal_checkpoint(TRUNCATE)` -> `conn.close()` -> `thread.join(timeout=2.0)` synchronously inside `/system/shutdown` | Must ensure all pending coroutines await `await db.close()` cleanly | Possible `OperationalError` on mid-flight thread shutdown |
| **Dependencies & Packaging** | **0 new dependencies** (Python 3.12 stdlib, PSF License, 0 PyInstaller hidden-import surprises) | Adds `aiosqlite` + `typing_extensions` transitive updates to `requirements.lock` & CI license audits | 0 deps |
| **Testability** | Deterministic in-memory (`:memory:`) or `tmp_path` SQLite unit tests with synchronous/async adapters | Async fixtures (`anyio`/`pytest-asyncio`) required everywhere | Flaky under concurrent async tests |

#### Selected Option & Reasons
**Select Option A (`sqlite3` + Dedicated Single-Thread Serialized `DbWorker`).** It achieves the exact single-writer safety model of `aiosqlite` with zero external dependency bloat, deterministic shutdown WAL checkpointing (`NFR-023`), exact control over `BEGIN IMMEDIATE` transactions, and `0 MB` extra wheel footprint.

#### Consequences & Risks
- **Consequence:** Every DB query goes through typed repository methods dispatched to `DbWorker`; raw `sqlite3` calls outside `app/storage/` are prohibited by architecture tests.
- **Risk:** A slow query inside `DbWorker` queues behind it any simultaneous DB operation -> **Mitigation:** FTS5 + B-tree indexes keep queries `< 10–50 ms`; `DbWorker` enforces per-query elapsed timing logs and bounded queue timeout; heavy LLM extraction calls run *outside* `DbWorker` on the `asyncio` loop and only enqueue tiny write transactions after Gemini responds.
- **Rejected Alternative Rationale:** `aiosqlite` adds unnecessary dependency surface for functionality we control more cleanly in ~120 lines of `DbWorker`; Option C violates SQLite thread-safety discipline.

---

### `ADR-P6-02` (`P6-OQ-02`): Encryption at Rest — Plain SQLite WAL vs SQLCipher vs DPAPI

- **Status:** Proposed (`PENDING OWNER APPROVAL`)

#### Context
Saarthi stores persisted conversations, messages, and long-term user memories locally on the user's Windows 10/11 profile (`%LOCALAPPDATA%\Saarthi\data\saarthi.db`). Phase 1 `DOC-06` and `DOC-08` prohibit storing API keys, OAuth tokens, or passwords in SQLite (`NFR-012`), reserving Windows DPAPI strictly for secrets vaulting (`COMP-SEC-VAULT`). We must evaluate whether to encrypt SQLite pages in Phase 6.

#### Technical Verification & Important Distinctions
1. **DPAPI Key Wrapping != Database Encryption:** Protecting a symmetric key using Windows DPAPI (`CryptProtectData`, `CurrentUser`) does nothing unless the database engine itself encrypts pages on disk (`SQLCipher` / `SEE`). Plain SQLite files remain 100% readable cleartext on disk even if metadata keys use DPAPI.
2. **Same-User Malware Threat Model:** Under Windows `CurrentUser` scope, any malicious process running under the user's own Windows session can either read unencrypted files in `%LOCALAPPDATA%` OR call `CryptUnprotectData` / inspect Electron/Python process memory to recover the DPAPI-protected SQLCipher passphrase. Neither SQLCipher+DPAPI nor plain SQLite defends against same-user malware.
3. **Windows Python 3.12 Wheel & Packaging Verification:**
   - Legacy `pysqlcipher3` is unmaintained on PyPI and fails compiling on Python 3.12 Windows without manual OpenSSL + MSVC C build setup.
   - `sqlcipher3` (>= 0.6.2) / community fork `sqlcipher3-wheels` (zlib/libpng license) bundle statically linked SQLCipher + OpenSSL C extensions inside `cp312-win_amd64` wheels. However:
     - Relying on community-compiled binary crypto wheels introduces third-party native DLL supply-chain trust risk and PyInstaller OpenSSL/DLL bundling edge cases (`ImportError: DLL load failed`).
     - Encrypting WAL pages (`cipher_page_size`, OpenSSL EVP) disables inspection/repair via standard Windows SQLite tools, breaks standard `.db` backup readability without matching `SQLCipher 4` KDF/pragma parameters, adds per-page AES-CBC/HMAC CPU/RAM overhead (~5–15% query latency + KDF delay on startup), and causes **irrecoverable total data loss** if the Windows user's DPAPI master key corrupts or user moves profiles without a recovery passphrase.

#### Options Considered
1. **Option A (Selected Recommendation): Plain SQLite 3 WAL + Strict Secret-Exclusion Filter + Windows OS Protections & Honest Threat Disclosure**
   - Store `saarthi.db` unencrypted in `%LOCALAPPDATA%\Saarthi\data\` protected by Windows per-user NTFS ACLs (and Windows Device Encryption / BitLocker at OS volume level), enforce strict zero-secrets filtering (`P6-SEC-02`) before persistence, exclude Incognito completely from disk, and explicitly disclose in UI & docs that local database files are **not encrypted at rest**.
2. **Option B (Rejected for Phase 6): SQLCipher (`sqlcipher3-wheels`) + Windows DPAPI-Wrapped Local Passphrase**
   - Encrypts SQLite + WAL pages on disk against offline disk theft without Windows BitLocker, using a randomly generated 256-bit DB key wrapped via DPAPI `CurrentUser`.
3. **Option C (Rejected): Column/Field-Level App Encryption in Python**
   - Breaks SQLite `FTS5` full-text indexing completely (cannot tokenize/BM25-rank encrypted ciphertext without leaking plaintext n-grams into index tables).

#### Selected Option & Reasons
**Select Option A (Plain SQLite 3 WAL with Secret Exclusion, NTFS Isolation & Explicit Unencrypted Disclosure).**
- **Reasons:** (1) Keeps `0` third-party C/OpenSSL wheel risks in PyInstaller `--onedir`; (2) avoids catastrophic DPAPI profile reset lockouts (if DPAPI fails after Windows account rebuild/repair, SQLCipher renders all memories permanently unreadable); (3) preserves native `FTS5` performance and SQLite corruption recovery (`PRAGMA integrity_check` / `.recover`); (4) honors Windows security boundaries honestly without security theater against same-user malware.
- **Future Re-Evaluation Path:** If commercial enterprise compliance later mandates file-level DB encryption independent of BitLocker (e.g., Phase 10+ Enterprise tier), Option B with a user-escrowed recovery key + verified `sqlcipher3` build from official OpenSSL source can replace `DbWorker` behind `app/storage/db.py` cleanly via migration.

#### Unresolved Threat-Model Limitations (Documented Explicitly)
- `saarthi.db`, `.db-wal`, and `.db-shm` files are readable plaintext on disk to any process running as the same Windows user (or local Administrator) and on an unencrypted OS drive if physical disk is removed offline without BitLocker/Device Encryption.
- Mitigated (not eliminated) by: never writing API keys, passwords, Bearer tokens, OTPs, or credentials to SQLite (`P6-SEC-02`), strict sandboxed Renderer isolation (`NFR-010`), and instant user wipe/Incognito controls.

---

### `ADR-P6-03` (`P6-OQ-03`): Memory Extraction Strategy — Decoupled Post-Turn Structured Extraction vs Inline / Batched

- **Status:** Proposed (`PENDING OWNER APPROVAL`)

#### Options Considered
1. **Option A (Selected Recommendation): Separate Non-Blocking Post-Turn Structured Gemini Extraction**
   - Normal chat turn streams SSE to the user immediately via `GeminiProvider.stream()` with **zero added latency**.
   - After turn completion (strictly skipped if `incognito == True`, if capture mode == `Manual Only`, or if turn fails deterministic triviality pre-filter such as `< 12` chars / greeting-only), an independent background task calls `AIProvider` / Gemini `generate_content` with strict Pydantic structured JSON schema (`MemoryCandidateList`), secret-filters candidates, deduplicates against existing memories, and either emits `memory_proposed` (in `Ask Before Saving` mode) or writes low-sensitivity `preference` (in `Auto-Save Preferences` mode).
2. **Option B (Rejected): Piggyback JSON Extraction Inside Chat Response**
   - Embeds `<memory_extract>` XML/JSON blocks at end of user-visible chat stream.
3. **Option C (Rejected): Periodic Idle / Shutdown Batch Extraction**
   - Delays user confirmation UI until long after context passed, risks losing proposals if user closes app immediately, and spikes background CPU/API calls unpredictably.

#### Evaluation Summary
- **API Cost & Privacy:** Skips unnecessary Gemini extraction calls for short greetings/questions via local pre-filter (`~40–60%` fewer extraction calls); respects `Manual Only` with `0` extra API calls.
- **Reliability & Failure Isolation:** If Gemini extraction returns 429/503 or malformed JSON, normal chat completes unaffected; extraction retries at most once with exponential backoff or degrades silently without disturbing chat UX (`best-effort, fail-safe`).
- **Duplicate Prevention:** Before proposing/auto-saving, extraction normalizes content & checks existing `memory_items` via FTS5/similarity overlap (`>= 0.85` normalized token Jaccard) so identical facts aren't re-proposed repeatedly.
- **Approval Policy Alignment:** Never stores arbitrary conversation transcripts inside `memory_items`; extracts distilled durable facts/preferences strictly governed by `Ask Before Saving` (default), `Auto-Save Preferences`, or `Manual Only`.

#### Selected Option & Consequences
**Select Option A (Decoupled Post-Turn Structured Extraction).** Requires adding structured extraction capability behind `AIProvider` (with deterministic heuristic extractor inside `MockAIProvider` for offline CI tests).

---

### `ADR-P6-04` (`P6-OQ-04`): Persistence Strategy — Persisted Conversations + Long-Term Memory vs Memory Only

- **Status:** Proposed (`PENDING OWNER APPROVAL`)

#### Options Considered
1. **Option A (Selected Recommendation): Unified Persistence of `conversations` + `messages` + `memory_items` with Independent Retention & Consent Policies**
   - Persists conversation threads (`conversations`, `messages`) AND distilled long-term memories (`memory_items`, `memory_fts`) inside the same SQLite database, **controlled by separate independent toggles and retention windows** in Settings (`saveConversationHistory`, `conversationRetentionDays` vs `memoryCaptureMode`, `memoryRetentionDays`).
   - Users can store extracted long-term preferences while keeping conversation history disabled/ephemeral (or 30-day auto-purged), or vice versa!
2. **Option B (Rejected): Persist `memory_items` Only (Keep Chat Ephemeral)**
   - Fails `FR-004` (P0 MVP), breaks `Conversations Archive` UI sidebar tab (`App.tsx`), removes episodic context (`UC-03`), and strands `source_conversation_id` provenance links.
3. **Option C (Rejected): Coupled Single All-or-Nothing Retention**
   - Violates principle of least retention: saving `"prefers Hindi"` would force keeping years of chat transcripts.

#### Selected Option & Distinctions
**Select Option A.** Explicitly separates:
1. **Temporary Working Context:** Ephemeral prompt sliding window + voice transcript review + active Incognito RAM state (never implicitly persisted).
2. **Conversation History (`conversations` + `messages`):** Episodic record controlled by explicit `save_conversations` / `retention_days` setting; deletable/archivable independently. Deleting a conversation `ON DELETE CASCADE` deletes its `messages` and sets `memory_items.source_conversation_id = NULL` *(preserving explicit user-confirmed long-term preferences/facts unless the user requests *"Delete thread AND its extracted memories"* via an explicit checkbox option in the UI confirm dialog!)*.
3. **Extracted Long-Term Memory (`memory_items` + `memory_fts`):** Distilled facts/preferences/workflows/aliases controlled by `memoryCaptureMode` (`Ask Before Saving` default / `Auto-Save Preferences` / `Manual Only`), editable and deletable independently.

---

### `ADR-P6-05` (`P6-OQ-05`): Incognito Session Scope & Backend Enforcement

- **Status:** Proposed (`PENDING OWNER APPROVAL`)

#### Context
`FR-005` (`DOC-03`) defines Incognito Mode as purely in-memory (`DOC-06` Section 1.2). Because Stage 1 `P6-OQ-05` surfaced adding Incognito immediately alongside Phase 6 persistence so privacy-conscious users always have zero-disk-trace sessions, Stage 2 defines strict architectural enforcement.

#### Options Considered
1. **Option A (Selected Recommendation): First-Class Backend-Enforced Incognito Mode in Phase 6 (`X-Incognito` / explicit typed session lifecycle)**
   - Renderer initiates an explicit Incognito session (`conversations.startIncognito()`), receiving an opaque `incog_<uuid>` session ID stored solely inside an in-memory Python `IncognitoSessionStore` (`dict[str, IncognitoSession]`) and reflected in UI chrome (`Incognito Mode Active`).
   - Backend chat handler checks `is_incognito = (session_id.startswith("incog_") or payload.incognito is True)` inside Python **before** any DB or memory hook executes:
     - **0 reads** from `memory_items` / `memory_fts` (no saved preferences or facts retrieved or injected into Gemini context).
     - **0 writes** to `conversations`, `messages`, or `memory_items`.
     - **0 post-turn extraction** tasks spawned and **0 `memory_proposed`** SSE events emitted.
     - On `endIncognito()` or sidecar shutdown, `IncognitoSessionStore.pop(session_id)` clears the volatile message list in RAM cleanly.
     - Normal non-incognito conversations reject `incog_*` IDs and vice versa (strict partition preventing accidental cross-leakage).
2. **Option B (Rejected): Renderer-Only Ephemeral Toggle Without Backend Session Partition**
   - Unacceptable: fails if Renderer reloads/crashes or sends mismatched flags; security boundary requires FastAPI enforcement.

#### Selected Option & Consequences
**Select Option A.** Guarantees defense-in-depth privacy: Incognito behaves identically to a clean slate in RAM with zero SQLite side-effects, testable by asserting zero DB row counts and zero `memory_fts` queries in Pytest.

---

## 3. Decisions Requiring Owner Sign-Off

| ID | Summary of Recommended Decision | Approval Needed Before Stage 3 |
| :--- | :--- | :--- |
| **`ADR-P6-01`** | Stdlib `sqlite3` (`3.45.3` + `FTS5`) via dedicated single-thread `DbWorker` (`0` new dependencies) | Confirm `Option A` vs `aiosqlite` |
| **`ADR-P6-02`** | Plain SQLite 3 WAL + strict zero-secrets exclusion filter + OS ACLs + explicit unencrypted threat disclosure (defer SQLCipher until enterprise/Phase 10+ if ever required) | Confirm `Option A` vs adding `sqlcipher3-wheels` |
| **`ADR-P6-03`** | Separate non-blocking post-turn Gemini structured extraction (`Ask Before Saving` default + `Auto-Save Preferences` + `Manual Only`) | Confirm `Option A` |
| **`ADR-P6-04`** | Unified SQLite store for `conversations` + `messages` + `memory_items` with separate independent consent & retention controls | Confirm `Option A` |
| **`ADR-P6-05`** | Backend-enforced zero-disk/zero-memory Incognito sessions included in Phase 6 | Confirm `Option A` |
