-- Saarthi Phase 6 Initial Schema Migration (Stage 3 Foundation)
-- Forward-only schema aligned with DOC-P6-DB.
-- Note: Plain SQLite WAL is NOT encrypted at rest; secrets must never enter SQLite.

-- 1. Forward-only schema version tracking (NFR-042)
CREATE TABLE IF NOT EXISTS schema_migrations (
    version         INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,
    checksum_sha256 TEXT NOT NULL,
    applied_at      TEXT NOT NULL
);

-- 2. Non-secret backend settings
CREATE TABLE IF NOT EXISTS user_settings (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 3. Episodic persisted conversations (Incognito sessions NEVER enter SQLite)
CREATE TABLE IF NOT EXISTS conversations (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    language_mode TEXT NOT NULL DEFAULT 'auto'
                  CHECK (language_mode IN ('auto', 'en', 'hi', 'hinglish')),
    summary_text  TEXT,
    is_archived   INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    message_count INTEGER NOT NULL DEFAULT 0 CHECK (message_count >= 0),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conversations_list
    ON conversations(is_archived, updated_at DESC);

-- 4. Conversation messages
CREATE TABLE IF NOT EXISTS messages (
    id                 TEXT PRIMARY KEY,
    conversation_id    TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role               TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content_md         TEXT NOT NULL,
    input_mode         TEXT NOT NULL DEFAULT 'text' CHECK (input_mode IN ('text', 'voice')),
    citations_json     TEXT,
    provider_meta_json TEXT,
    created_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conv_order
    ON messages(conversation_id, created_at ASC);

-- 5. Long-term & semantic memory items
CREATE TABLE IF NOT EXISTS memory_items (
    id                     TEXT PRIMARY KEY,
    category               TEXT NOT NULL
                           CHECK (category IN ('preference', 'fact', 'workflow', 'alias')),
    content                TEXT NOT NULL,
    keywords_normalized    TEXT NOT NULL DEFAULT '',
    entities_json          TEXT NOT NULL DEFAULT '[]',
    source_conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    source_message_id      TEXT,
    is_pinned              INTEGER NOT NULL DEFAULT 0 CHECK (is_pinned IN (0, 1)),
    confidence             REAL NOT NULL DEFAULT 1.0 CHECK (confidence >= 0.0 AND confidence <= 1.0),
    sensitivity            TEXT NOT NULL DEFAULT 'normal'
                           CHECK (sensitivity IN ('normal', 'sensitive_blocked')),
    status                 TEXT NOT NULL DEFAULT 'active'
                           CHECK (status IN ('pending', 'active', 'superseded')),
    approval_source        TEXT NOT NULL DEFAULT 'user_confirmed'
                           CHECK (approval_source IN ('user_confirmed', 'auto_preference', 'manual')),
    superseded_by          TEXT REFERENCES memory_items(id) ON DELETE SET NULL,
    expires_at             TEXT,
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

-- 6. External-content FTS5 virtual table (Unicode + diacritic removal)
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
