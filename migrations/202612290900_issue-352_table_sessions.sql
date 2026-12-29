-- 202612290900_issue-352_table_sessions.sql — table session close/clear (issue #352).
-- Additive: each table has a monotonically increasing visit epoch. Closing a table
-- session advances the epoch so the same QR starts a fresh guest visit without deleting
-- historical orders, and records who closed it. Existing table orders default to epoch 0.

ALTER TABLE tables ADD COLUMN session_epoch INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tables ADD COLUMN session_closed_at TEXT;
ALTER TABLE orders ADD COLUMN table_session_epoch INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS table_session_events (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    table_id TEXT NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK (action IN ('closed')),
    session_epoch INTEGER NOT NULL,
    actor_role TEXT NOT NULL,
    actor_id TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_table_session_events_bar_table
    ON table_session_events(bar_id, table_id, created_at);
