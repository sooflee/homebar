-- 202612281500_issue-348_table_label_unique.sql — unique table identity per bar
-- (issue #348). Additive and idempotent; the `tables` table and its unique `qr_token`
-- constraint were added in 202612281400_issue-350_tables.sql.

CREATE UNIQUE INDEX IF NOT EXISTS idx_tables_bar_label_unique
    ON tables(bar_id, label);
