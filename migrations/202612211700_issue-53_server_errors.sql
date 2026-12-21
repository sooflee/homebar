-- 202612211700_issue-53_server_errors.sql — bounded server error records (issue #53).

CREATE TABLE IF NOT EXISTS server_errors (
    id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    bar_id TEXT REFERENCES bars(id) ON DELETE SET NULL,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    error_type TEXT NOT NULL,
    error_message TEXT NOT NULL DEFAULT '',
    release TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_server_errors_created ON server_errors(created_at);
CREATE INDEX IF NOT EXISTS idx_server_errors_bar ON server_errors(bar_id, created_at);
CREATE INDEX IF NOT EXISTS idx_server_errors_release_created ON server_errors(release, created_at);
