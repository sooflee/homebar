# Data model

**Status:** Current (schema in `migrations/0001_initial.sql` plus append-only migrations such
as `202612211600_issue-43_client_errors.sql`, `202612271800_issue-281_payments.sql`, and
`202612281200_issue-330_phase3_payment_schema.sql`; some tables only used once the
corresponding specs ship)

**Restaurant-first compatibility (issue #356).** Product copy describes restaurant table
ordering, but internal schema/API/env names (`bars`, `bar_id`, `/b/{slug}`, `HOMEBAR_LOCAL_DB`)
stay unchanged; table-scoped orders are additive and share the same contracts.

## Tables

| Table | Purpose | Key columns |
|---|---|---|
| `bars` | One row per bar/restaurant (tenant) | `id`, `slug` (unique), `name`, `tagline`, `currency`, `payments_enabled` (0/1), `price_exponent_mode` (`legacy_100`\|`minor_units`), `price_reentry_at`, `price_reentry_pending` (0/1), `menu_version` (trigger-enforced), timestamps |
| `users` | Admin accounts | `id`, `bar_id`, `email` (unique, NOCASE), `password_hash`, `role='admin'`, `created_at` |
| `shift_codes` | Staff shift credentials | `id`, `bar_id`, `code_hash` (unique), `label`, `role` (`bartender`\|`server`), `created_by`, `expires_at`, `revoked_at` |
| `categories` | Menu sections | `id`, `bar_id`, `name`, `sort_order`, timestamps |
| `drinks` | Menu items (food or drink; issue #351) | `id`, `bar_id`, `category_id`, `name`, `description`, `price_cents`, `image_url`, `is_available` (0/1), `sort_order`, `kind` (`drink`\|`food`, default `drink`), timestamps |
| `orders` | Guest orders | `id`, `bar_id`, `guest_token`, `guest_name`, `status`, `payment_status`, `total_cents`, `note`, `currency` snapshot, `price_exponent_mode` snapshot, `table_id` (optional, SET NULL; issue #350), `table_session_epoch` (visit epoch for table orders; issue #352), timestamps |
| `tables` | Dining tables with per-table QR tokens (issues #348/#350/#352) | `id`, `bar_id` (CASCADE), `label` (unique per bar), `qr_token` (unique), `is_active` (0/1), `session_epoch` (current visit, default 0), `session_closed_at`, timestamps |
| `table_session_events` | Audit trail for staff/admin table session closes (issue #352) | `id`, `bar_id` (CASCADE), `table_id` (CASCADE), `action` (`closed`), `session_epoch` (new epoch), `actor_role`, `actor_id`, `created_at` |
| `order_items` | Line items snapshot | `id`, `order_id`, `drink_id` (SET NULL), `drink_name`, `unit_price_cents`, `quantity`, `note` |
| `order_events` | Status audit trail | `id`, `order_id`, `status`, `actor_role`, `created_at` |
| `payment_action_events` | Payment comp/void audit trail (issue #286; never stores guest tokens or names) | `id`, `bar_id` (CASCADE), `order_id` (CASCADE), `action` (`comp`\|`void`), `from_status`, `to_status`, `actor_role` (`bartender`\|`server`\|`admin`), `reason` (trimmed, 0–200 chars), `created_at` |
| `client_errors` | Bounded frontend error reports (issues #43/#75; pruned to 30 days / newest 1000 by `error_store.prune_error_table`) | `id`, `bar_id` (SET NULL), `route` (pathname only), `error_name`, `error_message` (token-redacted), `release`, `created_at` |
| `feedback` | In-app guest/staff feedback (issue #41; no PII or guest token stored) | `id`, `bar_id` (CASCADE), `source` (`guest`\|`staff`), `kind` (`bug`\|`idea`), `message` (trimmed, 1–500 chars), `created_at` |
| `server_errors` | Bounded Worker/API server error records for unhandled `/api/*` exceptions (issues #53/#75; pruned to 30 days / newest 1000) | `id`, `request_id`, `bar_id` (SET NULL, best-effort), `method`, `path` (pathname only, redacted), `status_code` (500), `error_type`, `error_message` (redacted, bounded), `release`, `created_at` |
| `funnel_events` | Cookie-free aggregate guest funnel counters (issue #52; no guest token, IP, user agent, or per-person id) | `id`, `bar_id` (SET NULL), `event` (`menu_viewed`\|`cart_opened`\|`order_placed`\|`orders_viewed`), `created_at` |
| `payments` | One payment record per order (issue #281; no guest PII/secrets) | `id`, `bar_id` (CASCADE), `order_id` (unique, CASCADE), `amount_cents` (>= 0), `currency` (3 chars), `status` (`unpaid`\|`paid`\|`comped`\|`void`), `provider`, `provider_payment_id`, `provider_checkout_session_id`, `idempotency_key` (unique per bar), timestamps |
| `payment_events` | Payment state audit trail (issue #281) | `id`, `bar_id` (CASCADE), `payment_id` (CASCADE), `status`, `actor_role` (default `system`), `provider_event_id` (unique per bar), `created_at`; unique `(payment_id, status)` |
| `payment_sessions` | Provider Checkout session lifecycle per attempt (issue #330) | `id`, `bar_id` (CASCADE), `order_id` (CASCADE), `provider` (`stripe`\|`stub`), `provider_session_id` (unique), `provider_payment_intent_id`, `amount_cents`, `currency`, `status`, expire-retry fields, `create_claim_token`, `idempotency_key`, `checkout_url`, `expires_at`, `paid_at`, timestamps |
| `payment_webhook_events` | Verified provider webhook dedupe/outcome audit (issue #330) | `id`, `bar_id` (CASCADE), `payment_session_id`, `order_id`, `provider_event_id` (unique), `event_type`, `payment_status`, `amount_cents`, `currency`, `base_outcome`, `review_reason`, `transition_applied`, `outcome`, `created_at` |
| `payment_review_events` | Admin work queue for needs-review payment outcomes (issue #330) | `id`, `bar_id` (CASCADE), `order_id`/`payment_session_id` (SET NULL), `source`, `reason`, `provider_event_id`, `detail`, `resolution_status`, `created_at`, `resolved_at` |
| `price_reentry_events` | Atomic audit of admin full-menu price re-entry (issue #330) | `id`, `bar_id` (CASCADE), `actor_admin_id`, `from_currency`, `to_currency`, `base_menu_version`, `new_menu_version`, `price_count`, `price_digest`, `created_at` |
| `schema_migrations` | Local-SQLite-only migration tracker (issue #330; not created by D1 migrations) | `name` (PK), `applied_at` |

## Phase 3 payment schema (ADR 0025 — migrated in issue #330)

Issue #330 implements the Phase 3 schema in
`migrations/202612281200_issue-330_phase3_payment_schema.sql` on top of the shipped #281
`payments`/`payment_events` tables (which stay authoritative and are not recreated). The
migration adds the four tables below with their CHECK constraints and partial unique
indexes, plus the `bars`/`orders` snapshot columns, backfills, and menu-version triggers:

- `payment_sessions` — `id`, `bar_id`, `order_id`, `provider` (`stripe|stub`),
  `provider_session_id` (unique), `provider_payment_intent_id`, `amount_cents`,
  `currency`, `status` (`creating|open|processing|succeeded|failed|expired|cancelled`),
  `provider_expire_pending` (0/1 retry flag for comp/void session expiry),
  `expire_attempts`, `expire_next_attempt_at`, `expire_first_failed_at`,
  `expire_last_error_code` (bounded backoff state), `create_claim_token`,
  `idempotency_key` (unique), `checkout_url`, `expires_at`, `paid_at`, timestamps.
- `payment_webhook_events` — `id`, `bar_id` (`NOT NULL`; unmatched/foreign webhook events
  are acknowledged 2xx without persisting), `payment_session_id`, `order_id`,
  `provider_event_id` (unique for webhook dedupe), `event_type`, `payment_status`
  (Stripe Checkout Session payment_status for normalized transition replay), `amount_cents`,
  `currency`, `base_outcome` (`processed|ignored|needs_review` deterministic pre-batch
  classification used for crash replay), `review_reason` (`metadata_mismatch|amount_currency_mismatch|settlement_race|late_settlement|expire_failure|provider_ambiguity|ledger_conflict` persisted for deterministic mirroring), `transition_applied` (0/1 per-event proof marker set
  atomically with the guarded transition), `outcome`
  (`received|processed|ignored|needs_review`; `received` is the retry-safe pending state
  finalized after the atomic batch), `created_at`.
- `price_reentry_events` — atomic audit of admin full-menu price re-entry: `id`, `bar_id`
  (CASCADE), `actor_admin_id`, `from_currency`, `to_currency`, `base_menu_version`,
  `new_menu_version`, `price_count`, `price_digest`, `created_at`.
- `payment_review_events` — canonical admin work queue for needs-review outcomes: `id`,
  `bar_id` (CASCADE), `order_id`/`payment_session_id` (SET NULL), `source`
  (`webhook|reconcile|comp_void|expire`), `reason`, `provider_event_id`, bounded `detail`,
  `resolution_status` (`open|resolved|ignored`), timestamps; two partial unique expression
  indexes not filtered by resolution status (dedupe across resolutions so replay does not
  reopen alerts): `(bar_id, source, reason, provider_event_id) WHERE provider_event_id IS
  NOT NULL` for provider-event mirrors and `(bar_id, source, reason,
  COALESCE(order_id,''), COALESCE(payment_session_id,'')) WHERE provider_event_id IS NULL`
  for internal rows, plus the bar/status/created index. Queried/resolved via bar-scoped admin
  `GET /api/admin/payment-reviews` + `PATCH /api/admin/payment-reviews/{review_id}` (implemented in issue #335, `src/routes_admin.py`,
  helpers in `src/payments.py`); `record_payment_review_event` mirrors outcomes with
  `INSERT ... ON CONFLICT DO NOTHING` so replay after resolution/ignore never reopens a row,
  and `detail` is bounded to 500 chars in writes/responses. Surfaced in the admin UI/ops
  digest shipped in #339.
- Existing `payments` (`unpaid|paid|comped|void`) and `payment_events` (status transition
  log) are updated in the same atomic webhook/comp-void batch when a `payments` row exists;
  staff action metadata uses #286's distinct `payment_action_events` table.
- `orders.currency` — per-order currency snapshot from `bars.currency` at order creation
  (existing rows backfilled by the #330 migration; new guest/staff orders snapshot the bar
  at creation and seeded demo/history orders populate it). Orders inserted by the old Worker
  during the mixed-version deploy window can still have NULL `currency`/`price_exponent_mode`
  snapshots after the #330 migration; the idempotent follow-up backfill is implemented in
  `payments.backfill_order_snapshots` (#378), run by the scheduled Cron maintenance
  (`run_scheduled_payments`, even when the payment provider is disabled) and scoped on
  checkout access (`create_or_reuse_checkout_session`). A NULL `currency` copies the order's
  bar currency and a NULL `price_exponent_mode` becomes `legacy_100` (never the bar's
  current mode); non-NULL snapshots are untouched. `LocalDatabase.apply_migrations`
  records each applied filename + UTC timestamp in `schema_migrations` and skips recorded
  files on reopen so the one-time `ALTER TABLE`s run once locally; D1 already tracks
  applied migrations with Wrangler.
- `bars.price_exponent_mode` (`legacy_100` default | `minor_units`), `bars.price_reentry_at`,
  `bars.price_reentry_pending` (cross-exponent reentry required flag), `bars.menu_version`
  (trigger-enforced bump on every drinks/categories INSERT/UPDATE/DELETE, including
  raw/old-Worker SQL — triggers `trg_drinks_menu_version_ai/au/ad` and
  `trg_categories_menu_version_ai/au/ad`), and `orders.price_exponent_mode` — persisted
  money display/parser mode so display semantics do not change when `payments_enabled`
  toggles; switching to `minor_units` requires the admin-only full-menu
  `POST /api/admin/bar/price-reentry` manifest with `base_menu_version` (409/422 if stale/
  incomplete/foreign/duplicate, atomic update + `price_reentry_events` audit) and each order
  snapshots the mode it was created under. Admin `GET/PATCH /api/admin/bar` expose the
  current `menu_version`, `menu_digest` (same canonical digest the reentry endpoint
  verifies), `price_reentry_pending`, and `price_reentry_at` so clients can build a valid
  reentry manifest; `PATCH /api/admin/bar` only writes the fields supplied or derived by
  that request so a concurrent reentry completion is never clobbered.
- Indexes: `idx_payment_sessions_order (order_id, created_at)`,
  `idx_payment_sessions_bar_status (bar_id, status)`, partial unique
  `idx_payment_sessions_one_active` (`WHERE status IN ('creating','open','processing')`),
  partial unique `idx_payment_sessions_one_succeeded` (`WHERE status = 'succeeded'`),
  `idx_payment_webhook_events_order (order_id, created_at)`, and
  `idx_payment_webhook_events_bar (bar_id, created_at)`, plus
  `idx_payment_review_events_provider_dedupe`, `idx_payment_review_events_internal_dedupe`,
  `idx_payment_review_events_open`, and `idx_price_reentry_events_bar`.

### Phase 3 endpoints and slices

- **Public payment webhook (issue #334, ADR 0025 slice 5):** `POST
  /api/bars/payments/webhook` in `src/routes_public.py` (logic in `src/payments.py`) reads
  the raw body, returns 413 over 64 KiB, resolves the configured provider/secret (503 when
  unconfigured; kill switch does not block reconciliation webhooks), verifies
  `Stripe-Signature` before parsing (400 for bad signatures/malformed payloads), and
  acknowledges validly signed unknown event types and unmatched provider sessions 2xx
  without persisting. Supported Checkout events map
  `checkout.session.completed` (`paid` -> settled, `unpaid` -> processing),
  `checkout.session.async_payment_succeeded` (settled),
  `checkout.session.async_payment_failed`, and `checkout.session.expired`. Each mapped event
  runs one atomic `batch_changes()` batch with an event insert (`outcome='received'`), a
  `transition_applied` proof marker gated on source-status/amount/currency/order/duplicate/
  ledger/metadata SQL predicates, and guarded `payment_sessions`/`orders`/#281
  `payments`/`payment_events` updates; then one atomic finalize batch writes the final
  outcome and, for `needs_review`, the `payment_review_events` mirror (`source='webhook'`)
  using the stored deterministic `review_reason`. Metadata mismatches never mutate state
  (`metadata_mismatch`); ledger/amount/currency conflicts become `needs_review`;
  duplicate/late/crash replays finalize idempotently from stored `base_outcome`/
  `transition_applied`. No secret or raw body is logged.
- **Staff walk-up checkout-session:** shipped in issue #333 (`src/checkout.py`, `POST
  /api/staff/orders/{order_id}/checkout-session`), and the guest checkout-session endpoint
  shipped in issue #283 (`POST /api/bars/{slug}/orders/{order_id}/checkout-session` in
  `src/routes_public.py`).
The Stripe provider adapter and reconcile/expire maintenance helpers landed in #331
(`src/payments.py`, `src/worker.py` Cron `scheduled` entrypoint); the admin
price-reentry endpoint and currency-exponent guards are implemented in #338; the admin
payment-review API is implemented in #335; staff comp/void extensions (void order
cancellation, session-expiry arming, legacy cancelled recovery, and settlement-race
review mirroring) are implemented in #337 (`src/payments.py`, `src/routes_staff.py`).
The mixed-version NULL order-snapshot follow-up backfill is implemented in #378 via
`payments.backfill_order_snapshots` (scheduled Cron maintenance + guarded checkout access).
The admin payment-reentry/settings/review UI shipped in #339; staff/admin comp/void UI
controls are API-only for now (not part of the Phase 3 payment slices).

## Conventions

- **IDs:** application-generated text, `uuid.uuid4().hex` (seeded demo rows use readable ids).
- **Timestamps:** UTC ISO-8601 strings ending in `Z` (`2026-12-21T15:04:05Z`).
- **Money:** integer cents; `0` is a valid price (shown as "Free"). Currency code on `bars`.
- **Booleans:** stored as SQLite integers `0/1`; API converts to JSON booleans.
- **Bar isolation:** every bar-scoped query filters by `bar_id` from the session/URL.
- **Order snapshots:** `order_items` copies `drink_name` and `unit_price_cents` at order time;
  later menu edits/prices never change past orders. Totals computed server-side. Every order
  creation path (guest, staff walk-up, seeded) snapshots `orders.currency` from `bars.currency`
  and `orders.price_exponent_mode` from `bars.price_exponent_mode` at insert time (issue #332).
- **Order response fields (issue #332):** guest/staff/admin order JSON includes read-only
  `currency` (fallback `COALESCE(orders.currency, bars.currency)`),
  `price_exponent_mode` (fallback `legacy_100`, never the mutable bar mode), `payment_state`
  (current `payment_sessions.status` or `null`), and `checkout_url`/`expires_at` only while the
  current session is `open` and unexpired; all responses stay bar-scoped.
- **Order ordering (issue #306):** order timestamps are one-second precision, so every
  order-list query breaks same-second ties with SQLite/D1 implicit `rowid` (insertion order),
  not random UUIDs. Guest and admin history lists are newest-first with `rowid DESC`; the staff
  active queue is oldest-first with `rowid ASC`; filtered/recent staff lists are newest-first
  with `rowid DESC`. `order_items` and `order_events` also order by `rowid ASC`.
- **Order status machine:** `pending → accepted → preparing → ready → served`; cancel allowed
  from `pending|accepted|preparing`; `served`/`cancelled` terminal; invalid transition → 409.
  Accepting requires the order's `payment_status` not be `unpaid` (regardless of the current
  bar flag; `paid`, `comped`, and legacy `not_required` are acceptable). PATCH cancel rejects
  `unpaid` orders with 409 pointing to `POST /api/staff/orders/{id}/payment` (`{action: "void"}`)
  and rejects positive-total `paid` orders (409); zero-total `paid` orders remain cancellable.
- **Payment status:** `not_required` while `payments_enabled=0`; when enabled, positive-total
  orders start `unpaid` and zero-total orders are created `paid` with no payment ledger row or
  provider call. `paid`, `comped`, `void` round out the states; `void` cancels the order and
  records `order_events` when not already cancelled.
- **Legacy fixes (issue #332):** existing zero-total `unpaid` rows are normalized to `paid`
  (migration `202612281300_issue-332_legacy_zero_total_fixup.sql` plus lazy normalization on
  PATCH), mirroring any #281 `payments` row and appending at most one `paid` `payment_events`
  row; legacy already-`cancelled` `unpaid` rows resolve through the payment endpoint's `void`
  action without changing status or duplicating `order_events`. `create_payment`/checkout
  rejects `cancelled`/`served` orders.
- **Payment persistence & state machine (issue #281):** `src/payments.py` creates the
  order's `payments` row (snapshotting the order `total_cents` and bar `currency`) plus its
  initial `unpaid` `payment_events` row atomically. Allowed transitions are
  `unpaid → paid|comped|void`; `paid`, `comped`, and `void` are terminal; anything else is
  409. Each transition atomically updates `payments`, mirrors `orders.payment_status` via
  `PAYMENT_TO_ORDER_STATUS`, and appends one `payment_events` row — `orders.status` and
  `order_events` never change for `transition_payment` itself. Lookups are bar-scoped,
  `(bar_id, idempotency_key)` is idempotent, duplicate `provider_event_id` per bar is rejected,
  and `create_payment` calls with `payments_enabled = 0` fail 409 without touching orders. No
  provider calls, secrets, or guest PII.
- **Payment actions (issues #286/#337):** staff/admin `POST /api/staff/orders/{id}/payment`
  (`{action: "comp"|"void", reason?}`) accepts only `unpaid → comped` and `unpaid → void`
  via `src/payments.py`'s `record_order_payment_action`; every other transition returns 409
  without writes. One atomic batch claims a unique `payment_action_events` row (guarded by
  the order being `unpaid`, having no prior action, and no conflicting #281 `payments` row
  or target `payment_events` row), updates the order using that exact claim id, cancels
  active `payment_sessions`, and — when a #281 `payments` row exists — mirrors the status
  and appends the matching `payment_events` row. Active `payment_sessions`
  (`creating|open|processing`) become `cancelled`; only an `open` session with a non-empty
  `provider_session_id` arms `provider_expire_pending = 1` with `expire_attempts = 0`,
  `expire_next_attempt_at = now`, and cleared failure fields (a `creating` row whose
  in-flight provider response arrives later has the session id attached and expiry armed;
  `succeeded` rows are never mutated). `void` also cancels the order from
  `pending|accepted|preparing` and appends one `order_events` `cancelled` row (accepting
  already-`cancelled` orders as the legacy recovery path without duplicating the event).
  When the claim insert matches 0 rows and the lost race was a settlement on a non-zero
  total order (order/ledger `paid` or a `succeeded` session, no prior action event), the
  helper mirrors a `payment_review_events` row (`source='comp_void'`, `reason='settlement_race'`,
  order/succeeded-session ids) via idempotent `ON CONFLICT DO NOTHING` dedupe and returns
  409; it never overwrites a terminal `paid` order or cancels a `succeeded` session.
  Duplicate-action and status-advance races return 409 without a review row or writes. No
  payment provider is called by comp/void and `paid → void`/refunds are out of scope.
- **Guest checkout sessions (issue #283, ADR 0025 slice 4):**
  `POST /api/bars/{slug}/orders/{order_id}/checkout-session` in `src/routes_public.py`
  accepts only JSON `{"guest_token": "..."}` (client amount/currency/price/status fields are
  ignored), matches the bar and order by `guest_token` (unknown bar/order or another
  guest's/bar's token -> 404 before state or rate checks), and delegates to the shared
  `src/checkout.py::create_or_reuse_checkout_session`. It returns 409 for disabled bars,
  `cancelled`/`served` orders, non-`unpaid` payment states, and non-positive totals; 422
  for currencies outside the ADR allowlist; 503 for the kill switch or
  disabled/misconfigured provider; and 429 + `Retry-After` from
  `error_store.allow_checkout_write` (10/60s per hashed guest-token+bar identity, 120/60s
  per hashed IP+bar, so rotating guest tokens cannot bypass the IP cap). Success returns
  `{payment_session_id, provider, checkout_url, expires_at, amount_cents, currency}` from
  the immutable order snapshot, reusing an open unexpired session, expiring stale open
  rows, and handling the 60s `creating` lease/retries as documented for the shared helper
  below. It never calls a provider when a state/config guard rejects the request and never
  marks a normal order `paid` (webhook/provider confirmation remains the source of truth).
- **Staff walk-up checkout sessions (issue #333, ADR 0025 slice 4):**
  `POST /api/staff/orders/{order_id}/checkout-session` in `src/routes_staff.py` accepts an
  active bartender/server or admin session, is bar-scoped (cross-bar/unknown 404), requires
  no `guest_token`, and ignores client amounts/currencies. It delegates to the shared
  Worker-safe helper `src/checkout.py::create_or_reuse_checkout_session`, which derives
  `amount_cents`/`currency` from the immutable order snapshot (`orders.total_cents`,
  `COALESCE(orders.currency, bars.currency)`), enforces the supported-currency allowlist
  (422), fails closed on `payments_enabled = 0` (409), kill switch (503), and
  missing/misconfigured provider (503), and returns
  `{payment_session_id, provider, checkout_url, expires_at, amount_cents, currency}`.
  Provider calls use the existing seam: the shipped string-returning stub signature or the
  ADR extended dict contract (`provider_session_id`/`checkout_url`/`expires_at`,
  `idempotency_key`, `success_url`/`cancel_url`, metadata with `order_id` and
  `payment_session_id`). Each attempt inserts a `payment_sessions` row as `creating` with
  idempotency key `checkout:{order_id}:{payment_session_id}` plus the order's single #281
  `payments`/`payment_events` ledger row from the order snapshot via
  `payments.ensure_order_payment_ledger_statements` (`order:{order_id}`) in one guarded
  atomic batch. Open unexpired sessions are reused without a provider call; stale open rows
  are expired and replaced via a guarded claim; fresh `creating` rows return 202 +
  `Retry-After`, and stale (>60s) leases are conditionally claimed and re-driven with the
  same idempotency key. Provider response writes are lease-owned, record
  `provider_session_id`/`checkout_url`/`expires_at`, transition to `open` only while the
  order is still payable, or cancel + arm `provider_expire_pending` when the order/bar
  became cancelled, disabled, paid/comped/void, or staff comp/void raced the create; a
  `processing` session returns 409. Definitive provider rejections mark the attempt
  `failed`, while timeouts/ambiguous/transient or bookkeeping failures keep the `creating`
  lease for retry. Rate limiting moved to `error_store.allow_checkout_write`, sharing the
  `order_rate_limits` hashed buckets with two scopes: 10 requests/60s per checkout identity
  (staff session/guest token) and 120 requests/60s per client IP, returning 429 +
  `Retry-After` before any provider call or payment-row insert.

- **Payment provider config seam (issues #282/#331):** no schema change; `bars.payments_enabled`
  (existing `0/1` check constraint) becomes writable only through `PATCH /api/admin/bar`.
  Provider configuration is env/binding-only (`PAYMENT_PROVIDER`,
  `PAYMENT_PROVIDER_SECRET` + `HOMEBAR_LOCAL_DB` for the local/test `stub`; `STRIPE_SECRET_KEY`,
  `STRIPE_WEBHOOK_SECRET`, `PUBLIC_BASE_URL` for `stripe`; plus `PAYMENTS_KILL_SWITCH` and
  `PAYMENTS_RECONCILE_MINUTES`) and is never stored in the database. `payments_configured` is
  a computed admin response flag, so secrets can never be read back through the API;
  production/default stays fail-closed with `payments_enabled = 0`, and enabling without a
  configured provider (or with the kill switch active) returns 409. `PAYMENTS_KILL_SWITCH=1`
  also fails closed order creation with 503 across guest bar orders, table QR orders, and
  staff walk-up orders for `payments_enabled = 1` bars without writing order rows; clearing
  the switch restores ordering.
- **Error retention/digest:** `error_store.prune_error_table` runs best-effort on each error
  insert (30-day age cutoff + newest 1000 rows per table); `GET /api/internal/error-digest`
  groups `client_errors`/`server_errors` by fingerprint for the Error monitor workflow.
- **Migrations:** append-only, idempotent (`CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT
  EXISTS`; non-idempotent `ALTER TABLE` steps rely on the tracker running each file once).
  `0001_initial.sql` is the applied baseline; new files are named
  `migrations/<UTC YYYYMMDDHHMM>_issue-<N>_<slug>.sql` so parallel PRs never collide. Never
  edit an applied migration. `LocalDatabase.apply_migrations` records each applied filename +
  UTC `applied_at` in the local-only `schema_migrations` table, skips recorded files on
  reopen, and applies each unrecorded file atomically (rollback on failure without recording);
  D1 tracks applied migrations with Wrangler. Apply remote: `make db-migrate-remote`
  (wrangler D1 migrations).
- **Access layer:** no ORM. `Database` protocol: `fetch_all`, `fetch_one`, `execute`,
  `execute_many`, `batch`, `batch_changes`; `?` placeholders; dict rows.
  `batch(statements)` runs atomic multi-statement writes: D1's `batch()` /
  `LocalDatabase.execute_many` (one transaction; any failure rolls the whole batch back).
  `batch_changes(statements)` returns each statement's changed-row count (`cursor.rowcount`
  locally, per-statement D1 `meta.changes`) for the atomic webhook proof-marker protocol.

## Table QR ordering (issues #348/#350)

`migrations/202612281400_issue-350_tables.sql` adds `tables` (`id`, `bar_id`, `label`,
`qr_token` unique, `is_active`, timestamps) and a nullable `orders.table_id` (`SET NULL`) with
`idx_orders_table`; `migrations/202612281500_issue-348_table_label_unique.sql` adds the
per-bar unique identity index `idx_tables_bar_label_unique (bar_id, label)`.
Admin table management is bar-scoped and admin-session-only in `src/routes_admin.py`:
`GET /api/admin/tables` lists tables, `POST /api/admin/tables` creates one with a
server-generated opaque `qr_token` (validated non-empty 1-80 char label, unique per bar,
409 on duplicate label), `PATCH /api/admin/tables/{id}` renames/reactivates/deactivates
(`is_active` boolean), and `DELETE /api/admin/tables/{id}` soft-deactivates (idempotent 204);
unknown or cross-bar IDs return 404, invalid fields 422. `GET /api/admin/bar` includes the
bar's `table_count`. Public routes resolve a table's `qr_token` server-side under the
underscored `/_tables` namespace (bar slugs cannot contain `_`, so a bar slug named `tables`
is never shadowed): `GET /api/bars/_tables/{qr_token}` returns the bar menu plus
`table: {id, label}` (404 unknown, 410 inactive); `POST /api/bars/_tables/{qr_token}/orders`
derives `bar_id` and `table_id` from the token and ignores client-supplied
`bar_id`/`table_id` fields; `GET /api/bars/_tables/{qr_token}/orders[/{order_id}]`
lists/fetches only that table's orders matching `guest_token`. Table-token access is
throttled with hashed fixed-window buckets (7200/60s per IP and 1200/60s per hashed
IP+normalized table token; overflow returns 429 + `Retry-After`), and rotate/deactivate immediately invalidates
the old token and emits secret-free `homebar.table_audit` records. Table orders start checkout
only through `POST /api/bars/_tables/{qr_token}/orders/{order_id}/checkout-session` with the
matching guest token and current `session_epoch`; legacy bar-slug guest reads/lists and
checkout reject table orders (404/tableless only), while authenticated staff checkout still
supports table orders. Public table tokens are redacted case-insensitively from client/server
error paths/messages and `qr_token`/`table_token` key values. Guest, staff, and admin order
payloads include `table_id` and `table_label` (both `null` for existing bar-slug/walk-up
orders). The guest UI reuses `GuestMenu`/`GuestOrdersPage` at `/t/{qr_token}` and
`/t/{qr_token}/orders`, showing the table label and an unavailable state with a recovery link
for invalid/inactive QR tokens.

Table-scoped orders share existing order/payment contracts (issue #356): creation snapshots
`currency`/`price_exponent_mode` (`not_required` while `payments_enabled = 0`, else `unpaid`
for positive / `paid` for zero totals); acceptance gating, comp/void (void cancels and records
`order_events`), and `create_payment`/checkout use the order snapshot and reject cross-bar,
cancelled/served, or non-unpaid orders. Table metadata is server-derived from the QR token
and never bypasses tenancy, currency allowlist, or order-state rules. Covered by
`tests/test_table_orders.py`, `tests/test_payments.py`, and `tests/test_table_security.py`.

### Staff table view, filter, and session close (issue #352)

`migrations/202612290900_issue-352_table_sessions.sql` adds `tables.session_epoch` and
`tables.session_closed_at`, `orders.table_session_epoch`, and the bar-scoped
`table_session_events` audit table. Table-scoped guest order creation stamps the table's
current `session_epoch`; table-scoped guest reads (`GET /api/bars/_tables/{qr_token}/orders`
and `.../orders/{order_id}`) only return orders from the current epoch, so the same QR code
starts a fresh visit after a close. Existing/legacy orders default to epoch 0 and are never
deleted.

Staff/admin endpoints in `src/routes_staff.py` (bar-scoped, active staff or admin session):
`GET /api/staff/orders` accepts an optional `table_id` filter (`walkup`/`unassigned` selects
orders with `table_id IS NULL`); `GET /api/staff/orders/{order_id}` returns the order detail
with `table_id`/`table_label`; `GET /api/staff/tables` lists the bar's tables with
`session_epoch`, `session_closed_at`, and `active_order_count`; `POST
/api/staff/tables/{table_id}/close` advances the table's `session_epoch`, records
`session_closed_at`, and appends a `table_session_events` row with the closing actor's
`actor_role`/`actor_id` (`shift_code_id`, null for admin). Closing is rejected with 409 when
the table has active non-terminal orders (`pending|accepted|preparing|ready`), guarded in the
same atomic batch as the epoch bump; unknown or cross-bar tables return 404. The staff queue
shows table labels on order cards, filters by table or walk-up/unassigned orders, and exposes a
confirmed "Close session" action per table.

## Menu item kinds and restaurant copy (issue #351)

`migrations/202612291000_issue-351_menu_item_kind.sql` adds an additive `drinks.kind` column
(`'drink'` default or `'food'`, CHECK-constrained, with `idx_drinks_bar_kind`). Existing rows
and clients that omit `kind` default to `'drink'`; `categories`/`drinks`/`price_cents` storage
and existing API paths stay compatible. Menu API payloads (`GET /api/bars/{slug}`, table menu
and `GET/POST/PATCH /api/staff/menu/drinks`) include `kind`; staff create accepts optional
`kind` (default `drink`) and PATCH validates `kind` as `food`/`drink` (422 otherwise).

The guest menu groups items into clear `Food` and `Drinks` sections (categories nested inside),
the staff menu manager has a Kind selector and per-item Food/Drink badges with menu-item copy,
and the walk-up form shows item kind labels. Guest not-found states/titles, host signup
and admin settings use restaurant wording ("Restaurant not found", "Create your
restaurant", "Restaurant settings") while internal bar/slug/tenant names stay unchanged.
