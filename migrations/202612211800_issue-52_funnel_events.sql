-- 202612211800_issue-52_funnel_events.sql — cookie-free aggregate guest funnel events (issue #52).

CREATE TABLE IF NOT EXISTS funnel_events (
    id TEXT PRIMARY KEY,
    bar_id TEXT REFERENCES bars(id) ON DELETE SET NULL,
    event TEXT NOT NULL CHECK (event IN ('menu_viewed', 'cart_opened', 'order_placed', 'orders_viewed')),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_funnel_events_bar_created ON funnel_events(bar_id, created_at);
CREATE INDEX IF NOT EXISTS idx_funnel_events_created ON funnel_events(created_at);
