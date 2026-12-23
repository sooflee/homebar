-- 202612231200_issue-122_order_rate_limits.sql — hashed-key guest order throttle (issue #122).

CREATE TABLE IF NOT EXISTS order_rate_limits (
    key TEXT PRIMARY KEY,
    count INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_order_rate_limits_expires ON order_rate_limits(expires_at);
