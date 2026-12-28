-- 202612271800_issue-286_payment_action_events.sql — auditable staff/admin comp and void
-- payment actions (issue #286).

CREATE TABLE IF NOT EXISTS payment_action_events (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK (action IN ('comp', 'void')),
    from_status TEXT NOT NULL,
    to_status TEXT NOT NULL,
    actor_role TEXT NOT NULL CHECK (actor_role IN ('bartender', 'server', 'admin')),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_payment_action_events_order ON payment_action_events(order_id, created_at);
CREATE INDEX IF NOT EXISTS idx_payment_action_events_bar ON payment_action_events(bar_id, created_at);
