# Saarthi — Phase 6 Stage 1: Open Questions & Decisions Requiring Owner Input

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-OQ` |
| **Date** | 2026-12-16 |
| **Status** | Awaiting Owner Review Before Stage 2 Architecture Approval |

---

## 1. Inherited Phase 1 Open Questions (`OQ-01`–`OQ-04`)

Phase 1 open questions remain `PENDING OWNER APPROVAL` and are **not** altered here. None block Phase 6 local SQLite memory design:
- `OQ-01` (Monetization / BYOK vs SaaS) — local `.env` / Main-mediated credential boundary remains in place.
- `OQ-02` (Playwright Chromium delivery) — Phase 7+ browser automation scope.
- `OQ-03` (2D vs 3D visualizer default) — UI defaults to lightweight 2D SVG orb.
- `OQ-04` (Primary launch audience) — bilingual Hindi/Hinglish/English support stays core.

---

## 2. Phase 6 Architectural Open Questions (`P6-OQ-01` to `P6-OQ-05`)

Owner confirmation is requested before Stage 2 final design & implementation:

### `P6-OQ-01` — Database Driver & Concurrency Model
- **Option A (Recommended): Python stdlib `sqlite3` + short serialized connection worker / `asyncio.to_thread`**
  - *Pros:* Zero new runtime dependencies (`SQLite 3.45.3` + `FTS5` confirmed built-in), zero PyInstaller native DLL risks, `0` license ambiguity (`PSF`), instant startup, tiny RAM delta.
- **Option B: Add `aiosqlite` (MIT License)**
  - *Pros:* Native `async/await` wrapper matching Phase 1 `DEPENDENCY-REGISTER.md` deferred list.
  - *Cons:* Adds a background thread per connection and one external package to lock/audit while still running `sqlite3` under the hood.

### `P6-OQ-02` — Local Database Encryption at Rest vs Plain SQLite WAL
- **Option A (Recommended for MVP / Phase 6): Plain SQLite 3 WAL + strict secret-exclusion filter (`P6-SEC-02`) + honest disclosure**
  - *Rationale:* `DOC-06` and `ADR-004` specify zero secrets stored in SQLite anyway (secrets belong solely in Windows DPAPI/vault). Avoiding custom C-extension SQLCipher keeps PyInstaller builds reliable on Windows and eliminates DPAPI-key-unlock complexity on unattended restarts, while transparently documenting OS same-user limitations.
- **Option B: SQLCipher (`pysqlcipher3` / `sqlcipher3`) with DPAPI-wrapped master key**
  - *Pros:* Protects casual disk inspection / cold image extraction if PC is unlocked? Note: same-user Windows malware can still read DPAPI master key via `CryptUnprotectData`, and SQLCipher C-compilation + GPL/BSD wheel packaging risks increase Windows build fragility.

### `P6-OQ-03` — Structured Memory Extraction Method
- **Option A (Recommended): Single bounded JSON-schema Gemini extraction call (`MockProvider` deterministic rule fallback when `ai_provider=mock`)**
  - *Design:* Uses `Gemini` structured JSON output after turn completion (only when `capture_mode != 'manual_only'`, non-incognito, and message exceeds minimal triviality heuristic like greetings) to extract `{ category, content, keywords_normalized, sensitivity }`, skipping background calls on trivial chitchat to save quota & latency.
- **Option B: Piggyback extraction inside the main chat completion response**
  - *Cons:* Pollutes visible chat latency, couples user-facing conversational tone with rigid JSON parsing, and risks corrupting SSE delta streaming.

### `P6-OQ-04` — Scope of Phase 6 Persistence: Conversations + Long-Term Memory Together vs Memory Only?
- **Option A (Recommended): Include persisted Conversations (`conversations`, `messages`) + Long-Term Memory (`memory_items`, `memory_fts`) together in Phase 6**
  - *Rationale:* Both live in the single `DOC-06` schema (`memory_items.source_conversation_id` FK references `conversations.id`), both sidebar placeholders (`Conversations Archive` and `Memory Inspector`) exist right now in `App.tsx`, and working vs episodic vs long-term memory depends directly on thread persistence.
- **Option B: Defer `conversations`/`messages` persistence and build `memory_items` standalone**
  - *Cons:* Leaves `Conversations Archive` disabled, breaks `source_conversation_id` provenance links, and delays cross-session working memory.

### `P6-OQ-05` — Incognito Mode (`FR-005`) Timing (`P1 v1.0` in `DOC-03` vs Toggle in Phase 6)
- **Option A (Recommended): Include a clean in-memory Incognito chat toggle cleanly in Phase 6** *(since `conversations` table exclusion is trivial once persistence lands)* while deferring automated conflict supersession (`FR-024`) cleanly to `v1.0`/Stage later unless approved now.
- **Option B: Strictly match `DOC-03` priority split** (Phase 6 MVP uses `Manual Only` capture mode + Delete Thread, keeping Incognito `FR-005` in `v1.0` backlog).
