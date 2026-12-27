# 0024 — Phase 3 guest payments design: Stripe Checkout, schema, webhooks, comp/void

**Status:** Proposed (pending human owner acceptance; issue #280)

> Proposed design for review. No provider code, migrations, secrets, or live charges exist
> until the human owner accepts this ADR in a comment on issue #280 and follow-up
> implementation issues reference ADR 0024.

## Context

G5 made Homebar payments-ready without moving money: `bars.payments_enabled = 0`,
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

4. **The webhook is the source of truth.** Success/cancel redirect URLs are UX only; order
   payment state changes only when a verified Stripe webhook is processed.

## Proposed schema

Proposed and **not migrated in this ticket** — a follow-up implementation spec adds an
append-only migration. Tables and indexes use `CREATE TABLE IF NOT EXISTS` / `CREATE INDEX
IF NOT EXISTS`, but SQLite `ALTER TABLE ... ADD COLUMN` is not idempotent and
`LocalDatabase.apply_migrations` (`src/local_db.py`) re-executes every `*.sql` file on each
startup (`scripts/seed_demo.py` reopens an existing DB). Slice 1 therefore also makes
`LocalDatabase.apply_migrations` track applied filenames in
`schema_migrations(name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)` and skip files already
recorded there (D1 already tracks applied migrations separately; existing migrations are
`IF NOT EXISTS`-safe, so the first tracked run on a legacy local DB can re-apply them safely
and then record them). The `orders.currency` `ALTER` and backfill then run exactly once on
both local SQLite and D1.

```sql
CREATE TABLE IF NOT EXISTS payments (
  id TEXT PRIMARY KEY,
  bar_id TEXT NOT NULL REFERENCES bars(id),
  order_id TEXT NOT NULL REFERENCES orders(id),
  provider TEXT NOT NULL,                      -- 'stripe'
  provider_session_id TEXT UNIQUE,             -- Stripe Checkout Session id
  provider_payment_intent_id TEXT,
  amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
  currency TEXT NOT NULL,                      -- 3 uppercase letters, e.g. 'USD', 'JPY'
  status TEXT NOT NULL,                        -- creating|open|processing|succeeded|failed|expired|cancelled
  idempotency_key TEXT UNIQUE,
  checkout_url TEXT,
  expires_at TEXT,
  paid_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payment_events (
  id TEXT PRIMARY KEY,
  bar_id TEXT NOT NULL REFERENCES bars(id),
  payment_id TEXT REFERENCES payments(id),
  order_id TEXT REFERENCES orders(id),
  source TEXT NOT NULL,                        -- stripe_webhook|staff
  provider_event_id TEXT UNIQUE,               -- unique for webhook dedupe; NULL for staff events
  event_type TEXT NOT NULL,
  amount_cents INTEGER,
  currency TEXT,
  actor_role TEXT,
  outcome TEXT NOT NULL,                       -- processed|ignored|needs_review
  created_at TEXT NOT NULL
);

-- Proposed snapshot column on orders (from bars.currency at order creation).
-- Run exactly once via tracked migrations (see note above), then backfill existing rows.
ALTER TABLE orders ADD COLUMN currency TEXT;
UPDATE orders SET currency = (SELECT b.currency FROM bars b WHERE b.id = orders.bar_id)
WHERE currency IS NULL;

CREATE INDEX IF NOT EXISTS idx_payments_order ON payments(order_id, created_at);
CREATE INDEX IF NOT EXISTS idx_payments_bar_status ON payments(bar_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_one_active
  ON payments(order_id) WHERE status IN ('creating', 'open', 'processing');
CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_one_succeeded
  ON payments(order_id) WHERE status = 'succeeded';
CREATE INDEX IF NOT EXISTS idx_payment_events_order ON payment_events(order_id, created_at);
CREATE INDEX IF NOT EXISTS idx_payment_events_bar ON payment_events(bar_id, created_at);
```

Notes:

- `orders.currency` is a per-order snapshot so later edits to `bars.currency` can never
  change what an existing order owes. New orders copy `bars.currency` at creation; the
  implementation migration backfills existing rows.
- `idx_payments_one_active` prevents two concurrent open Checkout Sessions for one order;
  `idx_payments_one_succeeded` guarantees at most one succeeded payment per order.
- `payment_events.provider_event_id` is `UNIQUE` so Stripe retries are deduplicated;
  staff comp/void rows leave it `NULL` (`source = 'staff'`, `actor_role` set).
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
- Zero-total orders skip Checkout and are created `paid` directly, with no `payments` row.
  They may still be cancelled through the existing staff cancel path (see Staff comp/void
  rules), because no money moved; `payment_status` stays `paid`.
- The staff queue may show `unpaid` orders, but advancing an order to `accepted` is allowed
  only when `payment_status` is `paid` or `comped` (otherwise 409). Staff can comp or void an
  unpaid order.
- A delayed payment method leaves the order `unpaid` while its payment is `processing`; the
  order becomes `paid` only when funds settle, never on `checkout.session.completed` alone.

**`payments.status`**

- `creating → open | failed`
- `open → processing | succeeded | failed | expired | cancelled`
- `processing → succeeded | failed`
- Any non-terminal payment (`creating`, `open`, `processing`) → `cancelled` on staff void.
- `processing` is entered only by `checkout.session.completed` with
  `session.payment_status = 'unpaid'`; the order stays `unpaid` until
  `async_payment_succeeded` or `async_payment_failed`.
- Terminal states (`succeeded`, `failed`, `expired`, `cancelled`) are immutable.
- Already-terminal payments ignore later webhooks: the event is recorded with
  `outcome = 'ignored'` and nothing mutates (except the late-success case below).
- A late success webhook for a `comped`/`void` order or a `cancelled` payment is recorded in
  `payment_events` with `outcome = 'needs_review'` and does **not** mutate the order or
  payment (reconciliation for the owner; no automatic refund).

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
  `{"payment_id", "provider": "stripe", "checkout_url", "expires_at", "amount_cents", "currency"}`.
- Derives `amount_cents` from `orders.total_cents` and `currency` from the order/bar
  snapshot; creates (or reuses) a single open Checkout Session for the order. Retries while
  an existing session is `open` and unexpired return that same session.
- **Stale active payment:** before inserting a new payment, if the order's active payment is
  `open` with `expires_at <= now`, atomically transition it to `expired` (`UPDATE payments
  SET status = 'expired' WHERE id = ? AND status = 'open' AND expires_at <= ?`) and then
  create the new payment. This unblocks `idx_payments_one_active` when a
  `checkout.session.expired` webhook is delayed or missed; the later webhook is a no-op.
- **Creating recovery:** insert the `payments` row first as `creating` with idempotency key
  `checkout:{order_id}:{payment_id}`, then call the provider with that `Idempotency-Key`; on
  success update the row to `open` with session id, URL, and `expires_at`; on a definitive
  provider error mark it `failed`. If a request times out or crashes while `creating`,
  retries reuse that same `creating` row and the same `Idempotency-Key` (Stripe returns the
  same Checkout Session instead of creating a second one). A concurrent request that loses
  the `idx_payments_one_active` race re-reads and reuses the active row. Only after the
  provider definitively reports failure (or the idempotency key is no longer retryable) may
  `creating` move to `failed` to allow a fresh payment row.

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
  - `checkout.session.expired` → payment `open -> expired`; the order stays `unpaid`.
  - Any other event type, already-terminal payment no-op, or amount/currency mismatch →
    record the event with `outcome = 'ignored'` (or `needs_review` for the late-success case
    in the state machines) and mutate nothing.
- Return 2xx for valid-signature duplicate or unknown events (no state change), 400 for
  invalid/expired signatures or malformed payloads, 413 for oversized bodies, and 503 when
  the webhook secret or provider is not configured.
- On a state-changing event, records a `payment_events` row and updates `payments.status`
  and `orders.payment_status` atomically in one DB batch.

### Admin toggle / kill switch

- `PATCH /api/admin/bar` accepts admin-only boolean `payments_enabled`.
- Enabling returns 409 or 422 when the active payments provider is not configured for the
  environment (production `PAYMENTS_PROVIDER=stripe` requires `STRIPE_SECRET_KEY` and
  `STRIPE_WEBHOOK_SECRET`; `PAYMENTS_PROVIDER=mock` in local/test/e2e counts as configured),
  when the bar currency is unsupported, or when the kill switch is active. `disabled` never
  enables.
- Disabling stops new checkout sessions only; already-paid webhooks continue to be accepted
  and are never hidden.
- `PAYMENTS_KILL_SWITCH=1` blocks new checkout-session creation and, while a bar requires
  payments (`payments_enabled = 1`), queued/guest order creation returns 503. Existing unpaid
  orders remain comp/void-able and webhooks remain accepted for reconciliation.

## Money & currency

- **Server-side source of truth:** immutable `orders.total_cents` plus snapshotted
  `orders.currency`. Client input and Stripe metadata (e.g. `client_reference_id`,
  `metadata.order_id`, `metadata.payment_id`) are routing hints only and never set the
  charge amount.
- Webhook `amount_total` and `currency` must match the `payments` row (`amount_cents`,
  `currency`); a mismatch is recorded in `payment_events` with `outcome = 'ignored'` (the
  only allowed outcomes are `processed|ignored|needs_review`) and no order or payment
  mutation.
- `price_cents` / `total_cents` are smallest-currency-unit integers:
  - 2-decimal currency: `1200` = $12.00; Stripe `unit_amount`/`amount` = `total_cents`.
  - Zero-decimal currency (e.g. JPY, KRW): `500` = ¥500; Stripe `unit_amount`/`amount` =
    `total_cents` (no ×100).
- Phase 3 supports only ISO 4217 0-decimal and 2-decimal currencies. Documented zero-decimal
  list for validation: `BIF, CLP, DJF, GNF, JPY, KMF, KRW, PYG, RWF, UGX, VND, VUV, XAF, XOF,
  XPF`. Any other currency (including 3-decimal ones such as BHD/KWD or unknown codes) is
  rejected with 422 for Phase 3.
- In the implementation follow-up, frontend `formatMoney` must become currency-exponent
  aware (using `Intl.NumberFormat` / minor-unit exponents) instead of hard-coding `/100`.

## Idempotency & webhook security

- **Checkout idempotency:** Checkout creation uses a server-derived `Idempotency-Key` header
  `checkout:{order_id}:{payment_id}`, stored uniquely in `payments.idempotency_key`. The
  partial unique index `idx_payments_one_active` prevents concurrent double sessions;
  retries while an existing session is open/unexpired return the same session; stale
  `open` rows are expired on demand and stuck `creating` rows reuse the same payment id and
  key (see Guest checkout session).
- **Webhook verification:** read the raw request body **before** JSON parsing. Parse the
  `Stripe-Signature` header (`t=`, one or more `v1=` values), compute HMAC-SHA256 over
  `"{t}.{raw_body}"` with `STRIPE_WEBHOOK_SECRET` using stdlib `hmac`/`hashlib`, and
  compare in constant time (`hmac.compare_digest`). Reject missing/malformed signatures, no
  matching `v1`, or timestamps outside ±300 seconds with 400.
- **Replay/dedupe:** every processed webhook event stores `payment_events.provider_event_id`
  (unique); a duplicate returns 2xx with no state change. The event insert and state change
  happen atomically via the existing DB `batch()` path. Unknown event types are recorded (or
  ignored) and return 2xx.
- **Logging:** never log raw webhook bodies, signatures, secret/publishable keys, guest
  tokens, card data, or payment details.

## Secrets & environment bindings

Exact names (only documented here; this ticket adds none):

| Name | Kind | Purpose |
|---|---|---|
| `STRIPE_SECRET_KEY` | Worker secret | Server-side Stripe API key (never exposed to the browser) |
| `STRIPE_WEBHOOK_SECRET` | Worker secret | Webhook signing secret for `Stripe-Signature` verification |
| `PAYMENTS_PROVIDER` | Worker var | `stripe` \| `mock` \| `disabled`; default `disabled`, production `stripe`, `mock` only in local/test with `HOMEBAR_LOCAL_DB` set |
| `PAYMENTS_KILL_SWITCH` | Worker var | `1` blocks new checkout sessions (and queued order creation while a bar requires payments) |
| `PUBLIC_BASE_URL` | Worker var | Canonical origin used to build `success_url`/`cancel_url`; never trust the `Host` header |

- No `STRIPE_PUBLISHABLE_KEY` and no Stripe.js in Phase 3 (hosted Checkout only).
- Missing or invalid provider configuration fails closed with 503; production never falls
  back to the `mock` provider. `MockProvider` counts as configured only in local/test/e2e
  (`PAYMENTS_PROVIDER=mock` with `HOMEBAR_LOCAL_DB` set or an injected test provider), and
  it satisfies the admin enable check there so the toggle flow is testable without Stripe
  secrets.

## Test-mode & mock-provider strategy

- Define a small provider interface with two implementations:
  - `StripeProvider`: direct HTTPS REST calls to Stripe (no Stripe SDK; Workers/Pyodide
    safe).
  - `MockProvider`: deterministic local checkout URLs and locally signed test webhooks /
    events; **no outbound network calls** and no real provider calls.
- CI, pytest, and Playwright e2e run only with `MockProvider` (`PAYMENTS_PROVIDER=mock` or an
  injected test provider). Unit tests cover signature verification with locally generated
  HMAC fixtures, replay/dedupe, idempotent checkout creation, amount/currency mismatch
  rejection, and comp/void transitions without network access.
- Production never falls back to mock and makes no provider calls while
  `payments_enabled = 0` (or `PAYMENTS_PROVIDER=disabled`).

## Staff comp/void rules

- Future endpoints: `POST /api/staff/orders/{order_id}/comp` and
  `POST /api/staff/orders/{order_id}/void`; both require `payment_status = 'unpaid'`
  (otherwise 409).
- Any active staff session (`bartender` or `server`) or admin may comp an `unpaid` order
  (`unpaid → comped`; the order stays active in the queue) or void it (`unpaid → void`; the
  order is also cancelled from `pending|accepted|preparing`, and any active payment in
  `creating|open|processing` becomes `cancelled` so a late success webhook records
  `needs_review`). `void` returns 409 when the order status is not
  `pending|accepted|preparing`.
- **Existing queue cancel path:** `PATCH /api/staff/orders/{order_id}`
  (`pending|accepted|preparing -> cancelled`) remains the queue's cancel action. When
  payments are enabled and `payment_status = 'unpaid'`, that cancel is rejected with 409
  pointing to `POST /api/staff/orders/{order_id}/void`, so an unpaid order can never be
  cancelled without a payment/audit transition and remain payable. Cancelling a `comped`
  order via PATCH stays allowed (`payment_status` unchanged). Because checkout requires a
  non-cancelled order status, a cancelled order can never create a Checkout Session.
- `paid` is terminal in Phase 3: there is no refund path; cancelling/voiding a `paid` order
  with `total_cents > 0` is rejected with 409 and deferred to a refund follow-up. Zero-total
  orders are created `paid` with no payment row and no money moved, so they are **exempt**:
  staff may cancel them via the existing PATCH cancel path (`payment_status` stays `paid`).
- Every comp/void appends a `payment_events` row (`source = 'staff'`, `actor_role`,
  `event_type`, `outcome = 'processed'`) and is bar-scoped (cross-bar looks like 404).

## Rollout & human gates

- **Human acceptance gate:** the owner accepts ADR 0024 in a comment on issue #280 before
  any implementation spec; follow-up implementation issues must reference ADR 0024.
- **No live charges until explicitly approved:** owner alone sets production
  `STRIPE_SECRET_KEY` / `STRIPE_WEBHOOK_SECRET`, validates against Stripe test mode, and
  then enables `payments_enabled` / clears `PAYMENTS_KILL_SWITCH` (the rollout gate). The
  MVP `constraint:no-live-payments` stays active until that approval.
- Agent PRs implement only against `MockProvider` and never touch production secrets or
  configuration.

## Non-goals

- Live charges, provider code, secrets, or migrations in issue #280 itself.
- Refunds (including paid-order cancellation), tips, tabs, partial/split payments,
  subscriptions, saved cards, customer accounts.
- Stripe Connect / per-bar payouts, Stripe Terminal hardware readers, multiple providers.
- Storing card data or PII in Homebar.
- Editing `docs/GOALS.md` or `goal:*` nodes in `docs/kb/graph.json`.

## Consequences

- Implementation can proceed in small, independently testable slices using hosted Checkout
  and the mock provider, with no frontend Stripe dependency.
- `orders` gains a `currency` snapshot and two new tables (`payments`, `payment_events`);
  existing behavior while `payments_enabled = 0` is unchanged.
- Refunds and per-bar payouts remain explicit follow-ups requiring owner decisions.
- The graph records this as a **proposed** decision linked to `cap:stripe-payments`
  (`later_phase`); it does not change any goal node.

## Follow-up implementation slices

Each slice needs its own `spec:approved` issue referencing ADR 0024, in order:

1. **Schema + order currency snapshot** — migration for `payments`, `payment_events`,
   `orders.currency`, indexes, and backfill; `LocalDatabase.apply_migrations` tracking in
   `schema_migrations` so the `ALTER TABLE` runs once locally; provider config/kill-switch
   settings.
2. **Provider interface + MockProvider + StripeProvider** — signature verification,
   idempotency, mismatch/replay handling; unit tests with no network.
3. **Order creation & acceptance gating** — `payments_enabled` order paths (unpaid vs zero
   total vs not_required), staff accept gating, admin `payments_enabled` toggle
   (provider-configured check covers `MockProvider` in local/test), zero-total cancel
   exemption.
4. **Guest + walk-up checkout sessions + pay UI** — guest endpoint, staff walk-up endpoint
   returning a checkout link/QR, stale `open`/`creating` recovery, redirect and return to
   orders page; exponent-aware `formatMoney`.
5. **Webhook endpoint** — verify, dedupe, `payment_status` mapping (paid vs processing vs
   async success/failure/expired), atomic state updates, needs-review recording.
6. **Staff comp/void endpoints + queue UI** — roles, audit events, paid-order 409
   (zero-total exempt), PATCH cancel → `/void` reconciliation, walk-up checkout link/QR.
7. **Admin payments settings UI + kill switch** — toggle, disable semantics, docs/runbook.
8. **Payments rollout checklist** — owner Stripe test-mode validation, secrets, and live
   enablement gate.
