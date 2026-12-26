-- 202612260530_issue-243_public_event_rate_limits.sql — hashed per-client public event throttle (issue #243).

CREATE TABLE IF NOT EXISTS public_event_rate_limits (
    key TEXT PRIMARY KEY,
    count INTEGER NOT NULL DEFAULT 0,
    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_public_event_rate_limits_expires ON public_event_rate_limits(expires_at);
