# 0025 — Phase 3 guest payments design: Stripe Checkout, schema, webhooks, comp/void

**Status:** Accepted (owner-accepted 2026-12-28; issue #280)

> Accepted design. Follow-up implementation issues must reference ADR 0025 and add the
> accepted migrations and test-mode provider slices; Stripe live provider integration,
> production secrets, and live charges remain blocked until the owner validates Stripe test
> mode and explicitly approves live mode. The shipped #281 ledger, #282 stub provider seam,
> and #286 comp/void basics are documented below.

## Context

G5 made Opentap payments-ready without moving money: `bars.payments_enabled = 0`,
`orders.payment_status = 'not_required'`, and integer-cent `price_cents` / `total_cents` are
already stored and displayed. The MVP non-goal forbids provider calls or secrets while
payments are off.

Phase 3 needs one agreed design before any code, schema, or secret is added: which provider
flow fits FastAPI-on-Workers + D1 + the React guest SPA, what the payment tables and state
machines are, how webhooks are verified and deduplicated, how staff comp/void works, how CI
and local e2e avoid real provider calls, and what human gate precedes live charges.

Constraints from the existing architecture:

- Backend is Python on Cloudflare Workers (Pyodide): stdlib + FastAPI/Pydantic only; no
  native extensions and no Stripe SDK dependency needed.
- D1 via the `Database` adapter with `batch()` for atomic multi-statement writes.
- Guest SPA is mobile-first React; keep dependencies minimal.
- Every bar-scoped query filters by `bar_id`; guests only see their own orders via
  `guest_token`.
- `docs/GOALS.md`: "Stripe/tap-to-pay behind `payments_enabled` (G5), order payment states,
  webhooks, and staff comp/void flows — spec next; no real money moves until a human
  approves the Phase 3 design and enables payments."

## Decision

1. **Provider flow: Stripe Checkout Sessions (hosted, `mode=payment`).** The guest clicks
   Pay, the backend creates a Checkout Session server-side and returns its hosted
   `checkout_url`; the browser redirects to Stripe, pays (card or wallet buttons such as
   Apple Pay / Google Pay — "tap-to-pay" in the G5 sense), and returns to the guest orders
   page, which polls its existing order status endpoint.
   - **Rejected for Phase 3:** Stripe.js / Elements / PaymentIntents with client-side
     confirmation adds a frontend dependency, a publishable key, and a larger PCI scope;
     Stripe Terminal hardware NFC readers are physical infrastructure and out of scope.
   - Hosted Checkout requires no new frontend dependency or publishable key, has the lowest
     PCI scope, fits the React SPA redirect + polling flow, and works from Workers using
     Stripe's HTTPS REST API from a small provider adapter (no Stripe SDK).
   - The adapter runs on the server with `STRIPE_SECRET_KEY`; the client never sees secret
     keys and never sends amount/currency.

2. **One deployment-level Stripe account (default).** A single `STRIPE_SECRET_KEY` /
   `STRIPE_WEBHOOK_SECRET` pair configured by the owner serves all bars. Per-bar Stripe
   accounts or Stripe Connect payouts are a separate human decision and deferred.

3. **Payments stay off by default.** While `bars.payments_enabled = 0`, behavior is
   unchanged: new orders are created `payment_status = 'not_required'`, there is no checkout
   endpoint call from the UI and no pay button, and the backend makes no provider calls.

4. **Verified provider confirmation is the source of truth.** Success/cancel redirect URLs
   are UX only; order payment state changes only on a verified signed Stripe webhook (or the
   equivalent server-side provider status query in the bounded processing-reconciliation
   path), never from client-reported state.

## Reconciliation with shipped #281 schema

Issue #281 has already shipped the order-level payment ledger on `main`
(`migrations/202612271800_issue-281_payments.sql`, `src/payments.py`,
`tests/test_payments.py`, `cap:payments-persistence`): `payments` (one row per order,
`status` `unpaid|paid|comped|void`, unique `order_id`, `idempotency_key`, provider ids) and
`payment_events` (`payment_id NOT NULL`, status transition log, unique
`(payment_id,status)`). This ADR does **not** recreate or replace those tables; follow-up
migrations are additive and keep their contracts/backward compatibility:

- Existing `payments` remains the one-row-per-order ledger (`unpaid/paid/comped/void`) linked
  by unique `order_id`, and `src/payments.py` remains the authoritative owner of all ledger
  writes. Follow-up slices extend it — not duplicate raw SQL in routes/webhooks:
  - `create_payment`/a shared `ensure_order_payment_ledger` helper creates the ledger row +
    initial `payment_events` row from the **order snapshot** (`orders.total_cents`,
    `orders.currency` with `COALESCE(orders.currency, bars.currency)` fallback) rather than
    reading mutable `bars.currency`; checkout ensures that row atomically with the first
    `payment_sessions` insert using the deterministic ledger key `order:{order_id}`, and
    reuses it on later attempts. Orders with `payment_status='not_required'` (payments
    disabled) keep no ledger row.
  - Shipped helpers are #281 `create_payment`/`transition_payment` and #286
    `record_order_payment_action`. Follow-up slices extend `transition_payment` (webhook/
    settlement guarded helper) and extend the shipped `record_order_payment_action` for the
    added void/session/review behavior. Each helper performs the `payments` update +
    `payment_events` insert inside the same atomic batch as `payment_sessions`/`orders`
    changes, with the marker/change-count guards below; routes and webhook code call these
    helpers instead of writing `payments`/`payment_events` SQL directly. Existing
    #281/#286 APIs/tests stay compatible.
  - Tests cover ledger creation using the order currency snapshot after a bar currency edit,
    ledger sync on webhook settlement and staff comp/void, and no ledger row for
    `not_required`/payments-disabled orders.
- New `payment_sessions` adds the provider Checkout lifecycle
  (`creating|open|processing|succeeded|failed|expired|cancelled`) per attempt/order.
- New `payment_webhook_events` adds dedupe/outcome auditing for verified Stripe deliveries.
- New `payment_review_events` is the canonical owner-facing work queue for **every**
  `needs_review` outcome: webhook settlement metadata/amount mismatches, late settlements,
  lost races/ledger conflicts, comp/void-vs-settlement races (including a comp/void claim
  insert that matched 0 rows), expire failures, and reconciliation mismatches/provider
  ambiguity. Each row carries `bar_id`, optional `order_id`/`payment_session_id`, `source`,
  `reason`, `provider_event_id`, bounded `detail` (no PII/secrets), and `resolution_status`.
  It is written in the same atomic batch where possible (webhook finalize/transition,
  reconcile, expire failure), or immediately after the re-read for a comp/void race that
  matched 0 rows. Two partial unique expression indexes (not filtered by resolution
  status, so dedupe survives admin resolution/ignore) match the DDL below: provider-event
  mirrors dedupe on `(bar_id, source, reason, provider_event_id) WHERE provider_event_id IS
  NOT NULL`, while internal rows dedupe on
  `(bar_id, source, reason, COALESCE(order_id,''), COALESCE(payment_session_id,'')) WHERE
  provider_event_id IS NULL`; distinct orders/sessions with the same `source`+`reason`
  never collapse, distinct provider events for one order/session never collapse, and
  replay/retries after resolution do not reopen alerts. Every mirror insert uses `INSERT ... ON CONFLICT DO NOTHING`
  so a duplicate alert can never fail an atomic batch. Tests cover two distinct orders in
  one bar producing the same `source`+`reason` (two open rows), a webhook replay after admin
  resolution/ignore leaving the resolved row intact, and a reconcile/expire retry after
  resolution not reopening the alert. Webhook rows keep `payment_webhook_events.outcome =
  'needs_review'` for dedupe replay and also mirror into `payment_review_events`; all `open`
  rows are queryable/resolvable **admin-only** via the existing admin-session dependency
  (`_require_admin`, bar-scoped to `user["bar_id"]`; cross-bar 404) at
  `GET /api/admin/payment-reviews?status=open` and `PATCH /api/admin/payment-reviews/{id}`
  (`{resolution_status: "resolved"|"ignored"}`), surfaced in the admin UI/ops digest so
  captured funds or stuck sessions are never log-only. No staff access or staff review route
  is added.
- Staff action metadata (reason/action) stays in #286's `payment_action_events` audit table;
  it does not reuse or collide with #281 `payment_events`.

## Reconciliation with shipped #282 provider seam

Issue #282 is also already shipped on `main`: `src/payments.py` has `StubPaymentProvider`,
`PAYMENT_PROVIDER` / `PAYMENT_PROVIDER_SECRET` env settings (the stub resolves only when
`HOMEBAR_LOCAL_DB` is set), `payments_configured(request)`, and `PATCH /api/admin/bar` wires
the `payments_enabled` toggle with a computed `payments_configured` response flag
(`tests/test_payments.py`, `tests/test_admin_bar.py`, `docs/kb/architecture/data-model.md`,
`docs/kb/operations/environments.md`). This ADR keeps that seam rather than creating
parallel settings:

- Canonical env names remain the shipped `PAYMENT_PROVIDER` and
  `PAYMENT_PROVIDER_SECRET`; the draft `PAYMENTS_PROVIDER` name is dropped. Provider values
  are `stub` (shipped local/test `StubPaymentProvider`, provider id `stub`, only with
  `HOMEBAR_LOCAL_DB` set + non-empty `PAYMENT_PROVIDER_SECRET`, no outbound calls) and
  `stripe` (production `StripeProvider`, provider id `stripe`, requires
  `STRIPE_SECRET_KEY` + `STRIPE_WEBHOOK_SECRET` + valid `PUBLIC_BASE_URL`); unset/`disabled`
  fails closed.
- `payments_configured(request)` is extended to return true for a configured `stripe`
  provider as well as the existing `stub` local/test path; the admin response flag and
  fail-closed toggle behavior are retained. Existing env/config names and KB remain the
  baseline, but the internal provider interface changes in slices 2/4: existing
  `PaymentProvider`/`StubPaymentProvider.create_checkout` callers and tests (including
  `tests/test_payments.py::test_stub_provider_repr_is_secret_free_and_checkout_has_no_side_effects`,
  which calls the old keyword args and expects a string URL) are explicitly updated to the
  extended contract below rather than assumed unchanged; the follow-up slice also updates
  tests/KB for Stripe secrets/webhooks, kill switch, and price re-entry. `payment_sessions.provider` stores `stripe` or `stub`
  (never `mock`).
- The admin toggle/kill-switch and currency-reentry changes in this ADR are extensions of
  the shipped #282 endpoint, not a second toggle implementation.

## Reconciliation with shipped #286 comp/void

Issue #286 is also shipped on `main`: `POST /api/staff/orders/{order_id}/payment`
(`{action: "comp"|"void", reason?}`) and `record_order_payment_action()` in
`src/payments.py` plus `migrations/202612271800_issue-286_payment_action_events.sql`
atomically claim a `payment_action_events` row, set `orders.payment_status`, and mirror an
existing #281 `payments`/`payment_events` row; it is bar-scoped, accepts
bartender/server/admin sessions, and currently does not cancel the order on void, cancel
payment sessions, block PATCH cancel, or handle already-cancelled legacy rows. This ADR
**extends that same endpoint and helper** (no new `/comp` or `/void` routes, no parallel
audit table): follow-up work keeps the request/response shape, roles, bar-scoping, and
atomic claim/audit/ledger semantics, and adds void order cancellation + `order_events`,
active `payment_sessions` cancellation/provider expiry, the PATCH cancel → payment endpoint
redirect, legacy cancelled-unpaid recovery, and `payment_review_events` mirroring. Existing
#286 tests stay valid and new tests cover the added guards/races.

## Planned schema (accepted, not yet migrated)

Accepted by the owner and **not migrated yet** — follow-up implementation specs add an
append-only migration on top of the shipped #281 base above. Tables and indexes use
`CREATE TABLE IF NOT EXISTS` / `CREATE INDEX IF NOT EXISTS`, but SQLite `ALTER TABLE ...
ADD COLUMN` is not idempotent and
`LocalDatabase.apply_migrations` (`src/local_db.py`) re-executes every `*.sql` file on each
startup (`scripts/seed_demo.py` reopens an existing DB). Slice 1 therefore also makes
`LocalDatabase.apply_migrations` track applied filenames in
`schema_migrations(name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)` and skip files already
recorded there (D1 already tracks applied migrations separately; existing migrations are
`IF NOT EXISTS`-safe, so the first tracked run on a legacy local DB can re-apply them safely
and then record them). Each file is applied atomically in one explicit SQLite transaction:
wrap the file SQL plus the `schema_migrations` insert in explicit `BEGIN`/`COMMIT` (via
`executescript` with explicit transaction control, or a `sqlite3.complete_statement` loop
rather than a naive semicolon splitter) and roll back on any error so a failed migration
leaves neither partial DDL nor a recorded row. The `orders.currency`
`ALTER` and backfill then run exactly once on both local SQLite and D1. Tracker tests cover:
a fresh DB records every applied file, a reopen skips recorded files, a legacy DB without
`schema_migrations` re-applies existing files once then records them, and a failed migration
leaves no partial DDL and no recorded row (subsequent open retries and then records it).

```sql
CREATE TABLE IF NOT EXISTS payment_sessions (
  id TEXT PRIMARY KEY,
  bar_id TEXT NOT NULL REFERENCES bars(id) ON DELETE CASCADE,
  order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  provider TEXT NOT NULL CHECK (provider IN ('stripe', 'stub')),
  provider_session_id TEXT UNIQUE,             -- Stripe Checkout Session id
  provider_payment_intent_id TEXT,
  amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
  currency TEXT NOT NULL CHECK (length(currency) = 3), -- explicit supported ISO code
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
  provider_event_id TEXT UNIQUE,               -- unique for webhook dedupe
  event_type TEXT NOT NULL,
  payment_status TEXT,                         -- Stripe session.payment_status (normalized transition input)
  amount_cents INTEGER,
  currency TEXT,
  base_outcome TEXT NOT NULL CHECK (base_outcome IN
    ('processed', 'ignored', 'needs_review')), -- deterministic pre-batch classification for replay
  review_reason TEXT CHECK (review_reason IS NULL OR review_reason IN
    ('metadata_mismatch', 'amount_currency_mismatch', 'settlement_race', 'late_settlement',
     'expire_failure', 'provider_ambiguity', 'ledger_conflict')),
  CHECK (base_outcome != 'needs_review' OR review_reason IS NOT NULL),
  transition_applied INTEGER NOT NULL DEFAULT 0 CHECK (transition_applied IN (0, 1)),
  outcome TEXT NOT NULL CHECK (outcome IN
    ('received', 'processed', 'ignored', 'needs_review')), -- received = pending outcome finalize
  created_at TEXT NOT NULL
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
CREATE INDEX IF NOT EXISTS idx_price_reentry_events_bar
  ON price_reentry_events(bar_id, created_at);

-- Planned snapshots (from bars at order creation).
-- Run exactly once via tracked migrations (see note above), then backfill existing rows.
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
UPDATE orders SET price_exponent_mode = 'legacy_100' WHERE price_exponent_mode IS NULL;

CREATE INDEX IF NOT EXISTS idx_payment_sessions_order ON payment_sessions(order_id, created_at);
CREATE INDEX IF NOT EXISTS idx_payment_sessions_bar_status ON payment_sessions(bar_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_sessions_one_active
  ON payment_sessions(order_id) WHERE status IN ('creating', 'open', 'processing');
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_sessions_one_succeeded
  ON payment_sessions(order_id) WHERE status = 'succeeded';
CREATE INDEX IF NOT EXISTS idx_payment_webhook_events_order ON payment_webhook_events(order_id, created_at);
CREATE INDEX IF NOT EXISTS idx_payment_webhook_events_bar ON payment_webhook_events(bar_id, created_at);

-- Trigger-enforced menu revision so old-Worker/raw SQL menu edits cannot bypass it.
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
```

Notes:

- **Persisted money display mode:** `bars.price_exponent_mode` defaults to `legacy_100`
  (today's `/100` display/parser); `minor_units` activates the currency-exponent
  allowlist/parser. It is changed only by an explicit admin price re-entry confirmation flow
  (below), never implicitly by toggling `payments_enabled`; each order snapshots
  `orders.price_exponent_mode` so historical totals render under the mode they were entered
  in. Existing bars/orders backfill to `legacy_100`; new orders copy the bar's current mode.
  `bars.price_reentry_pending` persists the cross-exponent-reentry requirement (set 1 on a
  cross-exponent currency change, cleared only by the full-menu price-reentry transaction);
  enabling payments is rejected 409 while it is 1. Toggling `payments_enabled` on a
  two-decimal bar does not alter display behavior, and `payments_enabled=0` retains legacy
  behavior for all existing bars.
- `orders.currency` is a per-order snapshot so later edits to `bars.currency` can never
  change what an existing order owes. New orders copy `bars.currency` at creation; the
  implementation migration backfills existing rows. Slice 1 must also update **every**
  direct order-insert path — including `scripts/seed_demo.py` demo orders and test
  fixtures — or provide a safe fallback/backfill so no order created after the migration can
  remain `currency IS NULL`; tests cover seeded and legacy order snapshots. **Mixed-version
  deploy window:** D1 migrations apply before the new Worker deploys, so the old Worker can
  insert orders with `currency IS NULL` after the one-time backfill. Read paths and payment
  calculations therefore use `COALESCE(orders.currency, bars.currency)` (never return/format
  NULL or 500), and an idempotent follow-up backfill (scheduled reconcile/on-access guarded
  update after the Worker deploy) fills remaining NULL rows. The same mixed-version window
  applies to `orders.price_exponent_mode`: old-Worker order inserts leave it NULL, which
  must be treated as `legacy_100` regardless of the current bar mode (reads use
  `COALESCE(orders.price_exponent_mode, 'legacy_100')`; never fall back to the mutable bar
  mode, which could reinterpret a historical order after the bar switches). The follow-up
  backfill fills NULL rows with `legacy_100`. Tests insert an order with the old NULL shape
  for both columns during the window, including while the bar is `minor_units`, and assert
  the historical order renders/uses `legacy_100` and is backfilled to it.
- `idx_payment_sessions_one_active` prevents two concurrent open Checkout Sessions for one order;
  `idx_payment_sessions_one_succeeded` guarantees at most one succeeded payment per order.
- `payment_webhook_events.provider_event_id` is `UNIQUE` so Stripe retries are deduplicated.
- Existing #281 `payments`/`payment_events` stay in place; the additive migration objects
  are the four tables `payment_sessions`, `payment_webhook_events`,
  `payment_review_events`, and `price_reentry_events` (with their indexes), plus the
  columns/backfills `orders.currency`, `bars.price_exponent_mode`,
  `bars.price_reentry_at`, `bars.price_reentry_pending`, `bars.menu_version`, and
  `orders.price_exponent_mode`. `schema_migrations` is only the local-SQLite migration
  tracker (added by slice 1, not D1 migration SQL). #286 already owns the separate shipped
  `payment_action_events` table (`id`, `bar_id`, `order_id`, `action`, `from_status`,
  `to_status`, `actor_role`, `reason`, `created_at` with bar/order indexes).
- All IDs are `uuid4().hex`; timestamps are UTC ISO-8601 ending in `Z`.

## State machines

**`orders.payment_status`**

| From | To | Trigger |
|---|---|---|
| `not_required` | — | Terminal (payments disabled for this bar/order) |
| `unpaid` | `paid` | Verified Checkout webhook settling payment: `checkout.session.completed` with `session.payment_status = 'paid'`, or `checkout.session.async_payment_succeeded`, with matching amount/currency |
| `unpaid` | `comped` | Staff comp |
| `unpaid` | `void` | Staff void (also cancels the order from `pending|accepted|preparing`) |
| `paid`, `comped`, `void` | — | Terminal in Phase 3 (refunds are out of scope) |

When `payments_enabled = 1`:

- Orders with `total_cents > 0` are created `unpaid`.
- Zero-total orders skip Checkout and are created `paid` directly, with no `payment_sessions` row.
  They may still be cancelled through the existing staff cancel path (see Staff comp/void
  rules), because no money moved; `payment_status` stays `paid`.
- Acceptance/payment gate keys on the **order's** `payment_status`, not the current bar
  flag: advancing an order to `accepted` is rejected with 409 only when
  `payment_status = 'unpaid'`; `paid` (including zero-total orders), `comped`, and legacy
  `not_required` orders (created before the bar enabled payments) remain acceptable
  regardless of whether `payments_enabled` is currently 0 or 1. Disabling payments
  therefore cannot make unpaid orders free to accept, and enabling cannot strand pre-toggle
  orders. Staff can comp or void an `unpaid` order.
- A delayed payment method leaves the order `unpaid` while its payment is `processing`; the
  order becomes `paid` only when funds settle, never on `checkout.session.completed` alone.

**`payment_sessions.status`**

- `creating → open | failed | cancelled`
- `open → processing | succeeded | failed | expired | cancelled`
- `processing → succeeded | failed | expired | cancelled`
- Any non-terminal payment (`creating`, `open`, `processing`) → `cancelled` on staff
  **comp or void** (comp keeps the order active in the queue but stops payment collection).
- `processing` is entered only by `checkout.session.completed` with
  `session.payment_status = 'unpaid'`; the order stays `unpaid` until
  `async_payment_succeeded` or `async_payment_failed`.
- Terminal states (`succeeded`, `failed`, `expired`, `cancelled`) never transition or
  settle. Exception: a `cancelled` row still permits bookkeeping-only updates to
  `provider_session_id`/`checkout_url`/`expires_at`/`updated_at` and the
  `provider_expire_pending` flag from an in-flight provider create response or expire
  maintenance; its `status` stays `cancelled` and no `payment_events` status transition is
  appended for that bookkeeping. A `succeeded` row is never mutated.
- Already-terminal payments ignore later non-success events: the event is recorded with
  `outcome = 'ignored'` and nothing mutates.
- **Late settlement success:** any `checkout.session.completed` with
  `session.payment_status = 'paid'` or `checkout.session.async_payment_succeeded` that
  cannot transition an `unpaid` order to `paid` — including for a `comped`/`void` order,
  a locally `expired`/`failed`/`cancelled` payment, or an amount/currency mismatch — is
  recorded in `payment_webhook_events` with `outcome = 'needs_review'` and mutates nothing
  (reconciliation for the owner; no automatic refund). A duplicate success event for an
  already `succeeded` payment + `paid` order is recorded as `ignored` (no-op), not
  `needs_review`. Never silently drop captured money as `ignored`.

## API & webhook contract

These endpoints are **documented for future implementation**, not built in this ticket. They
belong in existing domain routers (`src/routes_public.py`, `src/routes_admin.py`,
`src/routes_staff.py`); `src/main.py` and `src/deps.py` are not edited.

### Guest checkout session

`POST /api/bars/{slug}/orders/{order_id}/checkout-session`

- Request JSON: `{ "guest_token": "..." }` only — amount and currency are never accepted
  from the client.
- Matching is bar-scoped and `guest_token`-scoped; wrong bar/order/token → 404.
- 409 if payments are disabled for the bar, the order is `cancelled` or `served`, or
  `payment_status` is not `unpaid`.
- 422 if the bar/order currency is unsupported.
- 503 if the provider is disabled/misconfigured or the kill switch is active.
- Success response:
  `{"payment_session_id", "provider", "checkout_url", "expires_at", "amount_cents", "currency"}`
  where `provider` is the active provider id (`stripe` or `stub`) matching the stored
  `payment_sessions.provider`, and `payment_session_id` is the per-attempt
  `payment_sessions.id` (`uuid4().hex`) — **not** the order-level #281 `payments.id`.
  Stripe metadata stores `payment_session_id` and `order_id`; webhook metadata checks compare
  `metadata.payment_session_id` with the matched `payment_sessions.id`.
- Derives `amount_cents` from `orders.total_cents` and `currency` from the order/bar
  snapshot; creates (or reuses) a single open Checkout Session for the order. Retries while
  an existing session is `open` and unexpired return that same session.
- **Stale active payment:** before inserting a new payment, expire a stale active `open`
  row and insert the replacement using one guarded atomic claim: `UPDATE payment_sessions
  SET status = 'expired', updated_at = now WHERE id = ? AND status = 'open' AND expires_at
  <= now` plus a guarded `INSERT INTO payment_sessions (...) SELECT ... creating ...
  WHERE EXISTS (SELECT 1 FROM orders WHERE id = ? AND bar_id = ? AND payment_status =
  'unpaid' AND status NOT IN ('cancelled','served')) AND EXISTS (SELECT 1 FROM bars b
  WHERE b.id = ? AND b.payments_enabled = 1) AND NOT EXISTS (SELECT 1 FROM
  payment_sessions WHERE order_id = ? AND status IN ('creating','open','processing'))`
  (the partial unique index `idx_payment_sessions_one_active` is the race backstop; a
  terminal/paid/cancelled/comped/void/served order, a disabled bar, or a cross-bar order
  can never get a new `creating` row; concurrent admin disable between pre-check and claim
  is covered by a race test). Proceed to the provider only if
  this request's insert produced its new row. After the batch, inspect expire/insert counts
  and re-read the order/active payment:
  - An active row remains (expire matched 0 because a webhook/staff action moved it to
    `processing`/`succeeded`/`cancelled`, or the order became paid/comped/void): return the
    appropriate response (processing → 409, paid/comped/void/cancelled → 409, open
    unexpired → reuse) and never call the provider.
  - No active row remains (a concurrent checkout already expired the row and has not yet
    inserted its replacement, or this request's guarded insert hit the unique-index
    backstop): re-read and retry the guarded claim once with jittered short backoff; if a
    concurrent winner now has an active row reuse it (or return 202 + `Retry-After` while a
    fresh `creating` lease is in progress); if the index still reports contention return
    202 + `Retry-After` rather than looping or 500.
  Never insert two active payments, return 500, or leave the request stalled; tests cover
  two concurrent stale-open checkouts. This unblocks `idx_payment_sessions_one_active` when
  a `checkout.session.expired` webhook is delayed or missed; the later `expired` webhook is
  a no-op, while a later settlement success for that expired payment is recorded as
  `needs_review` (see State machines).
- **Creating recovery:** insert the `payment_sessions` row first as `creating` with idempotency key
  `checkout:{order_id}:{payment_session_id}` (the new row's per-attempt id, so retries of the
  same attempt reuse the key while a fresh attempt after failure/expiry gets a new id/key and
  cannot collide with the UNIQUE index), then call the provider with that `Idempotency-Key`.
  Treat `creating` as a short lease (`updated_at` max age 60s). While the lease is fresh, a
  concurrent request that loses the `idx_payment_sessions_one_active` race re-reads the active row
  and returns **202** with `Retry-After` (never a 500 or a missing `checkout_url`, and no
  parallel provider create). If the `creating` row's lease is older than 60s (crashed/timeout
  request), the request conditionally claims it (`UPDATE payment_sessions SET updated_at =
  now, create_claim_token = fresh_token WHERE id = ? AND status = 'creating' AND
  updated_at <= now - 60s`) and only a 1-row update wins the lease; each insert/claim
  rotates `create_claim_token` (uuid4). The winner re-drives the provider with the same
  `Idempotency-Key`, and the loser returns **202** with `Retry-After`. Provider response
  writes are **lease-owned**: they require `create_claim_token = this_request_token` (or
  `status = 'cancelled'` only for attaching provider bookkeeping to a staff-cancelled row
  without reopening it); a stale prior-lease response that matches 0 rows must re-read and
  return 202/409, never overwrite a newer lease's `open`/session id. An in-progress Stripe
  idempotency-key error is retryable with backoff. The provider response write **always
  records `provider_session_id`, `checkout_url`, and `expires_at`** on this row and never
  leaves a non-payable row stuck in `creating`:
  `UPDATE payment_sessions SET provider_session_id = ?, checkout_url = ?, expires_at = ?,
  status = CASE WHEN status = 'creating' AND <order still unpaid/active AND bar
  payments_enabled=1> THEN 'open' WHEN status = 'creating' THEN 'cancelled' ELSE status END,
  provider_expire_pending = CASE WHEN status IN ('creating','cancelled') AND <not
  transitioning to open> THEN 1 ELSE provider_expire_pending END, expire_attempts = CASE
  WHEN <pending expire set> THEN 0 ELSE expire_attempts END, expire_next_attempt_at = CASE
  WHEN <pending expire set> THEN now ELSE expire_next_attempt_at END,
  expire_first_failed_at = CASE WHEN <pending expire set> THEN NULL ELSE
  expire_first_failed_at END, expire_last_error_code = CASE WHEN <pending expire set> THEN
  NULL ELSE expire_last_error_code END, updated_at = ? WHERE id = ? AND
  (create_claim_token = this_request_token OR status = 'cancelled') AND status IN
  ('creating','cancelled')` (a `succeeded` row is never modified/expired). To avoid stuck
  sessions, an order that became paid/comped/void/cancelled/served or a disabled bar while
  the provider call was in flight transitions the `creating` row to `cancelled` and arms the
  expire retry immediately (same state reset as staff comp/void); staff comp/void already
  cancelled rows get the session id attached and expire retry armed (`provider_expire_pending
  = 1, expire_attempts = 0, expire_next_attempt_at = now, expire_first_failed_at = NULL,
  expire_last_error_code = NULL`). Then best-effort expires it (maintenance retries if
  expire fails/times out) so no collectible Checkout Session outlives a rejected order.
  After the write, **re-read the order/payment in all cases** (even when the update matched
  1 row): if the row is `cancelled` or the order is paid/comped/void/cancelled/not payable,
  return 409 (never 200 with a `checkout_url`); if the update matched 0 rows and a
  concurrent winner left an `open` + unexpired payment with an `unpaid` order, reuse/return
  that existing session (do **not** expire the healthy winner's session); if payment is
  `processing` return 409. Tests cover a staff comp/void race, an order-cancel/disable race
  during provider create, both returning 409 with no stuck `creating` row and expire retry
  armed; a stale prior-lease response matching 0 rows cannot overwrite the new lease and
  returns 202/409. On a
  definitive provider error mark it `failed`. Only after the provider definitively reports
  failure (or the key is no longer retryable) may `creating` move to `failed` to allow a
  fresh payment row.
- **Processing payment:** if the order's active payment is `processing` (delayed method
  awaiting settlement), checkout returns 409 `{"detail": "Payment is processing"}` without
  creating or returning a Checkout Session; the guest UI disables Pay and shows the
  processing state. A bounded reconciliation path (`PAYMENTS_RECONCILE_MINUTES`, default 15)
  queries `retrieve_session` (Session `status`/`payment_status` + PaymentIntent
  `payment_intent_status`) for `processing` rows older than the window and maps
  deterministically: `payment_status='paid'` or `payment_intent_status='succeeded'` →
  guarded settlement success; session `status='expired'` → `expired`; failed async payment
  (`payment_intent_status='canceled'` or session `status='complete'` +
  `payment_status='unpaid'` + `payment_intent_status='requires_payment_method'`) →
  `failed` (order stays unpaid); still processing (`payment_intent_status` in
  `processing`/`requires_action`/`requires_confirmation`, or session open/complete-unpaid
  with a non-terminal PI) → no mutation, retry on a later pass. Amount/currency mismatch
  inserts a `payment_review_events` row (`source='reconcile'`,
  `reason='amount_currency_mismatch'`); provider unavailable/ambiguous inserts
  `provider_ambiguity`. This distinguishes a failed async payment from one still
  processing and prevents a missed webhook from blocking retry forever; tests cover each
  PaymentIntent status mapping plus mismatch/ambiguity. When the provider is unavailable
  staff can still comp/void.
  **Trigger:** a Cloudflare Cron Trigger (scheduled entrypoint added to `src/worker.py` /
  `wrangler.jsonc` in the implementation slice) runs the reconcile routine every
  `PAYMENTS_RECONCILE_MINUTES` and retries `provider_expire_pending` sessions; there is no
  long-running process, and existing guest/staff polling may also invoke the same bounded
  reconcile opportunistically if the scheduled pass has not run recently.
- **Checkout rate limit:** both guest and staff walk-up checkout-session endpoints use a
  dedicated two-scope helper in `error_store` (e.g. `allow_checkout_write(...) ->
  (allowed, retry_after_seconds)`, storing only hashed buckets and returning the window's
  Retry-After): per-`guest_token` + bar bucket at 10 requests / 60 seconds, per-staff-
  session + bar bucket at 10 / 60 seconds, and a **per-IP + bar bucket at 120 / 60 seconds**
  aligned with the existing `allow_guest_order` IP budget (not 10/min, so shared party NAT
  does not lock out unrelated guests). Rotating a generated `guest_token` cannot bypass the
  per-IP cap. Violations return 429 + `Retry-After` before any provider call or payment-row
  insert; tests cover the per-guest-token/staff-session cap, the 120/min per-IP cap while
  rotating guest tokens, and the Retry-After value.

### Order response fields (payment state + currency)

Existing order JSON responses (`GET /api/bars/{slug}/orders[/{id}]`,
`POST /api/bars/{slug}/orders` guest order-create response, `GET/POST /api/staff/orders`,
`GET /api/admin/orders`) gain read-only fields:

- `currency` — the order's `orders.currency` snapshot, so guest/staff/admin UIs format each
  order's totals with the currency it was created in (even after a bar currency change);
  tests cover an order created before and after a currency change.
- `price_exponent_mode` — the order's `orders.price_exponent_mode` snapshot, returned with
  the safe fallback `COALESCE(orders.price_exponent_mode, 'legacy_100')` for mixed-version
  NULL rows (never the current bar mode); tests cover the snapshot, fallback, and
  historical orders rendering under their original mode after the bar switches modes.
- `payment_state` — the active payment's `payment_sessions.status` (`creating|open|processing|
  succeeded|failed|expired|cancelled`) or `null` when no payment row exists, so the guest
  My orders/confirmation UI can show "processing" without creating a session as a side
  effect.
- For the owning guest and bar-scoped staff/admin responses, include the active
  `checkout_url` and `expires_at` when the active payment is `open`/`unexpired`, enabling
  the staff queue walk-up checkout link/QR without an extra endpoint or side-effect POST.
  Unknown/cross-bar requests still never expose these fields.

### Staff walk-up orders

`POST /api/staff/orders` creates walk-up orders through `create_guest_order` with a random
`guest_token` that is never returned, so nobody can call the guest checkout endpoint for
them. When `payments_enabled = 1`, positive-total walk-up orders still start `unpaid` and
acceptance still requires `paid` or `comped` — they are **not** exempt.

A future staff endpoint `POST /api/staff/orders/{order_id}/checkout-session` (in
`routes_staff.py`; any active `bartender`/`server` session or admin; bar-scoped, cross-bar
404) creates or reuses a Checkout Session for the order with the same server-side
amount/currency, idempotency, stale-payment, and provider rules as the guest endpoint,
without requiring `guest_token`, and returns the same response shape. The staff queue/order
detail displays the hosted `checkout_url` as a link/QR code so the walk-up guest or counter
device can pay; the webhook marks the order `paid`. Staff can also comp or void the order.

### Webhook

`POST /api/bars/payments/webhook` (in `routes_public.py` under `/api/bars`).

- Verify the signature first, then map events using `event.type` **and** the Checkout
  Session's `payment_status` (never mark an order paid merely because a session completed):
  - `checkout.session.completed` with `session.payment_status = 'paid'` → payment
    `open|processing -> succeeded`, order `unpaid -> paid`, set `paid_at`.
  - `checkout.session.completed` with `session.payment_status = 'unpaid'` (delayed methods
    such as ACH/SEPA) → payment `open -> processing`; the order **stays `unpaid`** and
    cannot be accepted until funds settle.
  - `checkout.session.async_payment_succeeded` → payment `processing|open -> succeeded`,
    order `unpaid -> paid`, set `paid_at`.
  - `checkout.session.async_payment_failed` → payment `processing|open -> failed`; the order
    stays `unpaid` so the guest can retry or staff can comp/void.
  - `checkout.session.expired` → payment `open|processing -> expired`; the order stays
    `unpaid`.
  - Unknown/unsupported event types are **never persisted** and always return 2xx no-op
    (even if their object matches a session); see parser reconciliation below.
  - For the supported event types above, an already-terminal payment no-op or
    amount/currency mismatch that matches an Opentap payment/order → record the event with
    `outcome = 'ignored'` (or `needs_review` for a late settlement success/conflict) and
    mutate nothing.
- **Event → payment lookup:** resolve the Opentap payment solely by
  `payment_sessions.provider_session_id = event.data.object.id` (bar-scoped). If
  `metadata.payment_session_id`/`metadata.order_id` is present and disagrees with that matched row,
  the event is still persisted under the matched session's `bar_id`/`order_id` with no state
  mutation: `outcome = 'needs_review'` for a settlement-success event (funds may have been
  captured) and `outcome = 'ignored'` for non-success events. Only a provider object id that
  maps to no session/order is an unmatched event (below).
- **Unmatched events:** an unknown/unsupported event type (after valid signature) or a
  supported event whose provider object id maps to no Opentap session/order (e.g. another
  Stripe account object) returns 2xx without persisting any row — there is no trusted
  `bar_id`/session to persist against, and an ignorable event must never become a 5xx.
  `payment_webhook_events.bar_id` stays `NOT NULL`. Supported events only persist when the
  provider object id resolves to a bar-scoped `payment_sessions` row.
- Return 2xx for valid-signature duplicate or unknown/unmatched events (no state change),
  400 for invalid/expired signatures or malformed payloads, 413 for oversized bodies, and
  503 when the webhook secret or provider is not configured. **Shipped parser reconciliation:**
  `src/payments.py` `parse_stripe_event(payload, allowed_types)` raises `StripeWebhookError`
  for event types outside `allowed_types`. The route must verify the signature first, then
  distinguish structural parse errors (400) from a validly signed unsupported/unknown event
  type (2xx no-op, no persisted row) — e.g. call the parser with optional
  `allowed_types=None`/a supporting-subset parse and dispatch only supported types, or catch
  the dedicated unsupported-type error after signature verification and return 2xx. Tests
  cover a valid signature on an unknown type returning 2xx (not 400) with no
  `payment_webhook_events` row, while malformed JSON/signature still returns 400.
- **Atomic webhook protocol (adapter contract):** current `Database.batch()` returns
  `None`, so slice #285 adds an additive `batch_changes(statements) -> list[int]` method
  (LocalDatabase uses `cursor.rowcount`; D1 uses per-statement result change metadata) with
  tests for both adapters (existing callers ignore the return value). Webhook handling then
  runs **one** `batch_changes` per event:
  1. Compute the deterministic pre-batch `base_outcome` from `event_type` +
     `payment_status` + pre-read state without mutating anything; it is the replay fallback
     when `transition_applied = 0`: settlement success on an already `succeeded`+`paid`
     payment/order → `ignored` (duplicate settled success); any other settlement success →
     `needs_review` (mismatch/lost race/conflicting ledger; a concurrent lost race before
     the batch also correctly falls back to needs_review); non-settlement transitions and
     matched no-ops → `ignored` (only marker `transition_applied = 1` upgrades an event to
     `processed`, so a processing event that did apply still replays as processed even if a
     later success supersedes it). Also compute and persist `review_reason` in the same
     insert so every `base_outcome='needs_review'` row has a deterministic non-null reason
     (constraint above), with precedence metadata mismatch → `metadata_mismatch`; conflicting
     #281 ledger (status/amount/currency/event) → `ledger_conflict`; provider amount/currency
     mismatch vs session → `amount_currency_mismatch`; any other
     settlement success (valid settlement OR possible lost race/comp-void race) gets the
     fallback `late_settlement`. If that settlement's marker succeeds (`transition_applied
     = 1`) the final outcome is `processed` and no mirror is inserted; if the marker stays 0
     (lost race/comp-void/terminal) replay/finalize uses `late_settlement` and mirrors it.
     Duplicate already `succeeded`+`paid` with matching metadata/amount/ledger has
     `base_outcome='ignored'` and `review_reason=NULL`; non-settlement rows are
     `ignored`/reason NULL. Replay reads this stored field and never recomputes it from
     later state. The comp/void endpoint's own race mirror uses source `comp_void` reason
     `settlement_race` per its section. `INSERT INTO payment_webhook_events
     (..., provider_event_id, event_type, payment_status, base_outcome, review_reason,
     transition_applied=0, outcome='received')
     ... ON CONFLICT(provider_event_id) DO NOTHING` (never `INSERT OR IGNORE`, which would
     also swallow NOT NULL/CHECK violations) with a fresh event id. Persist the normalized
     `payment_status` from the Checkout Session so `checkout.session.completed` with `paid`
     vs `unpaid` is unambiguous on replay. An insert count of 0 means this provider event
     already exists: if its stored `outcome` is final (`processed`/`ignored`/`needs_review`),
     then when it is `needs_review` idempotently ensure the `payment_review_events` mirror
     row exists (`INSERT ... ON CONFLICT DO NOTHING`) before returning 2xx no-op; if it is
     still `received` (prior delivery crashed before outcome finalize), skip all mutation
     statements and finalize from the stored row:
     `transition_applied = 1` proves this event's guarded batch won → `processed`;
     `transition_applied = 0` proves no mutation committed (the marker and mutations share
     one atomic batch) → persist stored `base_outcome` (so a crashed duplicate settled
     success stays `ignored`, a lost-race settlement stays `needs_review`, and a processing
     event whose marker was set before a later success stays `processed`), and write the
     final outcome + mirror in one atomic batch (below) so a stored final `needs_review` can
     never lack its mirror; every replay branch idempotently ensures the mirror exists.
     Never infer the outcome from final payment/order status alone. Tests cover crash replay between the batch and outcome
     update for both `completed` variants (`paid` and `unpaid`), a duplicate settled success
     crash (ignored), a lost-race settlement (needs_review), and a `processing` event
     superseded by a later `async_payment_succeeded` (processed). Guards below also make
     concurrent duplicates no-ops. When webhook metadata disagrees with the matched session
     (metadata-mismatch path), build the event row with `base_outcome = 'needs_review'` for
     settlement success (including a duplicate on an already succeeded+paid payment/order:
     mismatch always takes precedence over ignored) or `ignored` for non-success, and
     **omit every mutation statement** (session, order, ledger, marker all stay untouched;
     equivalently gate every mutating statement on the metadata-agreement + marker
     predicate so `transition_applied` stays 0); persist a mirror `payment_review_events`
     row for needs_review. Tests assert a metadata-mismatch settlement leaves
     session/order/ledger unchanged while recording the event + review mirror.
  2. Conditional updates use the **transition-source set** in SQL, not one stale pre-read
     status: `open→processing`, `open|processing→succeeded`, `open|processing→failed`,
     `open|processing→expired`, with `amount_cents = ? AND upper(currency) = ?` (normalize Stripe's
     lowercase currency) AND `EXISTS (SELECT 1 FROM orders WHERE id = payment_sessions.order_id AND
     bar_id = ? AND payment_status = 'unpaid')` for settlement/processing transitions, plus
     `NOT EXISTS (SELECT 1 FROM payment_webhook_events WHERE provider_event_id = ? AND id !=
     new_event_id)` and the metadata-agreement predicate (`metadata.payment_session_id` is
     absent or equals the matched `payment_sessions.id`, and `metadata.order_id` is absent
     or equals its `order_id`). First mark the event applied only if its guard matches the
     pre-update row: `UPDATE payment_webhook_events SET transition_applied = 1 WHERE id =
     new_event_id AND outcome = 'received' AND <metadata-agreement> AND EXISTS (SELECT 1 FROM
     payment_sessions ... source-set predicates above ...)`. **Every mutating statement**,
     including the `payment_sessions` UPDATE, is gated on `EXISTS (SELECT 1 FROM
     payment_webhook_events WHERE id = new_event_id AND transition_applied = 1)` plus
     metadata agreement, so a metadata mismatch or lost guard can never move the session.
     For settlement success the guard also requires a ledger-compatible #281 row (authoritative
     money snapshot is `payment_sessions.amount_cents`/`currency`, derived from the order
     snapshot): `NOT EXISTS (SELECT 1 FROM payments p WHERE
     p.order_id = payment_sessions.order_id AND p.bar_id = payment_sessions.bar_id AND
     (p.status != 'unpaid' OR p.amount_cents != payment_sessions.amount_cents OR
     upper(p.currency) != upper(payment_sessions.currency) OR EXISTS (SELECT 1 FROM
     payment_events pe JOIN payments p2 ON p2.id = pe.payment_id WHERE
     p2.order_id = p.order_id AND pe.status = 'paid')))`. An unpaid ledger row with
     mismatched amount/currency is a `ledger_conflict` (needs_review, no mutation).
     Per-statement predicates differ: the **marker UPDATE and the `payment_sessions`
     UPDATE** use the pre-update source-status set plus amount/currency/order-unpaid and
     duplicate/ledger predicates; **subsequent `orders` and #281 ledger statements do not
     re-check the old source status** (the session is already `succeeded`). Instead they are
     gated on `EXISTS (SELECT 1 FROM payment_webhook_events WHERE id = new_event_id AND
     transition_applied = 1)`, `amount_cents = ? AND upper(currency) = ?` where applicable,
     the order still being `unpaid`, and (for settlement success) `EXISTS (SELECT 1 FROM
     payment_sessions WHERE id = payment_session_id AND status = 'succeeded')`. Concretely:
     `UPDATE payment_sessions SET status = ... ...
     WHERE id = ? AND status IN (<source set>) AND <amount/currency/order/ledger guards>`;
     `UPDATE orders SET payment_status = 'paid' ... WHERE id = ? AND bar_id = ? AND
     payment_status = 'unpaid' AND EXISTS (succeeded session + marker)`; when an existing
     #281 `payments` row exists, `UPDATE payments SET status = 'paid' WHERE order_id = ? AND
     bar_id = ? AND status = 'unpaid' AND <marker + succeeded session>` plus matching #281
     `payment_events` insert (`SELECT ... FROM payments WHERE ... status = 'paid' AND
     NOT EXISTS` the status row, marker-gated). Because the ledger-compatibility predicate is
     part of the marker guard, a conflicting ledger leaves `transition_applied = 0` and no
     session/order/ledger partial write commits; settlement outcome is `needs_review` after
     commit. Tests include a pre-existing non-`unpaid` or conflicting ledger row. A mismatch
     skips mutations.
  3. After the batch returns, compute the outcome from **this batch's change counts and
     event type** (never final row status alone): define counts as `insert_count` (event
     insert), `marker_count` (`transition_applied` update), `session_count`
     (`payment_sessions` update), `order_count` (`orders` update), and `ledger_count`
     (combined #281 `payments` update + `payment_events` insert, only when a payments row
     exists). `insert_count == 0` duplicate final → 2xx no-op; for a new event, settlement
     success (`completed` with `payment_status='paid'` or `async_payment_succeeded`) with
     `marker_count == 1 && session_count == 1 && order_count == 1` and (if a payments row
     exists) `ledger_count == 2` → `processed`; settlement success with no winning updates
     on a not-already-`succeeded`+`paid` payment/order (comped/void/cancelled/expired/
     failed/mismatch/lost race/conflicting ledger) → `needs_review`; settlement success
     duplicate on already `succeeded`+`paid` → `ignored`; non-settlement transitions
     (`completed` `payment_status='unpaid'` → `processing`, `async_payment_failed`,
     `expired`) with `marker_count == 1 && session_count == 1` (and no order/ledger update
     required) → `processed`, else `ignored`. **Metadata-mismatch precedence:** if webhook
     metadata disagrees with the matched session, override the count-based result —
     settlement success always finalizes `needs_review` (including a duplicate on an already
     `succeeded`+`paid` payment/order) and non-success finalizes `ignored`, with no state
     mutation; tests include a metadata-mismatched duplicate on an already paid order.
     Persist the final outcome and review mirror in **one atomic batch**:
     `UPDATE payment_webhook_events SET outcome = ? WHERE id = ? AND outcome = 'received'`
     plus, when the outcome is `needs_review`, `INSERT INTO payment_review_events (...) ...
     ON CONFLICT DO NOTHING` (for webhook needs_review rows with source `webhook`), using
     the stored non-null `payment_webhook_events.review_reason` as the mirror `reason`
     (never recomputed from current state, so replay dedupe is stable across crashes/races;
     final needs_review rows always have non-null reason, valid processed settlements never
     insert a mirror). Tests cover crash-after-insert/lost-race replay for each
     review_reason, a concurrent comp/void race, and a valid settlement finalizing
     `processed` with no mirror. A crash before this batch leaves `received`,
     which the next Stripe retry finalizes + mirrors atomically from
     `transition_applied`/`base_outcome` as above — never a second mutation or wrong final
     outcome; a crash after it cannot lose the mirror because both statements share the
     batch, and any stored final `needs_review` replay re-runs the idempotent mirror insert.
     Duplicate `provider_event_id` unique failures are a 2xx no-op; no 5xx/retry loop.

### Admin toggle / kill switch

- `PATCH /api/admin/bar` accepts admin-only boolean `payments_enabled`.
- Enabling returns deterministic errors: **422** when the bar currency is unsupported (fix
  the setting first); **409** when the active payments provider is not configured for the
  environment or the kill switch is active (configuration/state conflict; production
  `PAYMENT_PROVIDER=stripe` requires `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, and a
  valid canonical-origin `PUBLIC_BASE_URL`; `PAYMENT_PROVIDER=stub` with `HOMEBAR_LOCAL_DB`
  set and a non-empty `PAYMENT_PROVIDER_SECRET` in local/test/e2e counts as configured via
  the existing `payments_configured()` seam), or when an existing zero-decimal bar / cross-exponent currency
  change has not been completed via the explicit price re-entry endpoint (below). Toggling
  `payments_enabled` never changes `price_exponent_mode` by itself. `disabled` never
  enables.
- Disabling stops new checkout sessions only; already-paid webhooks continue to be accepted
  and are never hidden.
- `PAYMENTS_KILL_SWITCH=1` blocks new checkout-session creation and, while a bar requires
  payments (`payments_enabled = 1`), queued/guest order creation returns 503. Existing unpaid
  orders remain comp/void-able and webhooks remain accepted for reconciliation.

## Money & currency

- **Server-side source of truth:** immutable `orders.total_cents` plus snapshotted
  `orders.currency`. Client input and Stripe metadata (e.g. `client_reference_id`,
  `metadata.order_id`, `metadata.payment_session_id`) are routing hints only and never set
  the charge amount.
- Webhook `amount_total` must equal the `payment_sessions.amount_cents` and `currency` must match
  after **normalizing case** (uppercase/trim both the stored row's currency and Stripe's
  lowercase webhook currency before comparing; tests include lowercase `usd`/`jpy`
  fixtures). No mismatch mutates the order or payment. For a **settlement-success** event
  (`completed` with `payment_status = 'paid'` or `async_payment_succeeded`) the mismatch is
  recorded in `payment_webhook_events` with `outcome = 'needs_review'` (funds may have been captured
  and must not be hidden as `ignored`). For non-success/ignored events a mismatch is
  recorded with `outcome = 'ignored'`. Final allowed outcomes are
  `processed|ignored|needs_review`; `received` is the internal pending state used by the
  retry-safe webhook protocol until the final outcome is persisted.
- `price_cents` / `total_cents` are smallest-currency-unit integers:
  - 2-decimal currency: `1200` = $12.00; Stripe `unit_amount`/`amount` = `total_cents`.
  - Zero-decimal currency (e.g. JPY, KRW): `500` = ¥500; Stripe `unit_amount`/`amount` =
    `total_cents` (no ×100).
- Phase 3 uses an **explicit table-driven allowlist** (never "anything not zero-decimal"):
  - Supported zero-decimal codes (exponent 0): `JPY`, `KRW`.
  - Supported two-decimal codes (exponent 2): `USD`, `EUR`, `GBP`, `CAD`, `AUD`, `NZD`.
  - Every other code is rejected with 422 for Phase 3 — including all three-decimal ISO
    codes (`BHD`, `IQD`, `JOD`, `KWD`, `LYD`, `OMR`, `TND`), Stripe minor-unit edge cases
    (`MGA`, `MRU`, `ISK`), zero-decimal codes outside the allowlist, and unknown codes.
  - `PATCH /api/admin/bar` rejects changing `currency` while `payments_enabled = 1` unless
    the new code is in this table, and **always rejects any change between exponent groups
    (zero-decimal ↔ two-decimal, e.g. JPY ↔ USD) while `payments_enabled = 1` with 409**
    even if the new code is supported (existing integer prices would otherwise be charged
    at the wrong exponent); enabling payments rejects bars with unsupported currency (422).
    Admin can change currency while payments are disabled, but a cross-exponent change
    atomically sets `price_exponent_mode='legacy_100'` and `price_reentry_pending=1` in the
    same update; enabling remains blocked (409) while `price_reentry_pending=1` or while a
    zero-decimal bar lacks `price_exponent_mode='minor_units'`, until the full-menu
    price-reentry completes. Tests cover enabled USD↔JPY edits rejected 409, persisted
    `price_reentry_pending` blocking enable, and disable → re-entry → re-enable.
  - **Enforced price re-entry endpoint (atomic + auditable):** `PATCH /api/admin/bar`
    cannot flip `price_exponent_mode` with a bare boolean flag. Admin-only bar-scoped
    `POST /api/admin/bar/price-reentry` accepts `{currency, base_menu_version, prices:
    [{drink_id, price_cents}, ...]}` where `price_cents` are explicit integer minor units
    for the target currency, `base_menu_version`/`base_menu_digest` are the
    `bars.menu_version` and SHA-256 digest of the complete current drink price list the
    admin viewed. **DB triggers on `drinks`/`categories` INSERT/UPDATE/DELETE increment
    `bars.menu_version` in the database itself**, so every mutation — staff-session edits in
    `src/routes_staff.py`, admin edits, and even old-Worker SQL during the
    migration-before-deploy window that does not know the column — bumps the version
    without relying on application code. In **one atomic transaction/batch** the server
    verifies: target currency is supported; if `payments_enabled = 1`, changing to a
    currency in a **different exponent group** is rejected 409 (same guard as PATCH;
    cross-exponent changes require disable → re-entry → re-enable); `base_menu_version`
    equals `bars.menu_version` **and** the server-computed current menu digest equals
    `base_menu_digest`; the manifest covers **every** drink for the bar exactly once with
    no foreign/duplicate ids (stale version/digest/incomplete/duplicate/foreign → 409/422
    with no writes). It then updates all `drinks.price_cents` from the manifest (the
    triggers bump `menu_version` once per row), sets `bars.currency`/
    `price_exponent_mode = 'minor_units'`, `bars.price_reentry_pending = 0`,
    `bars.price_reentry_at = now`, and inserts a `price_reentry_events` audit row
    (`actor_admin_id`, from/to currency, base/new menu version read from `bars` after the
    trigger updates in the same transaction, price count, SHA-256 digest of the submitted
    price list, time) in that same atomic batch. Enabling payments on an existing zero-decimal bar or after a
    cross-exponent currency change returns 409 until that completed re-entry exists
    (`price_exponent_mode='minor_units'` and `price_reentry_pending=0`). Tests cover
    incomplete/duplicate/foreign/stale-version/stale-digest manifests rejected without
    writes, concurrent/admin/staff-session menu edits and an **old-Worker-style raw SQL**
    drink update/delete bumping `menu_version` (trigger-enforced) and invalidating the
    manifest, valid full manifest atomically updates every price + mode + pending flag +
    audit row, enabled cross-exponent target 409, and enable blocked until completion.
  - Table-driven tests cover every allowed code, all listed denied codes, and unknown
    codes, and assert Stripe `unit_amount`/`amount` equals `total_cents` for allowed codes
    (no implicit ×100 for exponent-0 currencies).
- In the implementation follow-up, frontend money helpers must support both legacy and
  exponent-aware modes through **one shared option type** rather than silently changing
  existing signatures or inventing two vocabularies: `type MoneyMode = 'legacy_100' |
  'minor_units'` and `{ mode: MoneyMode }` for `formatMoney(cents, currency, { mode })`,
  `formatMoneyAmount(cents, currency, { mode })`, and
  `parseMoneyToMinorUnits(value, currency, { mode })` (plus MenuManager input
  hydration/formatting); default `{ mode: 'legacy_100' }` preserves today's behavior. `mode`
  is the persisted bar/order value (not `payments_enabled`); `legacy_100`
  preserves today's `/100` behavior, while `minor_units` uses the currency-exponent allowlist
  (`JPY` 500 → `¥500`). Bar payloads/API responses expose `price_exponent_mode`; order
  responses expose the order snapshots `orders.currency` + `orders.price_exponent_mode`
  (NULL legacy rows resolve to `legacy_100`), and order views use those snapshots rather
  than the current bar values.
  Every existing money/order display caller must be migrated to the shared
  `{ mode }` helpers: `frontend/src/pages/GuestOrdersPage.tsx` (remove duplicate hard-coded
  `/100` `formatPrice`; order/item totals use order snapshots `currency` +
  `price_exponent_mode`), `frontend/src/GuestMenu.tsx` (guest menu/cart uses the bar's
  current `currency` + `price_exponent_mode`, while the placed-order confirmation uses the
  `POST /api/bars/{slug}/orders` response's `currency` + `price_exponent_mode` snapshots,
  not `menu.bar.currency`), `frontend/src/pages/StaffQueuePage.tsx`
  and `frontend/src/pages/AdminOrdersPage.tsx` (order totals use order snapshots), and
  `frontend/src/MenuManager.tsx` (hydrates/saves with the bar's persisted
  `price_exponent_mode` and the shared parser instead of `/100`/`*100`). Tests cover both
  modes and JPY/KRW menu price create/edit (minor_units `500` persists `price_cents = 500`
  and rehydrates `500`; legacy remains `/100`), JPY display in guest menu/cart, staff queue,
  admin history, and GuestOrdersPage (`¥500` renders for `500`, historical orders keep their
  snapshot mode after bar mode change), and toggling `payments_enabled` without completed
  re-entry leaves display unchanged (plus `money.test.ts` zero-decimal formatting).
- **Existing zero-decimal bars and currency-exponent changes:** bars can already store
  `JPY`/`KRW` while today's UI parsed/formatted with `/100`, so historical stored
  `price_cents`/`total_cents` cannot be safely auto-converted by a migration (intent is
  ambiguous). Existing bars stay `price_exponent_mode = 'legacy_100'` and behavior while
  `payments_enabled = 0` is unchanged. Enabling payments on an existing bar whose currency is
  zero-decimal, or on a bar whose currency was changed across exponent groups, requires an
  explicit admin confirmation/re-entry flow via `PATCH /api/admin/bar` with
  a full-menu `POST /api/admin/bar/price-reentry` manifest (explicit minor-unit prices for
  every drink, audited) that flips `price_exponent_mode` to `minor_units`; `payments_enabled`
  cannot become 1 and the mode cannot flip without that completed re-entry (409/422
  otherwise). Toggling `payments_enabled` alone never changes the mode. Tests cover existing zero-decimal data remaining legacy while
  disabled, enable blocked without confirmation, mode persisted after confirmation, orders
  snapshotting the mode, and cross-exponent currency changes. Existing currency values remain
  readable but never silently charged at 100x under the misparsed interpretation.

## Idempotency & webhook security

- **Checkout idempotency:** Checkout creation uses a server-derived `Idempotency-Key` header
  `checkout:{order_id}:{payment_session_id}` (the per-attempt `payment_sessions.id`, never
  #281 `payments.id`), stored uniquely in `payment_sessions.idempotency_key`. The partial
  unique index `idx_payment_sessions_one_active` prevents concurrent double sessions; retries
  while an existing session is open/unexpired return the same session; stale `open` rows are
  expired on demand and stuck `creating` rows reuse the same `payment_session_id`/key (see
  Guest checkout session); a fresh attempt after terminal failure/expiry inserts a new row
  with a new id/key.
- **Webhook verification:** read the raw request body **before** JSON parsing. Parse the
  `Stripe-Signature` header (`t=`, one or more `v1=` values), compute HMAC-SHA256 over
  `"{t}.{raw_body}"` with `STRIPE_WEBHOOK_SECRET` using stdlib `hmac`/`hashlib`, and
  compare in constant time (`hmac.compare_digest`). Reject missing/malformed signatures, no
  matching `v1`, or timestamps outside ±300 seconds with 400.
- **Replay/dedupe:** every processed/matched webhook event stores
  `payment_webhook_events.provider_event_id` (unique); a duplicate returns 2xx with no state change.
  The event insert and conditional state change happen atomically via the new
  `batch_changes()` protocol above. Unknown/unmatched event types are acknowledged 2xx
  without persisting (see Webhook); matched no-op events are persisted with
  `outcome = 'ignored'`/`needs_review` as defined there.
- **Logging:** never log raw webhook bodies, signatures, secret/publishable keys, guest
  tokens, card data, or payment details.

## Secrets & environment bindings

Exact names (only documented here; this ticket adds none):

| Name | Kind | Purpose |
|---|---|---|
| `PAYMENT_PROVIDER` | Worker var | `stub` \| `stripe` \| `disabled`; default `disabled`, production `stripe`, `stub` (shipped #282 seam) only in local/test/e2e with `HOMEBAR_LOCAL_DB` set and a non-empty secret |
| `PAYMENT_PROVIDER_SECRET` | Worker secret | Shipped #282 credential for the local/test `stub` provider; required non-empty for `stub`, never used for `stripe`, never logged/returned |
| `STRIPE_SECRET_KEY` | Worker secret | Server-side Stripe API key (never exposed to the browser) |
| `STRIPE_WEBHOOK_SECRET` | Worker secret | Webhook signing secret for `Stripe-Signature` verification |
| `PAYMENTS_KILL_SWITCH` | Worker var | `1` blocks new checkout sessions (and queued order creation while a bar requires payments) |
| `PAYMENTS_RECONCILE_MINUTES` | Worker var | Processing reconciliation + expire-retry cadence in minutes (default 15); invoked by the Cloudflare Cron Trigger/opportunistic read hook |
| `PUBLIC_BASE_URL` | Worker var | Canonical origin used to build `success_url`/`cancel_url`; never trust the `Host` header |

- No `STRIPE_PUBLISHABLE_KEY` and no Stripe.js in Phase 3 (hosted Checkout only).
- Missing or invalid provider configuration fails closed with 503; production never falls
  back to `stub`. The shipped `StubPaymentProvider` counts as configured only in
  local/test/e2e (`PAYMENT_PROVIDER=stub` with `HOMEBAR_LOCAL_DB` set + non-empty
  `PAYMENT_PROVIDER_SECRET`, or an injected test provider), and satisfies the admin enable
  check there so the toggle flow is testable without Stripe secrets.

## Test-mode & stub-provider strategy

- Define a small provider interface with two implementations:
  - `StripeProvider`: direct HTTPS REST calls to Stripe (no Stripe SDK; Workers/Pyodide
    safe).
  - `StubPaymentProvider` (shipped #282, provider id `stub`; method signature extended in
    follow-up slices): **no outbound network calls** and no real provider calls. Its webhook
    verifier uses the same `Stripe-Signature` format with a fixed non-secret local signing
    value (`PAYMENT_PROVIDER=stub` is allowed only with `HOMEBAR_LOCAL_DB` set + non-empty
    `PAYMENT_PROVIDER_SECRET` or an injected test provider), so tests and Playwright can
    sign/send stub webhooks without any Stripe secrets; `STRIPE_WEBHOOK_SECRET` is never
    required or read in stub mode, and the stub secret is never accepted when
    `PAYMENT_PROVIDER=stripe`.
- **Provider adapter contract (extended from shipped #282):**
  `create_checkout(*, order_id, payment_session_id, amount_cents, currency,
  idempotency_key, success_url, cancel_url, metadata) -> {provider_session_id,
  checkout_url, expires_at}`; `expire_session(provider_session_id) -> void/404/400`;
  `retrieve_session(provider_session_id) -> {status, payment_status, payment_intent_status,
  amount_cents, currency}` for reconciliation, where `status` is the Checkout Session status
  and `payment_intent_status` is the expanded PaymentIntent status
  (`requires_payment_method|requires_confirmation|requires_action|processing|succeeded|
  canceled`). Stripe uses the Checkout Session id (`cs_...`) as
  `provider_session_id`; `StubPaymentProvider` must return a provider session id unique per
  `payment_session_id` (e.g. `stub_cs_{payment_session_id}`, URL
  `stub://checkout/{payment_session_id}`, deterministic expiry, metadata echoed), and
  reusing the same `idempotency_key` returns the same session while a fresh attempt
  (`payment_session_id`) gets a distinct provider session id/URL. Tests cover two attempts
  after expiry/failure having distinct provider ids, webhook lookup resolving each attempt,
  and stub idempotent retries.
- CI, pytest, and Playwright e2e run only with `StubPaymentProvider` (`PAYMENT_PROVIDER=stub` or an
  injected test provider). Unit tests cover signature verification with locally generated
  HMAC fixtures, replay/dedupe, idempotent checkout creation, amount/currency mismatch
  rejection, and comp/void transitions without network access.
- Production never falls back to stub and makes no provider calls while
  `payments_enabled = 0` (or `PAYMENT_PROVIDER=disabled`).

## Staff comp/void rules

- Extend the shipped #286 endpoint `POST /api/staff/orders/{order_id}/payment`
  (`{action: "comp"|"void", reason?}`); both actions require `payment_status = 'unpaid'`
  (otherwise 409). Run **one** guarded `batch_changes` call: (a) claim insert
  `INSERT INTO payment_action_events (id = fresh action_event_id, ...) SELECT ... WHERE
  EXISTS (SELECT 1 FROM orders WHERE id = ? AND bar_id = ? AND payment_status = 'unpaid'
  [AND for void: status IN ('pending','accepted','preparing','cancelled')])
  AND NOT EXISTS (SELECT 1 FROM payment_action_events WHERE order_id = ?)
  AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.order_id = ? AND p.bar_id = ? AND
  (p.status != 'unpaid' OR EXISTS (SELECT 1 FROM payment_events pe WHERE pe.payment_id =
  p.id AND pe.status = <target>)))` — this unique id is the proof marker for this request;
  every later statement is gated on `EXISTS (SELECT 1 FROM payment_action_events WHERE id =
  action_event_id)`;
  (b) `UPDATE orders SET payment_status = <target>, updated_at = ? WHERE id = ? AND bar_id = ?
  AND payment_status = 'unpaid' [AND for void: status IN
  ('pending','accepted','preparing','cancelled')] AND EXISTS (... action_event_id)`;
  (c) void's order cancel/audit: `UPDATE orders SET status = 'cancelled' WHERE id = ? AND
  status IN ('pending','accepted','preparing') AND EXISTS (... action_event_id)` (no-op for a
  legacy already-`cancelled` row) plus `INSERT INTO order_events (... 'cancelled' ...)
  SELECT ... WHERE EXISTS (... action_event_id) AND EXISTS (SELECT 1 FROM orders WHERE id = ?
  AND status = 'cancelled') AND NOT EXISTS (SELECT 1 FROM order_events WHERE order_id = ? AND
  status = 'cancelled')` (never duplicates the legacy cancelled event); (d) active session cancel
  `UPDATE payment_sessions SET status = 'cancelled' ... WHERE order_id = ? AND status IN
  ('creating','open','processing') AND EXISTS (... action_event_id)` (never cancel a
  `succeeded` session); and (e) when a #281 `payments` row exists, conditional
  `UPDATE payments SET status = <target> WHERE order_id = ? AND bar_id = ? AND status =
  'unpaid' AND EXISTS (... action_event_id)` plus its `payment_events` status insert
  (`SELECT ... FROM payments WHERE ... status = <target> AND EXISTS (... action_event_id)
  AND NOT EXISTS` the status row). Inspect the batch's change counts **after** commit: if
  the claim insert matched 0, no other statement applied; re-read the order/payment and return
  409 if already paid/comped/void/cancelled/status-ineligible/duplicate action, or insert a
  `payment_review_events` row (`source='comp_void'`, `reason='settlement_race'`) if a
  settlement webhook won the race (never overwrite a terminal `paid` order or cancel a
  succeeded payment). Add race tests for webhook-success vs comp/void, duplicate comp/void,
  and void vs concurrent status advance to `served`; also test the review row's admin
  query/resolution path.
- Any active staff session (`bartender` or `server`) or admin may comp an `unpaid` order
  (`unpaid → comped`; the order stays active in the queue) or void it (`unpaid → void`; the
  order is also cancelled from `pending|accepted|preparing`, and any active payment in
  `creating|open|processing` becomes `cancelled` so a late success webhook records
  `needs_review`). `void` returns 409 when the order status is not
  `pending|accepted|preparing|cancelled`. For a **legacy already-`cancelled` unpaid order**
  (reachable before this ADR while #282 stub mode and PATCH cancel did not check payment
  status), the shipped payment endpoint with `{action: "void"}` is the recovery path: it records the `payment_status='void'` transition
  + `payment_action_events` audit and cancels/expires active payments without changing the
  already-`cancelled` order status or duplicating `order_events`; tests cover this legacy
  row. In the batch guards, `cancelled` is accepted only in that recovery case: the claim
  insert/audit/ledger updates run while the order-status cancel/order_events statements
  no-op because the order is already cancelled.
- **Existing queue cancel path:** `PATCH /api/staff/orders/{order_id}`
  (`pending|accepted|preparing -> cancelled`) remains the queue's cancel action. For **every
  order with `payment_status = 'unpaid'` regardless of the current bar flag**, that cancel
  is rejected with 409 pointing to `POST /api/staff/orders/{order_id}/payment` with
  `{action: "void"}`, so an unpaid
  order can never be cancelled without a payment/audit transition and remain payable (this
  also covers unpaid orders that outlive `payments_enabled` being turned off). Cancelling a
  `comped` or `not_required` order via PATCH stays allowed (`payment_status` unchanged).
  Because checkout requires a non-cancelled order status, a cancelled order can never
  create a Checkout Session.
- **Void audit row:** a void that also cancels the order inserts the `order_events` row
  (`status = 'cancelled'`, `actor_role` = staff/admin role) in the same atomic batch as the
  orders/payments/payment_sessions/payment_action_events writes so guest `status_history`
  remains complete.
- **Comp/void stop collection at the provider:** on comp or void, atomically transition any
  non-terminal payment (`creating|open|processing`) to `cancelled` and set
  `provider_expire_pending = 1` **only when the payment has an `open` provider session with a
  non-empty `provider_session_id`** (a `processing` row whose Checkout Session already
  completed cannot be expired; clear/do not set the flag for those). A `creating` row with no
  session id yet is cancelled now; if its in-flight provider call later returns a session id,
  the creating-recovery response write records that id on the cancelled row and sets
  `provider_expire_pending = 1` before best-effort expiring (see Guest checkout session).
  Then best-effort call Stripe's `POST /v1/checkout/sessions/{id}/expire` for those open
  sessions. On pending creation/reset set `expire_attempts = 0`,
  `expire_next_attempt_at = now`, and `expire_first_failed_at = NULL`; maintenance
  (Cron Trigger/opportunistic pass) claims `provider_expire_pending = 1 AND
  expire_next_attempt_at <= now` rows and calls expire:
  - success or `404` (already expired/gone) → clear `provider_expire_pending`,
    `expire_next_attempt_at`, `expire_first_failed_at`, and `expire_last_error_code`; **no**
    review row.
  - non-retryable `400` / invalid session id → clear the flag/next-attempt/first-failed
    fields and insert one `payment_review_events` row (`source='expire'`,
    `reason='expire_failure'`) for owner reconciliation.
  - retryable failure/timeout/429/5xx → increment `expire_attempts`, set
    `expire_first_failed_at = COALESCE(expire_first_failed_at, now)`, store only a bounded
    HTTP status/code in `expire_last_error_code` (never secret/raw response), and set
    `expire_next_attempt_at = now + min(60 * 2^expire_attempts, 3600)` seconds. After the
    bounded cap (`expire_attempts >= 8` or `now - expire_first_failed_at >= 24 hours`)
    clear the flag/next-attempt/first-failed fields and insert the `expire_failure` review
    row instead of retrying forever.
  Tests cover persisted attempt/next-time/first-failed backoff, success/404 clearing with
  no review, non-retryable-400 clearing + review, retryable failures backing off, and
  attempt/time cap exhaustion.
  A late settlement success is still recorded as `needs_review` in `payment_webhook_events` and
  mirrored in `payment_review_events` and can never mark the order paid automatically.
- `paid` is terminal in Phase 3: there is no refund path; cancelling/voiding a `paid` order
  with `total_cents > 0` is rejected with 409 and deferred to a refund follow-up. Zero-total
  orders are created `paid` with no payment row and no money moved, so they are **exempt**:
  staff may cancel them via the existing PATCH cancel path (`payment_status` stays `paid`).
  **Legacy zero-total unpaid orders:** slice 1's idempotent backfill/fixup normalizes any
  pre-existing `payment_status='unpaid' AND total_cents = 0` row so they are not stuck
  behind checkout/PATCH-unpaid guards, with no provider call: if no #281 `payments` row
  exists, set `orders.payment_status='paid'`; if a #281 `payments`/`payment_events` row
  exists (shipped `create_payment` allows `amount_cents=0`), atomically set the order and
  `payments.status='paid'` and append the matching `payment_events` `paid` row (idempotent,
  no duplicate status event). Tests cover both legacy zero-total shapes (no ledger row and
  existing #281 ledger row), PATCH-cancellable after fixup, mirror invariant preserved, and
  never sent to checkout/provider.
- Every comp/void appends one `payment_action_events` row (`from_status`, `to_status`,
  `actor_role`, action, bounded reason, timestamp; DDL owned by #286) and is bar-scoped
  (cross-bar looks like 404); when a #281 `payments` row exists, the same batch also updates
  its status and appends the corresponding `payment_events` row.

## Rollout & human gates

- **Human acceptance gate (complete):** the owner accepted ADR 0025 in a comment on issue
  #280 on 2026-12-28; follow-up implementation issues must reference ADR 0025.
- **No live charges until explicitly approved:** owner alone sets production
  `STRIPE_SECRET_KEY` / `STRIPE_WEBHOOK_SECRET`, validates against Stripe test mode, and
  then enables `payments_enabled` / clears `PAYMENTS_KILL_SWITCH` (the rollout gate). The
  MVP `constraint:no-live-payments` stays active until that approval.
- Agent PRs implement only against `StubPaymentProvider` and never touch production secrets
  or configuration.

## Non-goals

- Live charges, provider code, secrets, or migrations in issue #280 itself.
- Refunds (including paid-order cancellation), tips, tabs, partial/split payments,
  subscriptions, saved cards, customer accounts.
- Stripe Connect / per-bar payouts, Stripe Terminal hardware readers, multiple providers.
- Storing card data or PII in Opentap.
- Editing `docs/GOALS.md` or `goal:*` nodes in `docs/kb/graph.json`.

## Consequences

- Implementation can proceed in small, independently testable slices using hosted Checkout
  and the stub provider, with no frontend Stripe dependency.
- `orders` gains `currency`/`price_exponent_mode` snapshots, `bars` gains
  `price_exponent_mode`/`price_reentry_at`/`price_reentry_pending`/`menu_version`, and four
  new tables are added (`payment_sessions`, `payment_webhook_events`,
  `payment_review_events`, `price_reentry_events`); existing behavior while
  `payments_enabled = 0` is unchanged.
- Refunds and per-bar payouts remain explicit follow-ups requiring owner decisions.
- The graph records this as an **accepted** decision linked to `cap:stripe-payments`
  (`later_phase`); it does not change any goal node.

## Test plan requirements

Follow-up specs must include fail-before/pass-after coverage for at least:

- **Expire retry:** persisted `expire_attempts`/`expire_next_attempt_at`/
  `expire_first_failed_at` backoff; success/404 clears with no review; non-retryable 400 +
  attempt/time-cap exhaustion clear and insert `payment_review_events`; retryable
  timeout/429/5xx back off; never expiring `succeeded`.
- **Reconciliation:** bounded `processing` reconciliation provider-status query applies
  guarded success/failure, records `payment_review_events` on amount/currency mismatch and
  provider ambiguity, and is idempotent on repeated runs.
- **Leases/races:** stale `open` expiry recovery and concurrent stale-open checkouts,
  `creating` 60s lease claim/re-drive with `202` + `Retry-After` losers, in-flight comp/void
  vs provider create returning 409, and webhook/checkout/comp-void races above.
- **Runtime kill switch:** with `PAYMENTS_KILL_SWITCH=1`, new checkout sessions and
  payments-enabled order creation return 503, disabled-bar order creation still works, and
  webhooks still reconcile existing payments; clearing the switch restores both.
- **Webhook transport:** route returns 413 for oversized bodies, 503 when the webhook secret
  or provider is not configured, 400 for malformed JSON/UTF-8/signature/expired timestamp,
  and 2xx no-op for unknown/unmatched valid-signature events; tests assert bodies/secrets
  are never logged.
- **Webhook auth/unmatched:** a valid-signature event of a known or unknown type whose
  provider session/order maps to no Opentap row returns 2xx and creates zero
  `payment_webhook_events`/`payment_review_events` rows; malformed-signature/JSON still
  returns 400; metadata-mismatch settlement persists event + review with no mutation.
- **Payment-review authz:** `GET/PATCH /api/admin/payment-reviews` reject unauthenticated
  (401) and staff/non-admin sessions (401/403), bar-scope admin reads/writes, and return
  404 for cross-bar review ids; replay-after-resolution and reconcile-retry dedupe tests.
- **Staff walk-up checkout:** future `POST /api/staff/orders/{order_id}/checkout-session`
  requires active staff/admin session, bar-scopes (cross-bar 404), reuses/creates sessions
  with the same amount/currency/idempotency/stale-open rules as guest checkout.
- **Admin/cancel flows:** admin enable/disable, unsupported currency 422, provider
  misconfig/kill switch 409, the full-menu `POST /api/admin/bar/price-reentry` endpoint
  (incomplete/duplicate/foreign manifest 422, valid manifest updates all prices and flips
  persisted `price_exponent_mode`/`price_reentry_at`), toggling `payments_enabled` without
  changing mode, PATCH cancel of `unpaid`
  returning 409 pointing to void, positive-total `paid` cancel 409, zero-total `paid` cancel
  allowed.
- **Acceptance gate & order-status:** with `payments_enabled=0` orders stay `not_required`
  and accept normally; with `payments_enabled=1` unpaid orders are rejected at acceptance
  while `paid`/`comped` and legacy `not_required` are accepted regardless of the current bar
  flag; order status transitions (`pending→accepted→preparing→ready→served`, cancel allowed
  only from `pending|accepted|preparing`, invalid → 409) remain unchanged; checkout rejects
  `cancelled`/`served` orders, and legacy already-`cancelled` unpaid orders resolve through
  the payment endpoint's void action (payment becomes void, status stays cancelled, no
  duplicate `order_events`).

## Follow-up implementation slices

The follow-up work maps onto the existing Phase 3 issues; extend an existing spec before
building if its current slice is narrower than this ADR:

1. **Schema + order currency snapshot** — **#281**: migration for `payment_sessions`
   (including expire retry columns), `payment_webhook_events`, `payment_review_events`,
   and `price_reentry_events` (all columns/indexes in this ADR), `orders.currency` +
   `bars.price_exponent_mode`/`bars.price_reentry_at`/`bars.price_reentry_pending`/
   `bars.menu_version` + `orders.price_exponent_mode` (+ `provider_expire_pending` if not
   already added), indexes, backfill/fixup (including legacy zero-total unpaid → paid),
   and state machine; `LocalDatabase.apply_migrations` tracking in `schema_migrations` with
   new-DB/reopen/legacy/failed-migration tests so the `ALTER TABLE` runs once locally; update
   every order-insert path (`scripts/seed_demo.py`, test fixtures) to populate the currency
   snapshot; extend `src/payments.py` to own the order-snapshot ledger helpers (create/ensure
   + shared guarded transition) while keeping existing #281 APIs/tests compatible; read
   fallback `COALESCE(orders.currency, bars.currency)` plus post-deploy NULL backfill test.
2. **Provider extension on shipped #282 seam** — **#282**: retain `StubPaymentProvider`,
   `PAYMENT_PROVIDER`/`PAYMENT_PROVIDER_SECRET`, `payments_configured()`, and admin toggle;
   add `StripeProvider`, signature verification/idempotency/mismatch/replay helpers, Stripe
   secret config, `PAYMENTS_KILL_SWITCH`, provider status-query/expire client methods and
   reconciliation/expire-maintenance helpers, and extend `payments_configured`/existing
   tests/KB (no parallel provider settings).
3. **Order creation & acceptance gating** — **#281/#282**: `payments_enabled` order paths
   (unpaid vs zero-total vs not_required), order-keyed acceptance gate, zero-total cancel
   exemption.
4. **Guest + staff walk-up checkout session API + pay/status UI** — **#283 + #284**:
   guest checkout endpoint and the staff `POST /api/staff/orders/{order_id}/checkout-session`
   endpoint sharing the same checkout helper (staff/admin auth, bar-scoping, cross-bar 404,
   same amount/currency/idempotency/stale-open rules) — ensuring the #281 ledger row
   atomically from order snapshot, using `payment_session_id` per attempt;
   creating/processing/stale-open recovery including provider-response recording on
   cancelled rows, provider return + polling UI, exponent-aware `formatMoney`/parser
   (GuestOrdersPage, MenuManager) with JPY/KRW tests; **#283** owns the Cloudflare Cron
   Trigger scheduled entrypoint (`src/worker.py`/`wrangler.jsonc`,
   `PAYMENTS_RECONCILE_MINUTES`) that runs bounded `processing` reconciliation and
   `provider_expire_pending` retries + writes their review rows;
   **#287** adds deterministic stub-provider Playwright coverage and the flag-off
   regression (and UI validation/screenshots per AGENTS.md rule 11).
5. **Webhook endpoint + payment-review API** — **#285**: verify, dedupe, `payment_status`
   mapping (paid vs processing vs async success/failure/expired), atomic conditional state
   updates using the shared `src/payments.py` ledger transition helper and
   transition_applied replay marker, needs-review/unmatched-event handling + idempotent
   `payment_review_events` mirroring, and the admin-only bar-scoped
   `GET/PATCH /api/admin/payment-reviews` endpoints (`_require_admin`) with replay-after-
   resolution tests.
6. **Staff comp/void extensions + queue UI** — **#286**: extend the shipped
   `POST /api/staff/orders/{order_id}/payment` endpoint and `record_order_payment_action`
   helper (roles/audit/ledger sync already shipped) with void order cancellation/audit,
   provider session cancel/expire (including in-flight creating race), paid-order 409
   (zero-total exempt), PATCH cancel → payment endpoint reconciliation, legacy
   cancelled-unpaid recovery, event-backed review mirroring, plus staff UI controls.
7. **Admin payments settings + payment-review UI + rollout/exit** — **#284** (walk-up
   checkout link/QR and pay UI surfaces, admin payment-review list/resolve/ignore UI) and
   **#288** (owner Stripe test-mode validation, secrets, kill-switch rehearsal, payment-
   review ops digest surfacing, human live-mode gate, and Phase 3 exit review).
