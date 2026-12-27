-- 202612271800_issue-281_payments.sql — payment persistence + audit trail (issue #281).
-- Additive only: no ALTER/backfill of existing tables, no provider calls, no guest PII or
-- secrets. Existing orders keep their payment_status and payments_enabled = 0 behaviour.

CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    order_id TEXT NOT NULL UNIQUE REFERENCES orders(id) ON DELETE CASCADE,
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    status TEXT NOT NULL DEFAULT 'unpaid'
        CHECK (status IN ('unpaid', 'paid', 'comped', 'void')),
    provider TEXT NOT NULL DEFAULT '',
    provider_payment_id TEXT,
    provider_checkout_session_id TEXT,
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payment_events (
    id TEXT PRIMARY KEY,
    bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
    payment_id TEXT NOT NULL REFERENCES payments(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('unpaid', 'paid', 'comped', 'void')),
    actor_role TEXT NOT NULL DEFAULT 'system',
    provider_event_id TEXT,
    created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_bar_idempotency
    ON payments(bar_id, idempotency_key);
CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_provider_payment
    ON payments(provider, provider_payment_id)
    WHERE provider_payment_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_provider_checkout
    ON payments(bar_id, provider_checkout_session_id)
    WHERE provider_checkout_session_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_payments_bar_status
    ON payments(bar_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_events_provider_event
    ON payment_events(bar_id, provider_event_id)
    WHERE provider_event_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_events_payment_status
    ON payment_events(payment_id, status);
CREATE INDEX IF NOT EXISTS idx_payment_events_payment
    ON payment_events(bar_id, payment_id, created_at);
