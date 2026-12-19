# Phase 6 Database Design & Schema Specification (`saarthi.db`)

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P6-DB` |
| **Engine** | Python 3.12 stdlib `sqlite3` (`SQLite 3.45.3`, `WAL` mode, `FTS5` `unicode61`) |
| **Storage Path** | `SAARTHI_DATA_DIR/saarthi.db` (injected by Electron Main as `path.join(app.getPath('userData'), 'data')`) |
| **Related Decisions** | `DOC-06`, `ADR-004`, `ADR-P6-01`, `ADR-P6-02`, `ADR-P6-04`, `ADR-P6-05` |

---

## 1. Alignment & Deltas Relative to Phase 1 `DOC-06`

Phase 1 `DOC-06` designed tables for the entire MVP (`user_settings`, `conversations`, `messages`, `memory_items`, `memory_fts`, plus Phase 7+ Agent/Integration tables `tasks`, `task_steps`, `action_approvals`, `tool_executions`, `permissions`, `audit_logs`, `integrations`).

**Phase 6 Scope Rule:** Migration `0001_initial_memory.sql` creates **only the Phase 6 core tables** (`schema_migrations`, `user_settings`, `conversations`, `messages`, `memory_items`, `memory_fts` + FTS5 triggers & indexes). Agent/tool tables (`tasks`, `action_approvals`, etc.) remain cleanly reserved for Phase 7+ (`0002_agent_and_audit.sql`) so Phase 6 introduces zero dead/unused automation tables.

**Schema Refinements Added in Stage 2 (Preserving `DOC-06` Compatibility):**
1. **Product Branding:** Uses `saarthi.db` inside `SAARTHI_DATA_DIR` rather than legacy `jarvis.db`.
2. **Semantic Metadata & Expiration on `memory_items`:** Adds `entities_json` (JSON array of normalized topic/entity labels), `sensitivity` (`'normal' | 'restricted'`), and optional `expires_at` (ISO-8601 UTC string or `NULL`) so ephemeral/time-bounded facts can expire cleanly without manual cleanup.
3. **Episodic Summary Metadata on `conversations`:** Adds `summary_text` (optional rolling/pinned thread summary) and `deleted_at`? No — hard deletion is preferred for user privacy; see Section 4 below!
4. **Memory Audit / Recall Provenance:** Adds `message_memory_refs` join table (or `citations_json` on `messages`) recording exactly which `memory_id` snippets grounded an assistant reply (`FR-006` source citations). Using `citations_json` inside `messages` cleanly preserves history citations even if a memory is later deleted!

---

## 2. Entity-Relationship Diagram (Phase 6 Scope)

```mermaid
erDiagram
    CONVERSATIONS ||--o{ MESSAGES : contains
    CONVERSATIONS ||--o{ MEMORY_ITEMS : sourced_from
    MEMORY_ITEMS ||--|| MEMORY_FTS : synchronized_via_triggers
    MEMORY_ITEMS ||--o{ MEMORY_ITEMS : superseded_by

    SCHEMA_MIGRATIONS {
        integer version PK
        text name
        text checksum_sha256
        text applied_at
    }

    USER_SETTINGS {
        text key PK
        text value_json
        text updated_at
    }

    CONVERSATIONS {
        text id PK
        text title
        text language_mode
        text summary_text
        integer is_archived
        integer message_count
        text created_at
        text updated_at
    }

    MESSAGES {
        text id PK
        text conversation_id FK
        text role
        text content_md
        text input_mode
        text citations_json
        text provider_meta_json
        text created_at
    }

    MEMORY_ITEMS {
        text id PK
        text category
        text content
        text keywords_normalized
        text entities_json
        text source_conversation_id FK
        text source_message_id
        integer is_pinned
        real confidence
        text sensitivity
        text status
        text approval_source
        text superseded_by FK
        text expires_at
        text created_at
        text updated_at
        text last_recalled_at
    }
```

---

## 3. Target SQLite DDL (`0001_initial_memory.sql`)

```sql
-- PRAGMAs executed per DbWorker connection open (before queries):
-- PRAGMA journal_mode = WAL;
-- PRAGMA synchronous = NORMAL;
-- PRAGMA foreign_keys = ON;
-- PRAGMA busy_timeout = 5000;
-- PRAGMA temp_store = MEMORY;

-- 1. Forward-only Schema Migration Tracking (NFR-042)
CREATE TABLE IF NOT EXISTS schema_migrations (
    version         INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,
    checksum_sha256 TEXT NOT NULL,
    applied_at      TEXT NOT NULL
);

-- 2. Backend-Owned Non-Secret Memory/Retention Settings
-- (Never stores API keys, tokens, or credentials - NFR-012)
CREATE TABLE IF NOT EXISTS user_settings (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 3. Episodic Persisted Conversations
-- (Incognito sessions NEVER enter this table - FR-005 / ADR-P6-05)
CREATE TABLE IF NOT EXISTS conversations (
    id            TEXT PRIMARY KEY,                                -- conv_<uuid4>
    title         TEXT NOT NULL,
    language_mode TEXT NOT NULL DEFAULT 'auto'
                  CHECK (language_mode IN ('auto', 'en', 'hi', 'hinglish')),
    summary_text  TEXT,                                            -- Optional concise thread summary
    is_archived   INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    message_count INTEGER NOT NULL DEFAULT 0 CHECK (message_count >= 0),
    created_at    TEXT NOT NULL,                                   -- UTC ISO-8601
    updated_at    TEXT NOT NULL                                    -- UTC ISO-8601
);
CREATE INDEX IF NOT EXISTS idx_conversations_list
    ON conversations(is_archived, updated_at DESC);

-- 4. Conversation Messages
CREATE TABLE IF NOT EXISTS messages (
    id                 TEXT PRIMARY KEY,                           -- msg_<uuid4>
    conversation_id    TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role               TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content_md         TEXT NOT NULL,
    input_mode         TEXT NOT NULL DEFAULT 'text' CHECK (input_mode IN ('text', 'voice')),
    citations_json     TEXT,                                       -- JSON array [{source_type, label, ref}]
    provider_meta_json TEXT,                                       -- {provider, model, usage} (zero secrets)
    created_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conv_order
    ON messages(conversation_id, created_at ASC);

-- 5. Long-Term & Semantic Memory Items
CREATE TABLE IF NOT EXISTS memory_items (
    id                     TEXT PRIMARY KEY,                       -- mem_<uuid4>
    category               TEXT NOT NULL
                           CHECK (category IN ('preference', 'fact', 'workflow', 'alias')),
    content                TEXT NOT NULL,                          -- Concise natural-language statement (max 600 chars)
    keywords_normalized    TEXT NOT NULL DEFAULT '',               -- Lowercase bilingual/Hinglish search tokens
    entities_json          TEXT NOT NULL DEFAULT '[]',             -- JSON array of extracted topic/entity strings
    source_conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    source_message_id      TEXT,
    is_pinned              INTEGER NOT NULL DEFAULT 0 CHECK (is_pinned IN (0, 1)),
    confidence             REAL NOT NULL DEFAULT 1.0 CHECK (confidence >= 0.0 AND confidence <= 1.0),
    sensitivity            TEXT NOT NULL DEFAULT 'normal' CHECK (sensitivity IN ('normal', 'sensitive_blocked')),
    status                 TEXT NOT NULL DEFAULT 'active'
                           CHECK (status IN ('pending', 'active', 'superseded')),
    approval_source        TEXT NOT NULL DEFAULT 'user_confirmed'
                           CHECK (approval_source IN ('user_confirmed', 'auto_preference', 'manual')),
    superseded_by          TEXT REFERENCES memory_items(id) ON DELETE SET NULL,
    expires_at             TEXT,                                   -- Optional UTC ISO-8601 expiration
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,
    last_recalled_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_memory_active_lookup
    ON memory_items(status, is_pinned DESC, category, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memory_expiry
    ON memory_items(expires_at) WHERE expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_memory_source_conv
    ON memory_items(source_conversation_id) WHERE source_conversation_id IS NOT NULL;

-- 6. External-Content FTS5 Full-Text Index (Unicode + Diacritic Normalization)
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    content,
    keywords_normalized,
    category,
    content='memory_items',
    content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
);

-- Keep FTS5 synchronized atomically on INSERT / DELETE / UPDATE
CREATE TRIGGER IF NOT EXISTS trg_memory_ai AFTER INSERT ON memory_items BEGIN
    INSERT INTO memory_fts(rowid, content, keywords_normalized, category)
    VALUES (new.rowid, new.content, new.keywords_normalized, new.category);
END;

CREATE TRIGGER IF NOT EXISTS trg_memory_ad AFTER DELETE ON memory_items BEGIN
    INSERT INTO memory_fts(memory_fts, rowid, content, keywords_normalized, category)
    VALUES ('delete', old.rowid, old.content, old.keywords_normalized, old.category);
END;

CREATE TRIGGER IF NOT EXISTS trg_memory_au AFTER UPDATE ON memory_items BEGIN
    INSERT INTO memory_fts(memory_fts, rowid, content, keywords_normalized, category)
    VALUES ('delete', old.rowid, old.content, old.keywords_normalized, old.category);
    INSERT INTO memory_fts(rowid, content, keywords_normalized, category)
    VALUES (new.rowid, new.content, new.keywords_normalized, new.category);
END;
```

---

## 4. Deletion, Retention & Transaction Policies

### 4.1 Hard Delete vs Soft Delete Decision
**Decision:** **Use Immediate Hard Deletion (`DELETE FROM ...`)** rather than soft-delete flags (`status = 'deleted'`) for user privacy actions!
- **Rationale:** In a local desktop assistant under `NFR-015`, keeping ghost text rows on disk after a user explicitly clicks **Delete** violates privacy expectations and keeps text recoverable in `saarthi.db`.
- Because `memory_fts` uses `trg_memory_ad`, `DELETE FROM memory_items WHERE id = ?` atomically purges both the relational row and FTS5 postings index inside one SQLite transaction.
- When **Delete All Local Data** runs (`DELETE_ALL_LOCAL_DATA`), backend executes `DELETE` inside one transaction -> commits -> runs `PRAGMA wal_checkpoint(TRUNCATE)` -> runs `VACUUM` so deleted pages are physically reclaimed cleanly!

### 4.2 Conversation Deletion Propagation Policy
When deleting a persisted conversation (`DELETE /api/v1/conversations/{id}?delete_linked_memories=false|true`):
- **Default (`delete_linked_memories=false`):** Foreign key `ON DELETE CASCADE` permanently removes all `messages` in that thread; `ON DELETE SET NULL` sets `memory_items.source_conversation_id = NULL` so durable user-approved preferences (e.g., *"Reply in Hinglish"*) survive thread cleanup without dangling foreign keys.
- **Explicit Cascade Option (`delete_linked_memories=true`):** Inside one `BEGIN IMMEDIATE` transaction, deletes linked `memory_items WHERE source_conversation_id = ?` BEFORE deleting the `conversations` row—giving the user exact control inside the Delete confirmation dialog.

### 4.3 Retention & Expiration Jobs (Non-Polling)
- No continuous background timer loops. Retention cleanup executes **once at sidecar startup (after migrations)** and when the user updates retention settings:
  1. Purge `memory_items WHERE expires_at IS NOT NULL AND expires_at <= ?`
  2. Purge non-pinned `memory_items` older than `memory_retention_days` (if configured != `'unlimited'`)
  3. Purge non-archived `conversations` older than `conversation_retention_days` (if configured != `'unlimited'`, preserving pinned memory provenance via `SET NULL`)
  4. Checkpoint WAL cleanly if > 100 rows removed.

### 4.4 Migration Strategy & Corruption Recovery
1. Migrations reside as immutable numbered SQL scripts (`0001_initial_memory.sql`, `0002_...`) packaged with backend code.
2. Before applying any pending migration version > current DB `MAX(version)`, `DbWorker` verifies `PRAGMA integrity_check` and copies `saarthi.db` to `backups/saarthi.pre-v<N>.bak.db` (`NFR-042`, keeping latest 3 pre-migration backups).
3. Each migration runs inside `BEGIN EXCLUSIVE ... COMMIT` alongside inserting `(version, name, checksum_sha256, applied_at)` into `schema_migrations`.
4. **Startup / Shutdown Integrity:** On normal `/api/v1/system/shutdown`, `DbWorker` flushes pending writes, executes `PRAGMA wal_checkpoint(TRUNCATE)`, and closes `sqlite3.Connection` before FastAPI exits (`NFR-023`). If an unexpected crash left uncheckpointed `-wal` pages, SQLite WAL automatically replays clean committed frames on next startup.
