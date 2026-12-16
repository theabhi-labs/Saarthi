# ADR-004: Long-Term Memory Strategy (SQLite + FTS5 & Deferred Vector Search)

| Metadata | Value |
| :--- | :--- |
| **ADR ID** | `ADR-004` |
| **Status** | Proposed (Accepted for Phase 1 Baseline) |
| **Date** | 2026-12-16 |
| **Impacted Requirements** | `FR-020`–`FR-025`, `FR-051`, `NFR-001`, `NFR-005`, `NFR-015` |

---

## 1. Context
JARVIS needs configurable, inspectable, local-first long-term memory that works offline (`FR-051`), respects an 8 GB RAM baseline (`NFR-001`), and supports Hindi, English, and Hinglish conversations (`FR-001`). A key challenge is that pure lexical search can struggle with Hinglish spelling variants (e.g., `"kal"` vs `"tomorrow"`, `"paise"` vs `"budget"`, `"likho"` vs `"write"`) and cross-script queries (Devanagari vs Romanized Hindi).

## 2. Considered Options

### Option A: SQLite + FTS5 Only (Raw Keywords)
- **Pros:** Zero extra RAM, ACID, < 10 ms queries, offline.
- **Cons:** Poor recall when user stores a memory in English (*"I prefer concise summaries"*) and asks in Hinglish (*"mujhe short mein batao"*), or vice versa.

### Option B: Immediate Local Vector DB (Chroma/FAISS + Local Embedding Model)
- **Pros:** Semantic similarity across phrasings.
- **Cons:** Local multilingual embedding models (e.g., `multilingual-e5` / `bge-m3`) consume **400 MB–1.5 GB RAM** plus heavy CPU load and large disk downloads on an 8 GB Windows laptop; adds vector-index sync bugs alongside SQLite.

### Option C: SQLite + FTS5 + Hinglish/Canonical Keyword Enrichment (MVP), with Triggered Vector Evaluation (Phase 8 Eval -> v1.1+)
- **Design:**
  1. Store all memories in SQLite (`memory_items`) indexed by an `FTS5` virtual table (`memory_fts`) with `unicode61` tokenizer + `BM25` ranking + recency/pin weighting.
  2. When capturing a memory (`Ask Before Saving` or `Auto-Save`), the LLM extraction step generates:
     - Canonical English/Hinglish `summary_text`
     - Normalized `tags` / bilingual `keywords` (e.g., storing both `"budget"` and `"kharcha/paise"`, or `"meeting"` + `"kal"`)
     - Explicit `category` (`preference`, `fact`, `workflow`, `alias`)
  3. At query time, apply lightweight deterministic Hinglish normalization (common spelling variants like `mei/mein`, `karo/kr`, basic synonym/alias lookup) + FTS5 `OR`/prefix query + pinned preferences always injected in small bounded budget.
  4. Define explicit **Phase 8 Vector Evaluation Triggers (`FR-025`, P2 for `v1.1+`)**: evaluate adding `sqlite-vec` or cloud-generated cached embeddings during Phase 8 **only if** Hinglish recall benchmark accuracy falls below `80%` on real multi-session tests AND memory footprint stays within `+80 MB` RAM (or uses optional cloud embeddings when online).

## 3. Decision
**Accept Option C (SQLite + FTS5 + Bilingual Tagging/Normalization for MVP; Triggered Hybrid Vector Evaluation Later).**

## 4. Consequences
- **Positive:** Virtually zero idle RAM overhead, 100% offline recall, transparent single-file storage (`jarvis.db`), immediate edit/delete consistency (`FR-023`), no extra vector daemon.
- **Negative / Risk:** Relies on good bilingual keyword generation at memory-write time and deterministic normalization rules; mitigated by always keeping pinned user preferences in context and benchmarking Hinglish recall in Phase 5/8.
