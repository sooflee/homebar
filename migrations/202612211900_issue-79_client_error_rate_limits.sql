-- 202612211900_issue-79_client_error_rate_limits.sql — hashed-IP client error throttle (issue #79).

CREATE TABLE IF NOT EXISTS client_error_rate_limits (
    key TEXT PRIMARY KEY,
    count INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_client_error_rate_limits_expires ON client_error_rate_limits(expires_at);
