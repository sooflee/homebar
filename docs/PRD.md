# Opentap — Product Requirements (MVP)

## Summary

Opentap is a **restaurant-first** table-ordering app for food and drinks, opening the door
to a restaurant first while retaining existing bar/walk-up ordering and payment capability.
Guests scan a table QR code (`/t/{qr_token}`) or open a venue link (`/b/{slug}`), browse the
menu (Food and Drinks), build a cart, and submit an order; staff work the live queue and keep
the menu current; the admin runs the venue. The same deployment hosts multiple
restaurants/bars, isolated by URL slug and staff. Existing home-bar/bar-slug ordering stays
a compatibility path while Phase 3 restaurant table ordering (G9, #347–#356) rolls out;
internal names (`bars`, `bar_id`, `/b/{slug}`, `HOMEBAR_LOCAL_DB`) stay unchanged.

Everything is free today. Guests will be able to pay for drinks later (e.g. Stripe or
tap-to-pay), so prices, order totals, and payment status are part of the data model now even
though no money moves yet.

## Roles

| Role | How they authenticate | What they can do |
|---|---|---|
| **Guest** | No login. Opens a table QR link `/t/{qr_token}` or venue link `/b/{slug}`. Gets a random `guest_token` in `localStorage`. | View the public menu; create table-scoped or bar-link orders; view status of their own orders |
| **Server** | Shift code (`/staff`) → staff session cookie | Work the bar's order queue (advance status); create an order on a guest's behalf; view and update drinks, categories, and menu availability |
| **Bartender** | Shift code (`/staff`) → staff session cookie | Same capabilities as a server; the separate role label is for display and future differentiation |
| **Admin (host)** | Email + password (`/login`) → admin session cookie | Everything staff can do, plus bar settings, staff shift codes, order history, and payment settings (gated off until human approval). Owns exactly one bar |

Multi-bar: each admin signs up and creates a bar with a unique slug. Bars are fully isolated
(menu, orders, staff, history). A friend hosts their own bar by signing up on the same site.

## Core flows

### Guest ordering (no login)
1. Guest scans a table QR code (`/t/{qr_token}`) or opens the venue link `/b/{slug}` (the
   admin dashboard shows the bar link and per-table QR codes).
2. Sees the menu grouped into Food and Drinks (categories nested inside): available items
   with name, description, price (0 is shown as "Free" while the venue is free); unavailable
   items show as sold out / hidden.
3. Adds items to a cart (quantity per item, optional note per item), optionally a name and
   an order note, submits.
4. Server-side validation: items exist, belong to this venue, are available, quantities are
   sane. The server snapshots `drink_name` and `unit_price_cents` into `order_items` and
   computes `total_cents` — the client never sets prices, totals, status, or table/bar
   metadata; table-scoped orders derive `bar_id`/`table_id` from the QR token server-side.
5. Order lands in the staff queue as `pending`. The guest's phone tracks the order status
   (`pending → accepted → preparing → ready → served`, or `cancelled`) by polling
   `/api/bars/_tables/{qr_token}/orders/{id}` (or `/api/bars/{slug}/orders/{id}`) with the
   same `guest_token`.

Table-scoped orders follow the existing payment status, acceptance gating, comp/void, and
flag-off rules; table metadata never bypasses tenancy, amount/currency allowlist, or
order-state validation.

### Restaurant tables (Phase 3, G9 — in progress)
Restaurant operators can create tables, generate/print per-table QR codes, and let guests
scan `/t/{qr_token}` to open that venue's menu and place table-scoped orders. Staff and admin
tools add table labels/filters, table-session close/clear, and QR token lifecycle management
(issues #347–#356; see `docs/GOALS.md` G9). Shipped: #348 tables + admin CRUD, #349 QR
generation/printing, #350 public table ordering, #351 food/drink menu items, #352 staff
tables/session close, #353 admin tables/QR UI, #354 e2e/a11y, #355 QR token lifecycle/
isolation, #356 payment/acceptance compatibility + docs.

**Phase 3 scope/non-goals.** In scope: tables + per-table QR codes/rotation, table-scoped
guest ordering/status, staff table filters/session close, admin tables/QR UI, food + drink
menu items, restaurant-first copy, token isolation, and compatibility with existing
order/payment flows. Non-goals: reservations/waitlists, kitchen display/receipt printing,
split bills/tabs/tips/refunds, shared carts, pay-at-table/POS hardware, delivery/takeout,
and live payment processing (gated until human approval).

### Staff queue
- Staff enter a shift code at `/staff`; the code identifies the bar and the role
  (`bartender` or `server`) and creates a signed staff session cookie.
- Queue lists the bar's active orders (newest first), with items and notes. Staff advance
  status; cancelling requires a reason? (not required for MVP, just allowed before served).
  Every transition writes an `order_events` row.
- Staff can create an order for a walk-up guest (optional guest name); it appears in the
  queue like any other order.

### Menu management
- Admin and staff (server or bartender) can create/edit/delete categories and drinks, and
  toggle a drink's availability (e.g. 86'd / sold out) with one action.
- Drink fields: category (optional), name, description, price_cents (>= 0), image_url
  (optional), is_available, sort_order.
- The public menu only returns available drinks? No — it returns all drinks with
  `is_available` so the UI can show "Sold out"; ordering rejects unavailable drinks.

### Admin
- Sign up (email, password, bar name, slug) creates the bar + admin user, or admin creates
  additional bars? Not for MVP: one bar per admin account.
- Manage bar settings: name, tagline, slug, currency, payments_enabled (Phase 3 toggle, default off).
- Manage shift codes: create (label e.g. "Friday night", role bartender/server, optional
  expiry), see prefix/label/created/revoked, revoke. The plaintext code is shown once at
  creation; only its hash is stored.
- Show the guest link and QR code for the bar (`/b/{slug}`).
- Order history: past orders with items, totals, status, payment status.

## Order state machine

`pending → accepted → preparing → ready → served`
`pending | accepted | preparing → cancelled`

Transitions are validated server-side; invalid transitions return 409. `served` and
`cancelled` are terminal. Every transition appends an `order_events` row.

## Payments (Phase 3 — implemented, gated off)

The Phase 3 guest payments design is accepted in
[ADR 0025](kb/decisions/0025-phase-3-payments-design.md) (owner-accepted 2026-12-28).
Payments are **not live**: production defaults to `payments_enabled = 0` and
`payment_status = 'not_required'` with provider env unset, and no real money moves until
the owner explicitly approves live mode.

Shipped Phase 3 work: #281 ledger/state machine; #282 stub provider seam + admin
`payments_enabled` toggle; #284 guest payment-status display; #286 staff comp/void actions; #287
payment e2e + flag-off regression; #330 Phase 3 schema migration (`payment_sessions`,
`payment_webhook_events`, `payment_review_events`, `price_reentry_events`, snapshot columns,
menu-version triggers, local migration tracking); #331 Stripe HTTPS adapter, kill switch,
and reconcile/expire Cron helpers; #332 order snapshots, acceptance gating, and legacy
zero-total/cancelled fixups; #333 staff walk-up checkout-session endpoint and shared
`src/checkout.py` helper; #335 admin payment-review API; #336 frontend exponent-aware money
mode migration; #338 admin price-reentry endpoint and currency-exponent guards; #283 guest
checkout endpoint; #334 public webhook route + atomic state writes; #337 staff comp/void
extensions; #339 admin payments settings/price-reentry/review UI + ops digest. #285 shipped
Stripe webhook signature verification/parsing helpers only. All Phase 3 payment slices are
shipped; live money still requires explicit human approval.

- `orders.payment_status`: `not_required` (payments disabled — current default),
  `unpaid`, `paid`, `comped`, `void`.
- `bars.payments_enabled` defaults to 0. While 0, new orders get `payment_status =
  'not_required'`, no checkout endpoint is called, no pay button is shown, and no provider
  calls are made; prices/totals are still recorded.
- When a bar enables payments (Phase 3, after the human rollout gate): positive-total orders
  (guest or staff walk-up) start `unpaid`; zero-total orders are created `paid`. Guests pay
  via **Stripe Checkout Sessions** (hosted `mode=payment`, including wallet buttons, no
  Stripe.js dependency) created server-side; a verified webhook marks the order `paid` only
  when payment settles (`payment_status=paid` or async success; delayed methods stay
  `processing`/`unpaid`). Staff may comp or void an `unpaid` order (any active staff session
  or admin; audit event recorded; the existing cancel path rejects unpaid orders with 409
  pointing to void; comp/void also cancels active local `payment_sessions` rows and arms
  provider Checkout Session expiry in #337),
  zero-total paid orders may still be cancelled normally, and acceptance rejects only orders
  whose stored status is `unpaid` (`paid`, `comped`, and legacy `not_required` remain
  acceptable regardless of the current bar flag). Currency support is an explicit
  table-driven 0/2-decimal allowlist; unsupported currencies are rejected with 422. `paid`
  is terminal — refunds are out of scope for Phase 3.
- The additive schema is migrated in #330 on top of the shipped #281
  `payments`/`payment_events` ledger: `payment_sessions` (including `provider_expire_pending`
  and expire retry columns), `payment_webhook_events`, `payment_review_events`, and
  `price_reentry_events` tables plus `orders.currency`, persisted `price_exponent_mode`, and
  price-reentry/menu-version fields; see ADR 0025 for columns, indexes, state machines,
  API/webhook contracts, and idempotency rules, and `docs/kb/architecture/data-model.md` for
  the current schema.
- Provider configuration is fail-closed via `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`,
  `PAYMENT_PROVIDER`, `PAYMENT_PROVIDER_SECRET`, `PAYMENTS_KILL_SWITCH`, and `PUBLIC_BASE_URL`.
  CI, pytest, and e2e use only the network-free `stub` provider (`StubPaymentProvider`,
  gated by `HOMEBAR_LOCAL_DB`); production has provider env unset and stays fail-closed. The
  Stripe adapter (#331) and `src/checkout.py` helper (#333) exist, but no live money moves
  until the owner validates Stripe test mode and explicitly approves/enables live mode. The
  reconcile/expire Cron handler runs every 15 minutes (`*/15 * * * *`).
- MVP UI shows prices and totals plus payment status/mode snapshots; if `payments_enabled`
  is off, no pay button or provider call happens. The guest payment-status display shipped in
  #284 and the guest checkout API shipped in #283; the guest UI still does not surface a pay
  button/checkout flow, and the admin settings/reentry/review UI shipped in #339.

## Data model

`migrations/0001_initial.sql` is the baseline; append-only migrations add the observability,
rate-limit, and payment tables. See
[`docs/kb/architecture/data-model.md`](kb/architecture/data-model.md) for the full current
schema, indexes, migration list, and conventions. Baseline tables:

- `bars` — id, slug (unique), name, tagline, currency, payments_enabled, timestamps (+ later
  money-mode/reentry/menu-version columns)
- `users` — admin accounts: id, bar_id, email (unique, case-insensitive), password_hash, role
- `shift_codes` — id, bar_id, code_hash (unique), label, role (`bartender`|`server`),
  created_by, created_at, expires_at, revoked_at
- `categories` — id, bar_id, name, sort_order, timestamps
- `drinks` — id, bar_id, category_id, name, description, price_cents, image_url,
  is_available, sort_order, timestamps
- `orders` — id, bar_id, guest_token, guest_name, status, payment_status, total_cents,
  table_id (nullable), table_session_epoch, note, timestamps (+ currency/price_exponent_mode
  snapshot columns)
- `order_items` — id, order_id, drink_id (nullable on delete), drink_name, unit_price_cents,
  quantity, note
- `order_events` — id, order_id, status, actor_role, created_at

Phase 3 adds `payments`, `payment_events`, `payment_action_events`, `payment_sessions`,
`payment_webhook_events`, `payment_review_events`, and `price_reentry_events`; observability
adds `client_errors`, `server_errors`, `feedback`, `funnel_events`, and rate-limit tables.

## API sketch (prefix `/api`)

Public / guest:
- `GET /api/bars/{slug}` — venue info + categories + menu items (public fields)
- `POST /api/bars/{slug}/orders` — create order (`guest_token`, optional `guest_name`, `note`,
  `items[{drink_id, quantity, note?}]`)
- `GET /api/bars/{slug}/orders/{order_id}?guest_token=...` — one order + items
- `GET /api/bars/{slug}/orders?guest_token=...` — this guest's recent orders

Staff (shift session):
- `POST /api/staff/session` (`{code}`) / `DELETE /api/staff/session`
- `GET /api/staff/orders` — active queue (or `?status=all&limit=`)
- `POST /api/staff/orders` — create an order on a guest's behalf
- `PATCH /api/staff/orders/{id}` — `{status}` with transition validation
- `GET/POST/PATCH/DELETE /api/staff/menu/categories`, `/api/staff/menu/drinks`
  (any staff session: server, bartender, or admin)
- `GET /api/staff/me` — current bar + role
- `POST /api/staff/orders/{id}/payment` — comp/void an unpaid order (#286; staff or admin)
- `POST /api/staff/orders/{id}/checkout-session` — create/reuse a provider Checkout Session
  for a staff walk-up order (#333; staff or admin)

Admin (admin session):
- `POST /api/auth/signup` (`{email, password, bar_name, slug}`) → creates bar + admin
- `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`
- `GET/PATCH /api/admin/bar` — settings incl. slug, name, tagline, currency,
  `payments_enabled`, and price-reentry manifest fields
- `POST /api/admin/bar/price-reentry` — atomic full-menu price re-entry on money-mode change
  (#338)
- `GET /api/admin/payment-reviews` — list payment needs-review rows (#335)
- `PATCH /api/admin/payment-reviews/{review_id}` — resolve a row with
  `{resolution_status: "resolved"|"ignored"}` (#335)
- `GET/POST/DELETE /api/admin/shift-codes` (list never returns plaintext codes)
- `GET /api/admin/orders` — order history with filters

Exact request/response schemas are settled per-spec; keep fields snake_case and consistent
with the tables.

## Frontend routes (React Router or equivalent)

- `/` — landing: what Opentap is, links to admin login/signup and staff entry
- `/signup`, `/login` — host (admin) auth
- `/admin` — dashboard: menu manager, shift codes, orders history, bar settings, guest QR/link
- `/staff` — shift code entry; `/staff/queue` — live order queue; `/staff/menu` — menu manager
- `/t/:qr_token` — table QR menu + cart + submit; `/t/:qr_token/orders` — table orders & status
- `/b/:slug` — guest menu + cart + submit; `/b/:slug/orders` — my orders & live status
  (existing bar-link compatibility path)

Mobile-first for guests and staff; admin can be desktop-friendly. No component library is
installed; add one only via a spec.

## Non-goals for the MVP

- Real payment processing, tabs, tips, refunds
- Inventory counting/depletion, recipes/ingredients, modifiers (e.g. "no ice" is only a free
  text note), drink photos upload (image_url is a URL only)
- Push notifications/websockets (polling is fine)
- Guest accounts, social features, analytics dashboards beyond basic order history
- Native apps, receipt/kitchen printing, offline mode, i18n (printable table QR cards are in
  Phase 3 scope)
- Polish/a11y can be layered in as specs; keep basic semantics and labels

## Backlog / epics (seeded as `idea` issues)

1. **Admin signup + login + session cookies** — auth foundation (`auth.py`, signing, PBKDF2,
   cookies, `/api/auth/*`, tests)
2. **Public bar menu API + guest menu page** — `GET /api/bars/{slug}` + `/b/:slug` UI
3. **Guest cart & order submission** — `POST /api/bars/{slug}/orders` with server-side
   validation, snapshots, totals, events; guest cart UI
4. **Guest order status** — guest order GET endpoints + status page with polling
5. **Staff shift-code auth** — admin creates/revokes codes; `POST /api/staff/session`;
   staff cookie; role guards; `/staff` entry page
6. **Staff order queue** — queue API + `/staff/queue` with status transitions
7. **Menu management** — categories + drinks CRUD API with role checks; admin/staff menu UI;
   availability toggle
8. **QR code + share link** — admin dashboard shows guest URL + QR code
9. **Admin shift code management UI** — create/label/role/expiry/revoke screens
10. **Admin order history** — list/filter past orders with items, totals, payment status
11. **Cloudflare deploy workflow** — batched human-approved GitHub Actions CD (`deploy:ready`
    candidate issue → `deploy:approved` label, or manual `workflow_dispatch`) covering D1
    migrations + Worker + Pages deploys, plus docs
12. **Frontend test setup** — Vitest + Testing Library, a couple of smoke tests wired into CI
13. **Payment-ready fields surfacing** — show price/total and payment_status in admin/guest
    views while `payments_enabled = 0` (no provider)
14. **Stripe payment spike** — (later, high risk) design + payments table + checkout/webhook
    behind `payments_enabled`
