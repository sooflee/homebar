-- 202612281200_issue-330_phase3_payment_schema.sql — additive Phase 3 payments schema
-- (issue #330, ADR 0025 slice 1). No provider calls, secrets, or route behavior changes;
-- existing #281 payments/payment_events and #286 payment_action_events tables are untouched.

CREATE TABLE IF NOT EXISTS payment_sessions (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    provider TEXT NOT NULL CHECK (provider IN ('stripe', 'stub')),
    provider_session_id TEXT UNIQUE,
    provider_payment_intent_id TEXT,
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    status TEXT NOT NULL CHECK (status IN
        ('creating', 'open', 'processing', 'succeeded', 'failed', 'expired', 'cancelled')),
    provider_expire_pending INTEGER NOT NULL DEFAULT 0 CHECK (provider_expire_pending IN (0, 1)),
    expire_attempts INTEGER NOT NULL DEFAULT 0 CHECK (expire_attempts >= 0),
    expire_next_attempt_at TEXT,
    expire_first_failed_at TEXT,
    expire_last_error_code TEXT,
    create_claim_token TEXT NOT NULL,
    idempotency_key TEXT UNIQUE,
    checkout_url TEXT,
    expires_at TEXT,
    paid_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payment_webhook_events (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    payment_session_id TEXT REFERENCES payment_sessions(id) ON DELETE CASCADE,
    order_id TEXT REFERENCES orders(id) ON DELETE CASCADE,
    provider_event_id TEXT UNIQUE,
    event_type TEXT NOT NULL,
    payment_status TEXT,
    amount_cents INTEGER,
    currency TEXT,
    base_outcome TEXT NOT NULL CHECK (base_outcome IN ('processed', 'ignored', 'needs_review')),
    review_reason TEXT CHECK (review_reason IS NULL OR review_reason IN
        ('metadata_mismatch', 'amount_currency_mismatch', 'settlement_race', 'late_settlement',
         'expire_failure', 'provider_ambiguity', 'ledger_conflict')),
    transition_applied INTEGER NOT NULL DEFAULT 0 CHECK (transition_applied IN (0, 1)),
    outcome TEXT NOT NULL CHECK (outcome IN ('received', 'processed', 'ignored', 'needs_review')),
    created_at TEXT NOT NULL,
    CHECK (base_outcome != 'needs_review' OR review_reason IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS payment_review_events (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    order_id TEXT REFERENCES orders(id) ON DELETE SET NULL,
    payment_session_id TEXT REFERENCES payment_sessions(id) ON DELETE SET NULL,
    source TEXT NOT NULL CHECK (source IN ('webhook', 'reconcile', 'comp_void', 'expire')),
    reason TEXT NOT NULL CHECK (reason IN
        ('metadata_mismatch', 'amount_currency_mismatch', 'settlement_race', 'late_settlement',
         'expire_failure', 'provider_ambiguity', 'ledger_conflict')),
    provider_event_id TEXT,
    detail TEXT NOT NULL DEFAULT '',
    resolution_status TEXT NOT NULL DEFAULT 'open'
        CHECK (resolution_status IN ('open', 'resolved', 'ignored')),
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS price_reentry_events (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    actor_admin_id TEXT NOT NULL,
    from_currency TEXT NOT NULL,
    to_currency TEXT NOT NULL,
    base_menu_version INTEGER NOT NULL,
    new_menu_version INTEGER NOT NULL,
    price_count INTEGER NOT NULL CHECK (price_count >= 0),
    price_digest TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_payment_sessions_order
    ON payment_sessions(order_id, created_at);
CREATE INDEX IF NOT EXISTS idx_payment_sessions_bar_status
    ON payment_sessions(bar_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_sessions_one_active
    ON payment_sessions(order_id) WHERE status IN ('creating', 'open', 'processing');
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_sessions_one_succeeded
    ON payment_sessions(order_id) WHERE status = 'succeeded';
CREATE INDEX IF NOT EXISTS idx_payment_webhook_events_order
    ON payment_webhook_events(order_id, created_at);
CREATE INDEX IF NOT EXISTS idx_payment_webhook_events_bar
    ON payment_webhook_events(bar_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_review_events_provider_dedupe
    ON payment_review_events(bar_id, source, reason, provider_event_id)
    WHERE provider_event_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_review_events_internal_dedupe
    ON payment_review_events(
        bar_id, source, reason, COALESCE(order_id, ''), COALESCE(payment_session_id, '')
    )
    WHERE provider_event_id IS NULL;
CREATE INDEX IF NOT EXISTS idx_payment_review_events_open
    ON payment_review_events(bar_id, resolution_status, created_at);
CREATE INDEX IF NOT EXISTS idx_price_reentry_events_bar
    ON price_reentry_events(bar_id, created_at);

ALTER TABLE bars ADD COLUMN price_exponent_mode TEXT NOT NULL DEFAULT 'legacy_100'
    CHECK (price_exponent_mode IN ('legacy_100', 'minor_units'));
ALTER TABLE bars ADD COLUMN price_reentry_at TEXT;
ALTER TABLE bars ADD COLUMN price_reentry_pending INTEGER NOT NULL DEFAULT 0
    CHECK (price_reentry_pending IN (0, 1));
ALTER TABLE bars ADD COLUMN menu_version INTEGER NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN currency TEXT;
ALTER TABLE orders ADD COLUMN price_exponent_mode TEXT;

UPDATE orders SET currency = (SELECT b.currency FROM bars b WHERE b.id = orders.bar_id)
WHERE currency IS NULL;
UPDATE orders SET price_exponent_mode = 'legacy_100'
WHERE price_exponent_mode IS NULL;

CREATE TRIGGER IF NOT EXISTS trg_drinks_menu_version_ai AFTER INSERT ON drinks
BEGIN UPDATE bars SET menu_version = menu_version + 1 WHERE id = NEW.bar_id; END;
CREATE TRIGGER IF NOT EXISTS trg_drinks_menu_version_au AFTER UPDATE ON drinks
BEGIN
    UPDATE bars SET menu_version = menu_version + 1 WHERE id = OLD.bar_id;
    UPDATE bars SET menu_version = menu_version + 1
        WHERE id = NEW.bar_id AND NEW.bar_id != OLD.bar_id;
END;
CREATE TRIGGER IF NOT EXISTS trg_drinks_menu_version_ad AFTER DELETE ON drinks
BEGIN UPDATE bars SET menu_version = menu_version + 1 WHERE id = OLD.bar_id; END;
CREATE TRIGGER IF NOT EXISTS trg_categories_menu_version_ai AFTER INSERT ON categories
BEGIN UPDATE bars SET menu_version = menu_version + 1 WHERE id = NEW.bar_id; END;
CREATE TRIGGER IF NOT EXISTS trg_categories_menu_version_au AFTER UPDATE ON categories
BEGIN
    UPDATE bars SET menu_version = menu_version + 1 WHERE id = OLD.bar_id;
    UPDATE bars SET menu_version = menu_version + 1
        WHERE id = NEW.bar_id AND NEW.bar_id != OLD.bar_id;
END;
CREATE TRIGGER IF NOT EXISTS trg_categories_menu_version_ad AFTER DELETE ON categories
BEGIN UPDATE bars SET menu_version = menu_version + 1 WHERE id = OLD.bar_id; END;
