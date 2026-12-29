-- 202612291000_issue-351_menu_item_kind.sql — additive food/drink kind metadata for menu
-- items (issue #351). Existing rows default to 'drink' so stored data and APIs stay
-- compatible; the non-idempotent ALTER relies on the migration tracker running it once.

ALTER TABLE drinks ADD COLUMN kind TEXT NOT NULL DEFAULT 'drink'
    CHECK (kind IN ('food', 'drink'));
CREATE INDEX IF NOT EXISTS idx_drinks_bar_kind ON drinks(bar_id, kind);
