# Data model

**Status:** Current (schema in `migrations/0001_initial.sql` plus append-only migrations such
as `202612211600_issue-43_client_errors.sql`; some tables only used once the corresponding
specs ship)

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
| `client_errors` | Bounded frontend error reports (issue #43) | `id`, `bar_id` (SET NULL), `route` (pathname only), `error_name`, `error_message` (token-redacted), `created_at` |
| `feedback` | In-app guest/staff feedback (issue #41; no PII or guest token stored) | `id`, `bar_id` (CASCADE), `source` (`guest`\|`staff`), `kind` (`bug`\|`idea`), `message` (trimmed, 1–500 chars), `created_at` |
| `server_errors` | Bounded Worker/API server error records for unhandled `/api/*` exceptions (issue #53) | `id`, `request_id`, `bar_id` (SET NULL, best-effort), `method`, `path` (pathname only, redacted), `status_code` (500), `error_type`, `error_message` (redacted, bounded), `created_at` |
| `funnel_events` | Cookie-free aggregate guest funnel counters (issue #52; no guest token, IP, user agent, or per-person id) | `id`, `bar_id` (SET NULL), `event` (`menu_viewed`\|`cart_opened`\|`order_placed`\|`orders_viewed`), `created_at` |

## Conventions

- **IDs:** application-generated text, `uuid.uuid4().hex` (seeded demo rows use readable ids).
- **Timestamps:** UTC ISO-8601 strings ending in `Z` (`2026-12-21T15:04:05Z`).
- **Money:** integer cents; `0` is a valid price (shown as "Free"). Currency code on `bars`.
- **Booleans:** stored as SQLite integers `0/1`; API converts to JSON booleans.
- **Bar isolation:** every bar-scoped query filters by `bar_id` from the session/URL.
- **Order snapshots:** `order_items` copies `drink_name` and `unit_price_cents` at order time;
  later menu edits/prices never change past orders. Totals computed server-side.
- **Order status machine:** `pending → accepted → preparing → ready → served`; cancel allowed
  from `pending|accepted|preparing`; `served`/`cancelled` terminal; invalid transition → 409.
- **Payment status:** `not_required` while `payments_enabled=0`; `unpaid`, `paid`, `comped`,
  `void` for the future payment flow.
- **Migrations:** append-only, idempotent (`CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT
  EXISTS`). `0001_initial.sql` is the applied baseline; new files are named
  `migrations/<UTC YYYYMMDDHHMM>_issue-<N>_<slug>.sql` so parallel PRs never collide. Never
  edit an applied migration. Apply remote: `make db-migrate-remote` (wrangler D1 migrations).
- **Access layer:** no ORM. `Database` protocol: `fetch_all`, `fetch_one`, `execute`,
  `execute_many`, `batch`; `?` placeholders; dict rows. `batch(statements)` runs atomic
  multi-statement writes: D1's `batch()` / `LocalDatabase.execute_many` (one transaction;
  any failure rolls the whole batch back).
