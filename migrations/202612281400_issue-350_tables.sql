-- 202612281400_issue-350_tables.sql — dining tables with per-table QR tokens and
-- table-scoped guest orders (issue #350). Additive only.

CREATE TABLE IF NOT EXISTS tables (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    qr_token TEXT NOT NULL UNIQUE,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tables_bar ON tables(bar_id, label);

ALTER TABLE orders ADD COLUMN table_id TEXT REFERENCES tables(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS idx_orders_table ON orders(table_id, guest_token);
