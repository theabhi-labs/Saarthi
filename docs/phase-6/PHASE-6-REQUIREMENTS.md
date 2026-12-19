# Saarthi — Phase 6 Stage 1: Memory & Personalization Requirements

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-REQ` |
| **Linked Blueprint Docs** | `DOC-03` (`FR-004`–`FR-006`, `FR-020`–`FR-025`, `FR-051`, `NFR-005`, `NFR-015`, `NFR-021`), `DOC-06`, `DOC-10`, `ADR-004` |
| **Date** | 2026-12-16 |

---

## 1. Memory Categories & Concrete Functional Scope

Per Stage 1 discovery and `DOC-06` / `DOC-10`, all memory categories do **not** require separate databases. A unified local SQLite + FTS5 schema with explicit table/category boundaries satisfies all four categories cleanly on an 8 GB Windows laptop:

### A. Short-Term / Working Memory
- **Scope:** Active conversation turns (`messages` within the current `conversation_id`, or pure in-memory session storage when Incognito is enabled), bounded context window trimming (`build_bounded_context`), transient voice confirmation drafts, and turn-scoped retrieved memory selection.
- **Expiration & Cleanup:** Sliding context token/turn cap (`max_history_turns = 20`, `max_context_chars = 48000`); in-memory Incognito sessions (`FR-005`) never write to SQLite and wipe cleanly on session end or sidecar shutdown.

### B. Long-Term Memory (`category = 'preference' | 'fact' | 'workflow' | 'alias'`)
- **Scope:**
  - `preference`: Language/script preference, formatting style, concise vs detailed tone, recurring UI/task choices (supports `is_pinned = 1` for bounded always-on injection).
  - `fact`: Durable user background, ongoing projects, recurring dates, preferred tools.
  - `workflow` / `alias`: Stable user instructions, custom shortcuts/aliases for folders, contacts, or recurring steps.
- **Consent & Modes (`FR-022`):**
  1. `Ask Before Saving` (**mandatory default**): AI extraction proposes candidate memory via SSE `memory_proposed` pill -> saved only after explicit user **Save** click.
  2. `Auto-Save Preferences`: Automatically stores low-sensitivity `preference` items with one-click Undo toast; sensitive facts/aliases still prompt.
  3. `Manual Only`: Zero automatic extraction; user adds or saves manually via UI.

### C. Episodic Memory (`conversations`, `messages`, & episodic tags/links)
- **Scope:** Persisted multi-turn conversations (`FR-004`), timestamps, archived state, decisions recorded in threads, project milestones tagged in `memory_items` (with `source_conversation_id` provenance and `last_recalled_at` tracking), and future task outcomes (`tasks` linkage in later Agent phase).
- **Capabilities:** Search conversations & messages, rename, archive, permanently delete threads, show source provenance/citations (`FR-006`).

### D. Semantic Memory (Structured Facts, Entities & Relationships)
- **Scope:** Structured memory extraction produces canonical English/Hinglish summaries, explicit `category`, bilingual `keywords_normalized` (e.g., `"naam name"`, `"kharcha budget"`, `"kal tomorrow"`), `confidence`, and optional structured `entities`/`topic` metadata columns inside `memory_items` (avoiding premature heavyweight graph DBs or vector stores).
- **Multilingual Recall (`FR-021`, `ADR-004`):** Deterministic Hinglish/Roman-Hindi query normalization + FTS5 `unicode61 remove_diacritics 2` + `BM25` ranking + recency/pin weighting.
- **Deferred Extensions:** Automated supersession/conflict detection (`FR-024`, P1) and Phase 8 hybrid vector retrieval gate (`FR-025`, P2, only if recall `< 80%` and RAM delta `<= 80 MB`).

---

## 2. Privacy, Consent & Security Requirements

| ID | Requirement | Design Mandate |
| :--- | :--- | :--- |
| **`P6-SEC-01`** | **Explicit Opt-In Consent & Master Kill Toggle** | Memory persistence starts under explicit Settings/Onboarding disclosure (`NFR-014`); users can disable memory capture (`Manual Only`) or pause recall in Settings > Memory / Privacy without breaking ephemeral chat. |
| **`P6-SEC-02`** | **Default Secret & PII Exclusion Guard** | Backend extraction & manual-save filters reject or redact API keys (`AIza*`, `sk-*`, `AQ.*`), Bearer tokens, raw passwords, OTPs, card numbers, and private keys before insertion (`NFR-012`). |
| **`P6-SEC-03`** | **Full User Inspection, Edit, Delete & Clear-All (`FR-023`, `NFR-015`)** | Memory Inspector UI supports search, filter by category/status, inline edit, pin/unpin, single-item permanent delete (`DELETE` row + FTS5 trigger sync), JSON/Markdown export via Main save dialog, and confirmed 1-click **"Delete All Local Data"** (`DELETE_ALL_LOCAL_DATA` confirmation phrase + SQLite `VACUUM`). |
| **`P6-SEC-04`** | **Retention & Expiration Policies** | Configurable auto-purge retention window (`30`, `90`, `365` days, or `unlimited` for conversations; optional TTL on ephemeral working memories), executing safely on startup/idle without deleting pinned active memories unless wiped. |
| **`P6-SEC-05`** | **Prompt-Injection Isolation for Retrieved Memories** | Retrieved `memory_items` are treated strictly as **untrusted passive user-data context**, wrapped in strict delimiters inside the request context *never* elevated above `SAARTHI_SYSTEM_INSTRUCTION`, stripped of control characters, capped (`<= 1,000` tokens / `<= 10` pinned + `<= 8` recalled), and disallowed from overriding future Policy Engine or tool permissions. |
| **`P6-SEC-06`** | **Backend-Only DB Ownership (Zero Renderer SQL Access)** | All SQLite reads/writes execute strictly inside the Python FastAPI sidecar using parameterized queries (`sqlite3` placeholders `?`). Electron Renderer communicates exclusively via `Renderer -> Preload -> Electron Main -> FastAPI`. |
| **`P6-SEC-07`** | **Honest Threat Model Disclosure (Encryption at Rest)** | Unless an explicit DB encryption mechanism (e.g., SQLCipher) is selected by owner (`P6-OQ-02`), plain SQLite WAL files under `%LOCALAPPDATA%\Saarthi\data\` are **NOT encrypted at rest**; Windows NTFS ACLs protect against other local accounts, and Windows DPAPI (`CurrentUser`) cannot protect against same-user malware. Never claim encrypted SQLite unless implemented. |

---

## 3. Performance Constraints & Measurable Budgets (8 GB Windows Host)

Designed for the verified reference baseline (`Windows 11`, `AMD Ryzen 5 5500U`, `5.85 GB` usable RAM):
- **Zero Mandatory Local AI / Embeddings:** No local embedding model downloads or continuous local vector indexers (`ADR-004` strictly enforced).
- **Idle CPU & Memory:** Synchronous/threaded Python `sqlite3` WAL adds **`<= 5–15 MB` RAM** and **`0%` idle CPU** (no continuous background polling loops; extraction runs once on completed non-trivial turns only when capture mode != `Manual Only`).
- **Query Latency (`NFR-005`):** SQLite `WAL` + `FTS5` lookup across 10,000 rows targeted at **`<= 50 ms` P95**.
- **Clean Shutdown (`NFR-023`):** Explicit `PRAGMA wal_checkpoint(PASSIVE/TRUNCATE)` and DB connection close hooked into FastAPI `/api/v1/system/shutdown` so zero `.db-wal` / `.db-shm` corruption or file-lock orphans occur.
