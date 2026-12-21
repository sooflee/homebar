-- 202612211600_issue-43_client_errors.sql — bounded client error reports (issue #43).

CREATE TABLE IF NOT EXISTS client_errors (
    id TEXT PRIMARY KEY,
    bar_id TEXT REFERENCES bars(id) ON DELETE SET NULL,
    route TEXT NOT NULL,
    error_name TEXT NOT NULL,
    error_message TEXT NOT NULL DEFAULT '',
    release TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_client_errors_created ON client_errors(created_at);
CREATE INDEX IF NOT EXISTS idx_client_errors_bar ON client_errors(bar_id, created_at);
CREATE INDEX IF NOT EXISTS idx_client_errors_release_created ON client_errors(release, created_at);
