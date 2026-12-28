# Data model

**Status:** Current (schema in `migrations/0001_initial.sql` plus append-only migrations such
as `202612211600_issue-43_client_errors.sql` and `202612271800_issue-281_payments.sql`; some
tables only used once the corresponding specs ship)

## Tables

| Table | Purpose | Key columns |
|---|---|---|
| `bars` | One row per home bar | `id`, `slug` (unique), `name`, `tagline`, `currency`, `payments_enabled` (0/1), timestamps |
| `users` | Admin accounts | `id`, `bar_id`, `email` (unique, NOCASE), `password_hash`, `role='admin'`, `created_at` |
| `shift_codes` | Staff shift credentials | `id`, `bar_id`, `code_hash` (unique), `label`, `role` (`bartender`\|`server`), `created_by`, `expires_at`, `revoked_at` |
| `categories` | Menu sections | `id`, `bar_id`, `name`, `sort_order`, timestamps |
| `drinks` | Menu items | `id`, `bar_id`, `category_id`, `name`, `description`, `price_cents`, `image_url`, `is_available` (0/1), `sort_order`, timestamps |
| `orders` | Guest orders | `id`, `bar_id`, `guest_token`, `guest_name`, `status`, `payment_status`, `total_cents`, `note`, timestamps |
| `order_items` | Line items snapshot | `id`, `order_id`, `drink_id` (SET NULL), `drink_name`, `unit_price_cents`, `quantity`, `note` |
| `order_events` | Status audit trail | `id`, `order_id`, `status`, `actor_role`, `created_at` |
| `payment_action_events` | Payment comp/void audit trail (issue #286; never stores guest tokens or names) | `id`, `bar_id` (CASCADE), `order_id` (CASCADE), `action` (`comp`\|`void`), `from_status`, `to_status`, `actor_role` (`bartender`\|`server`\|`admin`), `reason` (trimmed, 0–200 chars), `created_at` |
| `client_errors` | Bounded frontend error reports (issues #43/#75; pruned to 30 days / newest 1000 by `error_store.prune_error_table`) | `id`, `bar_id` (SET NULL), `route` (pathname only), `error_name`, `error_message` (token-redacted), `release`, `created_at` |
| `feedback` | In-app guest/staff feedback (issue #41; no PII or guest token stored) | `id`, `bar_id` (CASCADE), `source` (`guest`\|`staff`), `kind` (`bug`\|`idea`), `message` (trimmed, 1–500 chars), `created_at` |
| `server_errors` | Bounded Worker/API server error records for unhandled `/api/*` exceptions (issues #53/#75; pruned to 30 days / newest 1000) | `id`, `request_id`, `bar_id` (SET NULL, best-effort), `method`, `path` (pathname only, redacted), `status_code` (500), `error_type`, `error_message` (redacted, bounded), `release`, `created_at` |
| `funnel_events` | Cookie-free aggregate guest funnel counters (issue #52; no guest token, IP, user agent, or per-person id) | `id`, `bar_id` (SET NULL), `event` (`menu_viewed`\|`cart_opened`\|`order_placed`\|`orders_viewed`), `created_at` |
| `payments` | One payment record per order (issue #281; no guest PII/secrets) | `id`, `bar_id` (CASCADE), `order_id` (unique, CASCADE), `amount_cents` (>= 0), `currency` (3 chars), `status` (`unpaid`\|`paid`\|`comped`\|`void`), `provider`, `provider_payment_id`, `provider_checkout_session_id`, `idempotency_key` (unique per bar), timestamps |
| `payment_events` | Payment state audit trail (issue #281) | `id`, `bar_id` (CASCADE), `payment_id` (CASCADE), `status`, `actor_role` (default `system`), `provider_event_id` (unique per bar), `created_at`; unique `(payment_id, status)` |

## Conventions

- **IDs:** application-generated text, `uuid.uuid4().hex` (seeded demo rows use readable ids).
- **Timestamps:** UTC ISO-8601 strings ending in `Z` (`2026-12-21T15:04:05Z`).
- **Money:** integer cents; `0` is a valid price (shown as "Free"). Currency code on `bars`.
- **Booleans:** stored as SQLite integers `0/1`; API converts to JSON booleans.
- **Bar isolation:** every bar-scoped query filters by `bar_id` from the session/URL.
- **Order snapshots:** `order_items` copies `drink_name` and `unit_price_cents` at order time;
  later menu edits/prices never change past orders. Totals computed server-side.
- **Order ordering (issue #306):** order timestamps are one-second precision, so every
  order-list query breaks same-second ties with SQLite/D1 implicit `rowid` (insertion order),
  not random UUIDs. Guest and admin history lists are newest-first with `rowid DESC`; the staff
  active queue is oldest-first with `rowid ASC`; filtered/recent staff lists are newest-first
  with `rowid DESC`. `order_items` and `order_events` also order by `rowid ASC`.
- **Order status machine:** `pending → accepted → preparing → ready → served`; cancel allowed
  from `pending|accepted|preparing`; `served`/`cancelled` terminal; invalid transition → 409.
- **Payment status:** `not_required` while `payments_enabled=0`; `unpaid`, `paid`, `comped`,
  `void` for the future payment flow.
- **Payment persistence & state machine (issue #281):** `src/payments.py` creates the
  order's `payments` row (snapshotting the order `total_cents` and bar `currency`) plus its
  initial `unpaid` `payment_events` row atomically. Allowed transitions are
  `unpaid → paid|comped|void`; `paid`, `comped`, and `void` are terminal; anything else is
  409. Each transition atomically updates `payments`, mirrors `orders.payment_status` via
  `PAYMENT_TO_ORDER_STATUS`, and appends one `payment_events` row — `orders.status` and
  `order_events` never change. Lookups are bar-scoped, `(bar_id, idempotency_key)` is
  idempotent, duplicate `provider_event_id` per bar is rejected, and `create_payment` calls
  with `payments_enabled = 0` fail 409 without touching orders. No provider calls, secrets, guest
  PII, or backfill; the migration is additive and existing orders/`not_required` behavior is
  unchanged.
- **Payment actions (issue #286):** staff/admin `POST /api/staff/orders/{id}/payment`
  (`{action: "comp"|"void", reason?}`) accepts only `unpaid → comped` and `unpaid → void`
  via `src/payments.py`'s `record_order_payment_action`; every other transition returns 409
  without writes. One atomic batch claims a unique `payment_action_events` row (guarded by
  the order being `unpaid` and having no prior action), updates the order using that exact
  claim id, and — when a #281 `payments` row exists — mirrors the status and appends the
  matching `payment_events` row (no `order_events` write). No payment provider is called and
  `paid → void`/refunds are out of scope.
- **Payment provider config seam (issue #282):** no schema change; `bars.payments_enabled`
  (existing `0/1` check constraint) becomes writable only through `PATCH /api/admin/bar`.
  Provider configuration is env/binding-only (`PAYMENT_PROVIDER`,
  `PAYMENT_PROVIDER_SECRET`; `HOMEBAR_LOCAL_DB` gates the local/test `stub` provider) and is
  never stored in the database. `payments_configured` is a computed admin response flag, so
  secrets can never be read back through the API; production/default stays fail-closed with
  `payments_enabled = 0`, and enabling without a configured provider returns 409.
- **Error retention/digest:** `error_store.prune_error_table` runs best-effort on each error
  insert (30-day age cutoff + newest 1000 rows per table); `GET /api/internal/error-digest`
  groups `client_errors`/`server_errors` by fingerprint for the Error monitor workflow.
- **Migrations:** append-only, idempotent (`CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT
  EXISTS`). `0001_initial.sql` is the applied baseline; new files are named
  `migrations/<UTC YYYYMMDDHHMM>_issue-<N>_<slug>.sql` so parallel PRs never collide. Never
  edit an applied migration. Apply remote: `make db-migrate-remote` (wrangler D1 migrations).
- **Access layer:** no ORM. `Database` protocol: `fetch_all`, `fetch_one`, `execute`,
  `execute_many`, `batch`; `?` placeholders; dict rows. `batch(statements)` runs atomic
  multi-statement writes: D1's `batch()` / `LocalDatabase.execute_many` (one transaction;
  any failure rolls the whole batch back).
