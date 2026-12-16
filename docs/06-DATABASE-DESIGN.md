# 06 — Database Design & Schema Proposal: JARVIS

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-06` |
| **Version** | `1.1.0-phase1-audited` |
| **Engine** | SQLite 3 (WAL mode, `foreign_keys = ON`) + FTS5 |
| **Database Path** | `%LOCALAPPDATA%\JARVIS\data\jarvis.db` |
| **Related ADRs** | `ADR-002`, `ADR-004`, `ADR-005` |

---

## 1. Data Storage Principles

1. **Local-First Single Database:** All persisted user data (conversations, messages, long-term memories, agent tasks, single-use approvals, permission grants, audit logs, integration metadata, non-secret settings) resides in `jarvis.db`.
2. **Incognito Sessions Are Purely In-Memory (`FR-005`, v1.0):** Incognito mode uses volatile Python in-memory session dictionaries (`incognito_sessions`). Incognito chats and candidate memories are **never** inserted into `conversations`, `messages`, or `memory_items`—therefore `conversations` has no `is_incognito` column.
3. **Zero Plaintext Secrets in SQLite:** API keys and OAuth access/refresh tokens are **never** stored in `jarvis.db`; they reside exclusively in the Windows DPAPI vault (`COMP-SEC-VAULT`), referenced only by opaque `secret_ref` IDs (`NFR-012`).
4. **Crash Durability & Concurrency:** Enabled on every connection:
   - `PRAGMA journal_mode = WAL;`
   - `PRAGMA synchronous = NORMAL;`
   - `PRAGMA foreign_keys = ON;`
   - `PRAGMA busy_timeout = 5000;`
5. **Retention & Erasure Support (`NFR-015`):** Persisted tables carry UTC ISO-8601 timestamps and support scheduled retention purging and 1-click local data wipe + `VACUUM`.

---

## 2. Entity-Relationship Diagram

```mermaid
erDiagram
    CONVERSATIONS ||--o{ MESSAGES : contains
    CONVERSATIONS ||--o{ TASKS : triggers
    CONVERSATIONS ||--o{ MEMORY_ITEMS : source_of
    TASKS ||--o{ TASK_STEPS : has
    TASK_STEPS ||--o{ ACTION_APPROVALS : requests
    TASK_STEPS ||--o{ TOOL_EXECUTIONS : runs
    ACTION_APPROVALS ||--o| TOOL_EXECUTIONS : authorizes
    TOOL_EXECUTIONS }o--o| PERMISSIONS : scoped_by
    TASKS ||--o{ AUDIT_LOGS : logs
    INTEGRATIONS ||--o{ PERMISSIONS : scopes
    MEMORY_ITEMS ||--|| MEMORY_FTS : indexed_in

    CONVERSATIONS {
        text id PK
        text title
        text language_mode
        integer is_archived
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
        text source_conversation_id FK
        integer is_pinned
        text status
        text superseded_by FK
        text created_at
        text updated_at
    }

    TASKS {
        text id PK
        text conversation_id FK
        text goal_summary
        text state
        integer step_budget
        text error_message
        text created_at
        text completed_at
    }

    TASK_STEPS {
        text id PK
        text task_id FK
        integer step_index
        text description
        text risk_tier
        text status
        text created_at
    }

    ACTION_APPROVALS {
        text id PK
        text task_id FK
        text step_id FK
        text tool_name
        text args_canonical_json
        text args_sha256
        text risk_tier
        text status
        text decision_actor
        text expires_at
        text decided_at
        text consumed_at
        text created_at
    }

    TOOL_EXECUTIONS {
        text id PK
        text step_id FK
        text tool_name
        text args_canonical_json
        text args_sha256
        text risk_tier
        text execution_status
        text approval_id FK
        text permission_id FK
        text result_summary
        integer duration_ms
        text created_at
    }

    PERMISSIONS {
        text id PK
        text capability_type
        text scope_target
        text grant_mode
        text integration_id FK
        text granted_at
        text expires_at
        integer is_revoked
    }

    AUDIT_LOGS {
        text id PK
        text event_type
        text actor
        text task_id FK
        text target_resource
        text decision
        text details_json
        text prev_hash
        text entry_hash
        text created_at
    }

    INTEGRATIONS {
        text id PK
        text provider_key
        text display_name
        text scopes_json
        text secret_ref
        text status
        text connected_at
    }
```

---

## 3. Initial SQLite Schema Proposal (DDL Blueprint)

> [!NOTE]
> Schema versioning uses forward-only numbered migrations (`0001_initial.sql` tracked in `schema_migrations` or Alembic) with automatic pre-migration backup (`NFR-042`).

```sql
-- 1. Schema version tracking
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    applied_at  TEXT NOT NULL
);

-- 2. User preferences & non-secret application configuration
CREATE TABLE IF NOT EXISTS user_settings (
    key         TEXT PRIMARY KEY,
    value_json  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- 3. Persisted Conversations (Incognito sessions are strictly in-memory, never stored here)
CREATE TABLE IF NOT EXISTS conversations (
    id             TEXT PRIMARY KEY,              -- UUIDv7/UUIDv4
    title          TEXT NOT NULL,
    language_mode  TEXT NOT NULL DEFAULT 'auto',  -- 'auto' | 'en' | 'hi' | 'hinglish'
    is_archived    INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conversations_updated ON conversations(is_archived, updated_at DESC);

-- 4. Conversation messages
CREATE TABLE IF NOT EXISTS messages (
    id                 TEXT PRIMARY KEY,
    conversation_id    TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role               TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'tool_summary')),
    content_md         TEXT NOT NULL,
    input_mode         TEXT NOT NULL DEFAULT 'text' CHECK (input_mode IN ('text', 'voice')),
    citations_json     TEXT,                      -- JSON array of {source_type, label, ref}
    provider_meta_json TEXT,                      -- Model ID, token counts (no secrets)
    created_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conv_time ON messages(conversation_id, created_at ASC);

-- 5. Long-term memory items
CREATE TABLE IF NOT EXISTS memory_items (
    id                     TEXT PRIMARY KEY,
    category               TEXT NOT NULL CHECK (category IN ('preference', 'fact', 'workflow', 'alias')),
    content                TEXT NOT NULL,
    keywords_normalized    TEXT NOT NULL DEFAULT '', -- Bilingual/Hinglish normalized terms
    source_conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    is_pinned              INTEGER NOT NULL DEFAULT 0,
    confidence             REAL NOT NULL DEFAULT 1.0,
    status                 TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('pending', 'active', 'superseded', 'deleted')),
    superseded_by          TEXT REFERENCES memory_items(id) ON DELETE SET NULL,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,
    last_recalled_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_memory_status_pinned ON memory_items(status, is_pinned DESC, updated_at DESC);

-- 6. FTS5 virtual table for fast local memory lookup (external content table)
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    content,
    keywords_normalized,
    category,
    content='memory_items',
    content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
);

-- Keep FTS5 synchronized with memory_items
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

-- 7. Agent Tasks (State machine values match DOC-09 and DOC-07 1:1)
CREATE TABLE IF NOT EXISTS tasks (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    goal_summary    TEXT NOT NULL,
    state           TEXT NOT NULL CHECK (state IN (
                        'planning', 'awaiting_approval', 'executing',
                        'awaiting_human_handoff', 'observing', 'verifying',
                        'recovering', 'completed', 'failed', 'aborted'
                    )),
    step_budget     INTEGER NOT NULL DEFAULT 15,
    error_message   TEXT,
    created_at      TEXT NOT NULL,
    completed_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_conv ON tasks(conversation_id, created_at DESC);

-- 8. Agent Task Steps
CREATE TABLE IF NOT EXISTS task_steps (
    id          TEXT PRIMARY KEY,
    task_id     TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    step_index  INTEGER NOT NULL,
    description TEXT NOT NULL,
    risk_tier   TEXT NOT NULL CHECK (risk_tier IN ('tier_0', 'tier_1', 'tier_2', 'tier_3')),
    status      TEXT NOT NULL CHECK (status IN (
                    'pending', 'awaiting_approval', 'awaiting_human_handoff',
                    'running', 'completed', 'failed', 'denied', 'expired',
                    'skipped', 'aborted'
                )),
    created_at  TEXT NOT NULL
);

-- 9. Single-Use Exact Tool Approval Challenges (Cryptographically bound to tool + args)
CREATE TABLE IF NOT EXISTS action_approvals (
    id                  TEXT PRIMARY KEY,         -- Single-use approval_id
    task_id             TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    step_id             TEXT NOT NULL REFERENCES task_steps(id) ON DELETE CASCADE,
    tool_name           TEXT NOT NULL,
    args_canonical_json TEXT NOT NULL,            -- Sorted-key canonical JSON shown to user
    args_sha256         TEXT NOT NULL,            -- SHA-256(step_id || ':' || tool_name || ':' || args_canonical_json)
    risk_tier           TEXT NOT NULL CHECK (risk_tier IN ('tier_2', 'tier_3')),
    status              TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'denied', 'expired', 'consumed', 'cancelled')),
    decision_actor      TEXT,                     -- 'user' | 'system_timeout' | 'kill_switch'
    expires_at          TEXT NOT NULL,
    decided_at          TEXT,
    consumed_at         TEXT,
    created_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_approvals_lookup ON action_approvals(task_id, step_id, status);

-- 10. Tool Executions (Records execution outcome separately from approval lifecycle)
CREATE TABLE IF NOT EXISTS tool_executions (
    id                  TEXT PRIMARY KEY,
    step_id             TEXT NOT NULL REFERENCES task_steps(id) ON DELETE CASCADE,
    tool_name           TEXT NOT NULL,
    args_canonical_json TEXT NOT NULL,            -- Redacted/canonical validated args
    args_sha256         TEXT NOT NULL,
    risk_tier           TEXT NOT NULL CHECK (risk_tier IN ('tier_0', 'tier_1', 'tier_2', 'tier_3')),
    execution_status    TEXT NOT NULL CHECK (execution_status IN ('succeeded', 'failed', 'timed_out', 'aborted', 'blocked_policy')),
    approval_id         TEXT UNIQUE REFERENCES action_approvals(id) ON DELETE RESTRICT, -- 1:1 single-use consumption
    permission_id       TEXT REFERENCES permissions(id) ON DELETE SET NULL,
    result_summary      TEXT,
    duration_ms         INTEGER,
    created_at          TEXT NOT NULL
);

-- 11. Third-party integrations metadata (v1.0)
CREATE TABLE IF NOT EXISTS integrations (
    id           TEXT PRIMARY KEY,
    provider_key TEXT NOT NULL UNIQUE,            -- e.g., 'google_calendar', 'gmail', 'notion'
    display_name TEXT NOT NULL,
    scopes_json  TEXT NOT NULL,
    secret_ref   TEXT NOT NULL,                   -- Windows DPAPI key ID (no token here)
    status       TEXT NOT NULL CHECK (status IN ('connected', 'expired', 'revoked', 'error')),
    connected_at TEXT NOT NULL
);

-- 12. Least-Privilege Permission Grants
CREATE TABLE IF NOT EXISTS permissions (
    id              TEXT PRIMARY KEY,
    capability_type TEXT NOT NULL,                -- 'workspace_folder' | 'app_launch' | 'browser_domain' | 'uia_app' | 'integration_scope'
    scope_target    TEXT NOT NULL,                -- Canonical path, app ID, domain, or scope
    grant_mode      TEXT NOT NULL CHECK (grant_mode IN ('persistent', 'session', 'once')),
    integration_id  TEXT REFERENCES integrations(id) ON DELETE CASCADE,
    granted_at      TEXT NOT NULL,
    expires_at      TEXT,
    is_revoked      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_permissions_active ON permissions(capability_type, is_revoked);

-- 13. Append-Only Security & Action Audit Log
CREATE TABLE IF NOT EXISTS audit_logs (
    id              TEXT PRIMARY KEY,
    event_type      TEXT NOT NULL,                -- 'tool_exec' | 'approval' | 'permission_change' | 'secret_access' | 'task_abort' | 'policy_block'
    actor           TEXT NOT NULL,                -- 'user' | 'agent' | 'policy_engine' | 'system'
    task_id         TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    target_resource TEXT,
    decision        TEXT NOT NULL,                -- 'allowed' | 'denied' | 'blocked' | 'expired' | 'aborted' | 'error'
    details_json    TEXT NOT NULL DEFAULT '{}',   -- Never contains raw secrets or full file dumps
    prev_hash       TEXT NOT NULL,                -- SHA-256 of previous entry (or 'GENESIS')
    entry_hash      TEXT NOT NULL,                -- SHA-256(id || event_type || ... || prev_hash)
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_logs(created_at DESC);

-- Prevent in-place edits or row deletions during normal runtime
CREATE TRIGGER IF NOT EXISTS trg_audit_no_update
BEFORE UPDATE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'audit_logs is append-only: UPDATE forbidden');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete
BEFORE DELETE ON audit_logs
BEGIN
    SELECT RAISE(ABORT, 'audit_logs is append-only: DELETE forbidden');
END;
```

---

## 4. Exact Single-Use Approval Lifecycle (`action_approvals`)

1. **Creation (`awaiting_approval`):** When `COMP-SEC-POLICY` classifies a proposed tool call as `Tier 2` (requiring approval) or `Tier 3`, it serializes the validated arguments into deterministic sorted-key canonical JSON (`args_canonical_json`), computes `args_sha256 = SHA256(step_id + ":" + tool_name + ":" + args_canonical_json)`, inserts a `pending` row in `action_approvals` with `expires_at = now + 5 minutes`, and sends `(approval_id, args_sha256, preview)` to Main/UI.
2. **Decision Recording:**
   - **Approved:** User confirms exact preview -> Backend checks `status == 'pending'` and `now <= expires_at`, updates `status = 'approved'`, `decided_at = now`.
   - **Denied:** User rejects -> updates `status = 'denied'`, `task_steps.status = 'denied'`, writes `audit_logs (decision='denied')`.
   - **Expired:** Timeout passes -> updates `status = 'expired'`, `task_steps.status = 'expired'`, transitions task to `aborted`, writes `audit_logs (decision='expired')`.
   - **Cancelled:** Kill Switch fired -> updates `status = 'cancelled'`, `task_steps.status = 'aborted'`.
   - **Modified Arguments:** Arbitrary argument mutation on `/approve` is forbidden. If the user wants different parameters, the pending approval is denied/cancelled and a new step + `action_approvals` row with a new `args_sha256` is created.
3. **Atomic Consumption Before Execution:** Inside a single SQLite `BEGIN IMMEDIATE` transaction, `COMP-SEC-POLICY` executes:
   - `UPDATE action_approvals SET status = 'consumed', consumed_at = ? WHERE id = ? AND step_id = ? AND tool_name = ? AND args_sha256 = ? AND status = 'approved' AND expires_at > ?`
   - Only if `rowcount == 1` may `COMP-AUTO-EXEC` run the tool, recording `tool_executions.approval_id = approval_id` (`UNIQUE` constraint guarantees 1:1 execution-to-approval binding).

---

## 5. Append-Only Audit Log Enforcement & Security Limitations

- **How It Is Enforced:**
  1. SQLite triggers `trg_audit_no_update` and `trg_audit_no_delete` abort any `UPDATE` or `DELETE` SQL statement on `audit_logs` during normal runtime.
  2. Each row computes `entry_hash = SHA256(prev_hash || row_fields)` forming a local hash chain verifiable by an integrity check.
  3. **Controlled Retention / 1-Click Wipe (`NFR-015`):** When the user explicitly invokes *"Delete All Local Data"* (`confirm_phrase="DELETE_ALL_LOCAL_DATA"`) or configured retention pruning runs via the maintenance service, the database file is securely wiped/recreated (for 1-click wipe) or migrated cleanly via a dedicated administrative maintenance procedure that logs a `retention_purge` summary marker.
- **Explicit Security Limitations (Threat Model Honesty):**
  - `jarvis.db` resides in user-writable `%LOCALAPPDATA%\JARVIS\data\jarvis.db` under the user's Windows account.
  - Therefore, SQLite triggers and hash chains protect against **application bugs, accidental SQL mutations, and AI/tool-layer tampering**, **NOT** against a malicious process or local administrator running under the same Windows user account (which can directly delete/overwrite `jarvis.db`, drop triggers, or recompute hashes). True non-repudiable tamper-proofing would require remote write-once audit shipping, which is intentionally omitted in MVP to preserve local-first privacy.
