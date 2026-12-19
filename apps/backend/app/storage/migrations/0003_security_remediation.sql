-- Saarthi Phase 6 Security Remediation Migration (v3)
-- 1. Persistent one-time approval consumption ledger for atomic replay prevention.
-- 2. Enforce foreign key ON DELETE SET NULL for memory_items.source_message_id -> messages(id).
-- 3. Expand sensitivity CHECK to preserve 'sensitive_consented' audit state cleanly.

CREATE TABLE IF NOT EXISTS consumed_memory_approvals (
    token_id     TEXT PRIMARY KEY,
    operation    TEXT NOT NULL CHECK (operation IN ('create', 'update', 'delete')),
    memory_id    TEXT,
    payload_hash TEXT NOT NULL,
    session_id   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    consumed_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_consumed_approvals_expiry
    ON consumed_memory_approvals(expires_at);

UPDATE memory_items
SET source_message_id = NULL
WHERE source_message_id IS NOT NULL
  AND source_message_id NOT IN (SELECT id FROM messages);

DROP TRIGGER IF EXISTS trg_memory_ai;
DROP TRIGGER IF EXISTS trg_memory_ad;
DROP TRIGGER IF EXISTS trg_memory_au;

CREATE TABLE memory_items_v3 (
    id                     TEXT PRIMARY KEY,
    category               TEXT NOT NULL
                           CHECK (category IN (
                               'preference', 'personal_context', 'project_context',
                               'goal', 'fact', 'workflow', 'alias', 'other'
                           )),
    content                TEXT NOT NULL,
    keywords_normalized    TEXT NOT NULL DEFAULT '',
    entities_json          TEXT NOT NULL DEFAULT '[]',
    source_conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    source_message_id      TEXT REFERENCES messages(id) ON DELETE SET NULL,
    is_pinned              INTEGER NOT NULL DEFAULT 0 CHECK (is_pinned IN (0, 1)),
    confidence             REAL NOT NULL DEFAULT 1.0 CHECK (confidence >= 0.0 AND confidence <= 1.0),
    sensitivity            TEXT NOT NULL DEFAULT 'normal'
                           CHECK (sensitivity IN ('normal', 'sensitive_consented', 'sensitive_blocked')),
    status                 TEXT NOT NULL DEFAULT 'active'
                           CHECK (status IN ('pending', 'active', 'superseded')),
    approval_source        TEXT NOT NULL DEFAULT 'user_confirmed'
                           CHECK (approval_source IN ('user_confirmed', 'auto_preference', 'manual')),
    superseded_by          TEXT REFERENCES memory_items_v3(id) ON DELETE SET NULL,
    expires_at             TEXT,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,
    last_recalled_at       TEXT
);

INSERT INTO memory_items_v3 (
    id, category, content, keywords_normalized, entities_json,
    source_conversation_id, source_message_id, is_pinned, confidence,
    sensitivity, status, approval_source, superseded_by, expires_at,
    created_at, updated_at, last_recalled_at
)
SELECT
    id, category, content, keywords_normalized, entities_json,
    source_conversation_id, source_message_id, is_pinned, confidence,
    sensitivity, status, approval_source, superseded_by, expires_at,
    created_at, updated_at, last_recalled_at
FROM memory_items;

DROP TABLE memory_items;
ALTER TABLE memory_items_v3 RENAME TO memory_items;

CREATE INDEX IF NOT EXISTS idx_memory_active_lookup
    ON memory_items(status, is_pinned DESC, category, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memory_expiry
    ON memory_items(expires_at) WHERE expires_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_memory_source_conv
    ON memory_items(source_conversation_id) WHERE source_conversation_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_memory_source_msg
    ON memory_items(source_message_id) WHERE source_message_id IS NOT NULL;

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

INSERT INTO memory_fts(memory_fts) VALUES('rebuild');
