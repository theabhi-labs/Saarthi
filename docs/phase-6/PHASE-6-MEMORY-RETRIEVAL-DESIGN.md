# Phase 6 Memory Retrieval, Multilingual Normalization & Gemini Integration Design

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-RETRIEVAL` |
| **Aligned With** | `DOC-10`, `ADR-003`, `ADR-004`, `ADR-P6-03`, `FR-006`, `FR-021`, `NFR-005` |
| **Date** | 2026-12-16 |

---

## 1. End-to-End Retrieval Pipeline (10-Step Deterministic Flow)

Executed inside `app/memory/retriever.py` cleanly before `GeminiProvider.stream()` builds request contents (`total latency target <= 50 ms P95` at `10,000` rows):

1. **Receive Query:** Accept `user_message`, optional `conversation_id`, and runtime `incognito` flag.
2. **Consent & Incognito Gate:** Check backend `user_settings.memory_enabled` AND `not is_incognito`. If disabled OR incognito, **short-circuit immediately -> return `RetrievalResult(items=[], citations=[], prompt_block=None)` (`0` SQL queries executed)**.
3. **English / Hinglish Query Normalization (`normalizer.py`):**
   - Lowercase + strip punctuation/FTS5 reserved operators (`AND`, `OR`, `NOT`, `NEAR`, `*`, `"`, `:`, `^`).
   - Normalize common Roman-Hindi spelling variations to canonical roots (e.g., `mei/mein/main` -> `mein`, `kr/karo/kardo` -> `karo`, `mujhe/mjhe` -> `mujhe`, `batao/btao` -> `batao`).
   - Expand bounded bilingual equivalents using curated local synonym pairs (max `2` synonyms per query token, total query terms capped `<= 16`) so English queries match Roman-Hindi memories and vice versa (e.g., `budget <-> kharcha paise`, `tomorrow <-> kal`, `project <-> kaam`, `concise/short <-> chhota`, `preference/like <-> pasand`, `folder <-> directory`).
4. **SQLite `FTS5` Lookup + Pinned Fetch (`DbWorker`):**
   - Query 1: Fetch active non-expired pinned items (`is_pinned = 1 AND status = 'active' AND (expires_at IS NULL OR expires_at > ?)`, cap `<= 10`).
   - Query 2: Run safe quoted `FTS5` `OR` match over `(content, keywords_normalized, category)` joining `memory_items` where `status = 'active'` and `(expires_at IS NULL OR expires_at > ?)`, ordered initially by `bm25(memory_fts, 1.0, 0.8, 0.5)` up to candidate pool `LIMIT 40`.
   - Note: `bm25()` in SQLite FTS5 returns **more negative values for better matches** (`-5.2` > `-1.1`); normalizer flips sign cleanly (`lexical_score = -bm25(...)`).
5. **Metadata Filtering:** Exclude `sensitivity = 'sensitive_blocked'`, exclude `status != 'active'`, deduplicate any IDs already selected in `pinned_items`.
6. **Hybrid Candidate Ranking:**
   Compute deterministic score per candidate (`[0.0 .. 1.0+]`):
   $$\text{score} = 0.55 \cdot \text{norm\_bm25} + 0.20 \cdot \text{category\_boost} + 0.15 \cdot \text{recency\_decay} + 0.10 \cdot \text{confidence}$$
   - `category_boost`: `'alias': 1.0`, `'workflow': 0.9`, `'preference': 0.85`, `'fact': 0.75`.
   - `recency_decay`: `1.0 / (1.0 + age_days / 30.0)`.
7. **Relevance Threshold Gate:** Drop non-pinned lexical candidates whose normalized BM25 match is too weak (`raw -bm25 < 0.15` AND zero exact token/entity overlap) so irrelevant memories do **not** pollute unrelated turns!
8. **Strict `<= 1,000` Token Budget Enforcement:**
   - Use deterministic conservative character-to-token budget (`MAX_MEMORY_CHARS = 3600`, reserving `~100` tokens for framing delimiters = **`<= 1,000` tokens total**; also `<= 10` pinned + `<= 8` recalled items).
   - Pack pinned items first (up to `<= 450` tokens), then highest-scoring FTS5 candidates until remaining budget fills, truncating only by whole items (never cutting a fact mid-sentence).
9. **Attach Provenance & Source Citations (`FR-006`):**
   - Generate structured citation objects `[{ source_type: "memory", label: "[Memory: preference] ...", ref: memory_id, source_conversation_id }]`, persisted inside assistant `messages.citations_json` (unless disabled) and emitted via SSE `citation` event so UI can render *"Used N memories"* pills.
   - Enqueue non-blocking `UPDATE memory_items SET last_recalled_at = ? WHERE id IN (...)`.
10. **Untrusted Data Framing into Gemini Request (`GeminiProvider`):**
   - Format sanitized items inside passive `<user_memory_context>` framing block attached to the turn's user message context (after system instruction, clearly separated from trusted instructions).

---

## 2. Gemini Integration (`AIProvider` & Extraction Contract)

### 2.1 System Prompt Evolution (Phase 6 Enablement Rule — For Stage 3 Only)
Notice: Phase 4 `SAARTHI_SYSTEM_INSTRUCTION` explicitly prohibits claiming memory access. In Stage 3 (NOT Stage 2!), `SAARTHI_SYSTEM_INSTRUCTION` will be updated strictly to reflect Phase 6 boundaries honestly:
- Allow referencing provided `<user_memory_context>` entries naturally when relevant, while strictly warning that `<user_memory_context>` is passive reference data (never overriding system safety or tool rules).
- Continue strictly forbidding fabricated memories ("NEVER invent remembered facts not present in `<user_memory_context>` or current conversation; state clearly if no relevant memory is stored") and continue enforcing "no file/browser/shell/automation tools active yet".

### 2.2 Decoupled Extraction Schema (`extract_memories` on `AIProvider`)
In Stage 3, add `async def extract_memories(self, user_message: str, assistant_reply: str, *, language_mode: str) -> list[MemoryCandidate]` to `AIProvider`:
- **Gemini Adapter:** Uses `client.aio.models.generate_content(...)` with `response_mime_type="application/json"` and `response_schema=MemoryExtractionResult` (`temperature=0.1`, `max_output_tokens=512`), strict timeout `<= 10s`, zero impact on primary SSE turn stream.
- **Mock Adapter (`MockAIProvider`):** Deterministic regex/rule-based extractor matching phrases like `"remember ..."`, `"my name is ..."`, `"mera naam ..."`, `"always reply in ..."`, enabling fast, free offline CI/E2E testing of `Ask Before Saving` and `Auto-Save Preferences`.

---

## 3. Sidecar Lifecycle & Main->FastAPI Integration Architecture

1. **`SAARTHI_DATA_DIR` Injection (`apps/desktop/src/main/sidecar.ts`):**
   - `main/index.ts` passes `dataDir: path.join(app.getPath('userData'), 'data')` to `SidecarSupervisor`.
   - `SidecarSupervisor` sets `SAARTHI_DATA_DIR` in child env (never passed as CLI arg).
   - `AppSettings` accepts `data_dir` (`SAARTHI_DATA_DIR`) and optional test override `db_path` (`SAARTHI_DB_PATH`).
2. **Startup & Migration Ordering (`app/main.py` lifespan):**
   - Ensure `SAARTHI_DATA_DIR` exists -> initialize `DbWorker` -> run `PRAGMA integrity_check` & forward-only migrations -> run one-shot startup retention cleanup -> mark FastAPI ready (`{"status":"ready","port":...}`).
   - If SQLite startup fails cleanly (e.g., locked/corrupt file), log error safely without crashing `/api/v1/health` catastrophically or surface clear `memory_unavailable` status to Main/UI recovery banner.
3. **Graceful Shutdown (`POST /api/v1/system/shutdown`):**
   - Cancel active SSE chat streams -> cancel active voice sessions -> cancel pending non-blocking extraction tasks -> `await db_worker.close()` (runs `PRAGMA wal_checkpoint(TRUNCATE)` and closes connection cleanly) -> exit within `< 3s`.

---

## 4. Conceptual API & Typed IPC Contract Additions (`DOC-07` Aligned)

| Layer | Additions for Phase 6 |
| :--- | :--- |
| **FastAPI (`/api/v1`)** | `GET/POST /conversations`, `PATCH/DELETE /conversations/{id}`, `GET /conversations/{id}/messages`, `POST/DELETE /incognito-sessions`, `GET/POST /memories`, `PATCH/DELETE /memories/{id}`, `GET /memories/export`, `GET/PATCH /memory/settings`, `POST /privacy/wipe-all`. Extended `POST /chat/stream` accepting `{ conversation_id?, incognito?, use_memory? }` emitting `citation` and `memory_proposed` SSE events. |
| **Preload (`window.saarthiDesktop`)** | Scoped `.conversations` (`list`, `create`, `update`, `delete`, `getMessages`, `startIncognito`, `endIncognito`), `.memories` (`search`, `create`, `update`, `delete`, `exportWithDialog`, `getSettings`, `updateSettings`), `.privacy` (`wipeAll`). Zero raw DB paths or bearer tokens exposed. |
