-- 202612211530_issue-41_create_feedback.sql — in-app feedback (issue #41).

CREATE TABLE IF NOT EXISTS feedback (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    source TEXT NOT NULL CHECK (source IN ('guest', 'staff')),
    kind TEXT NOT NULL CHECK (kind IN ('bug', 'idea')),
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_bar_created ON feedback(bar_id, created_at);
