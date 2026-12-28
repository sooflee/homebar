-- 202612281400_issue-352_staff_table_sessions.sql — staff table metadata/filter and table
-- session close/clear (issue #352). Additive/idempotent schema (no ALTER TABLE so parallel
-- table slices cannot collide on orders columns); bar-scoped, no guest PII or secrets.

CREATE TABLE IF NOT EXISTS tables (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    label TEXT,
    number TEXT,
    qr_token TEXT NOT NULL UNIQUE,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tables_bar ON tables(bar_id);
CREATE INDEX IF NOT EXISTS idx_tables_bar_active ON tables(bar_id, is_active);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tables_bar_label
    ON tables(bar_id, label) WHERE label IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_tables_bar_number
    ON tables(bar_id, number) WHERE number IS NOT NULL;

CREATE TABLE IF NOT EXISTS table_sessions (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    table_id TEXT NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
    guest_session_token TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    opened_at TEXT NOT NULL,
    closed_at TEXT,
    closed_by_role TEXT,
    closed_by_actor_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_table_sessions_bar_table
    ON table_sessions(bar_id, table_id, status);
-- At most one open visit per table; closes rotate to a fresh open session.
CREATE UNIQUE INDEX IF NOT EXISTS idx_table_sessions_one_open
    ON table_sessions(bar_id, table_id) WHERE status = 'open';

CREATE TABLE IF NOT EXISTS table_session_events (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    table_id TEXT NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
    table_session_id TEXT NOT NULL REFERENCES table_sessions(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK (action IN ('opened', 'closed')),
    actor_role TEXT NOT NULL,
    actor_id TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_table_session_events_session
    ON table_session_events(table_session_id, created_at);
-- One closed audit event per visit even if concurrent closes race.
CREATE UNIQUE INDEX IF NOT EXISTS idx_table_session_events_session_action
    ON table_session_events(table_session_id, action);

-- Link orders to tables without altering orders (keeps migration idempotent and parallel-safe).
CREATE TABLE IF NOT EXISTS order_table_links (
    order_id TEXT PRIMARY KEY REFERENCES orders(id) ON DELETE CASCADE,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    table_id TEXT REFERENCES tables(id) ON DELETE SET NULL,
    table_session_id TEXT REFERENCES table_sessions(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_order_table_links_bar_table
    ON order_table_links(bar_id, table_id);
CREATE INDEX IF NOT EXISTS idx_order_table_links_session
    ON order_table_links(table_session_id);
