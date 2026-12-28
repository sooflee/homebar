# Opentap — Product Requirements (MVP)

## Summary

Opentap is a restaurant-first table-ordering product. Today's shipped MVP runs a host's
bar/venue: guests order from their own phones, staff (bartender/server) manage the live
queue and the menu, and the admin runs the bar. The same deployment hosts a few friends'
bars, each isolated by its own URL slug and staff.

Restaurant table QR ordering (tables, `/t/{qr_token}` guest ordering, staff table views) is
planned as Phase 3 work (epic #347, slices #348–#355) and is not shipped yet. Existing
bar-ordering flows and internal storage names (`bars`, `drinks`, `/b/{slug}`) stay supported.

Everything is free today. Guests will be able to pay for drinks later (e.g. Stripe or
tap-to-pay), so prices, order totals, and payment status are part of the data model now even
though no money moves yet.

## Roles

| Role | How they authenticate | What they can do |
|---|---|---|
| **Guest** | No login. Opens `/b/{slug}` (QR/link). Gets a random `guest_token` in `localStorage`. | View the bar's public menu; create orders; view status of their own orders |
| **Server** | Shift code (`/staff`) → staff session cookie | Work the bar's order queue (advance status); create an order on a guest's behalf; view and update drinks, categories, and menu availability |
| **Bartender** | Shift code (`/staff`) → staff session cookie | Same capabilities as a server; the separate role label is for display and future differentiation |
| **Admin (host)** | Email + password (`/login`) → admin session cookie | Everything staff can do, plus bar settings, staff shift codes, order history, and (later) payment settings. Owns exactly one bar |

Multi-bar: each admin signs up and creates a bar with a unique slug. Bars are fully isolated
(menu, orders, staff, history). A friend hosts their own bar by signing up on the same site.
Phase 3 (planned, #348–#355) adds table QR scanning and table-scoped orders for guests, a
table filter/close queue for staff, and table/QR management for admins.

## Core flows

### Guest ordering (no login)
1. Guest scans the bar's QR code (admin dashboard shows it) or opens `/b/{slug}`.
2. Sees the menu grouped by category: available drinks with name, description, price (0 is
   shown as "Free" while the bar is free); unavailable drinks show as sold out / hidden.
3. Adds drinks to a cart (quantity per drink, optional note per item), optionally a name and
   an order note, submits.
4. Server-side validation: drinks exist, belong to this bar, are available, quantities are
   sane. The server snapshots `drink_name` and `unit_price_cents` into `order_items` and
   computes `total_cents` — the client never sets prices or totals.
5. Order lands in the staff queue as `pending`. The guest's phone tracks the order status
   (`pending → accepted → preparing → ready → served`, or `cancelled`) by polling
   `/api/bars/{slug}/orders/{id}` with the same `guest_token`.

### Staff queue
- Staff enter a shift code at `/staff`; the code identifies the bar and the role
  (`bartender` or `server`) and creates a signed staff session cookie.
- Queue lists the bar's active orders (oldest first), with items and notes. Staff advance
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
- Manage bar settings: name, tagline, slug, currency, (later) payments_enabled.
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

## Payments (designed now, wired later)

The Phase 3 guest payments design is accepted in
[ADR 0025](kb/decisions/0025-phase-3-payments-design.md) (owner-accepted 2026-12-28; the
#281 ledger migration and #282 stub provider seam are already shipped, while no Stripe
live integration, new Phase 3 payment-session migration, or secrets exist yet).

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
  pointing to void; comp/void also cancel active payments and expire open provider sessions),
  zero-total paid orders may still be cancelled normally, and acceptance rejects only orders
  whose stored status is `unpaid` (`paid`, `comped`, and legacy `not_required` remain
  acceptable regardless of the current bar flag). Currency support is an explicit
  table-driven 0/2-decimal allowlist; unsupported currencies are rejected with 422. `paid`
  is terminal — refunds are out of scope for Phase 3.
- Accepted additive schema (follow-up slices, not migrated on top of shipped #281 `payments`/`payment_events`):
  `payment_sessions` (including `provider_expire_pending` and expire retry columns),
  `payment_webhook_events`, `payment_review_events`, and `price_reentry_events` tables plus
  `orders.currency`, persisted `price_exponent_mode`, and price-reentry/menu-version fields;
  see ADR 0025 for columns, indexes, state machines, API/webhook contracts, and idempotency
  rules.
- Provider configuration is fail-closed via `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`,
  `PAYMENT_PROVIDER`, `PAYMENT_PROVIDER_SECRET`, `PAYMENTS_KILL_SWITCH`, and `PUBLIC_BASE_URL`.
  CI, pytest, and e2e use only the network-free `stub` provider (`StubPaymentProvider`,
  gated by `HOMEBAR_LOCAL_DB`). No live money moves until the owner validates Stripe test
  mode and explicitly approves/enables live mode.
- MVP UI shows prices and totals; if `payments_enabled` is off, no pay button.
- Phase 3 table orders (planned, #348–#350/#356) must follow the same payment contracts:
  with `payments_enabled = 0` they are created `not_required` with no provider calls; when
  enabled they use the same server-derived amounts/currency, acceptance gating, and staff
  comp/void rules. Table metadata never bypasses tenancy, amount, currency, or order-state
  checks.

## Restaurant Phase 3 — table QR ordering (planned, not yet shipped)

Epic #347 stages the restaurant pivot across #348–#356 while preserving existing bar and
payment flows. None of the table routes, schema, or UI listed here exist yet; each lands
with its slice:

- **Scope:** table data model and admin table management (#348); per-table QR token and QR
  generation/printing (#349); public `/t/{qr_token}` landing route and table-scoped guest
  ordering (#350); restaurant food/drink menu items and Opentap copy (#351); staff table
  view, filter, and table session close/clear (#352); admin tables/QR management UI (#353);
  table QR Playwright e2e + accessibility (#354); QR token lifecycle, rotation, and
  table-order access isolation (#355); payment/acceptance compatibility and docs (#356).
- **Planned schema:** a bar-scoped `tables` table (`id`, `bar_id`, label/number, unique
  opaque `qr_token`, `is_active`, timestamps) and server-derived table metadata on `orders`
  (#348/#350).
- **Planned API/routes:** public table QR resolution at `/t/{qr_token}` (#350); staff queue
  table metadata/filter and table close/clear (#352); admin
  `GET/POST/PATCH/DELETE /api/admin/tables` (#348/#349/#353).
- **Non-goals (Phase 3 core):** reservations, kitchen display routing, table-to-table
  transfer, online delivery/takeaway, tablet POS hardware, and live payment charges (live
  payments remain behind the Phase 3 human rollout gate).
- **Compatibility:** internal `bars`, `drinks`, and `/b/{slug}` names/flows stay supported;
  table orders will derive restaurant/table from the active QR token server-side and obey
  existing bar-isolation, amount/currency snapshot, order-state, acceptance, and comp/void
  contracts.

## Data model (see `migrations/0001_initial.sql`)

- `bars` — id, slug (unique), name, tagline, currency, payments_enabled, timestamps
  (internal compatibility name for restaurants/venues)
- `users` — admin accounts: id, bar_id, email (unique, case-insensitive), password_hash, role
- `shift_codes` — id, bar_id, code_hash (unique), label, role (`bartender`|`server`),
  created_by, created_at, expires_at, revoked_at
- `categories` — id, bar_id, name, sort_order, timestamps
- `drinks` — id, bar_id, category_id, name, description, price_cents, image_url,
  is_available, sort_order, timestamps (menu items; internal compatibility name)
- `orders` — id, bar_id, guest_token, guest_name, status, payment_status, total_cents, note,
  timestamps
- `order_items` — id, order_id, drink_id (nullable on delete), drink_name, unit_price_cents,
  quantity, note
- `order_events` — id, order_id, status, actor_role, created_at
- Phase 3 planned additions (#348/#350): `tables` and server-derived table metadata on
  `orders`; not yet migrated — see the Phase 3 section above.

## API sketch (prefix `/api`)

Public / guest:
- `GET /api/bars/{slug}` — bar info + categories + drinks (public fields)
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

Admin (admin session):
- `POST /api/auth/signup` (`{email, password, bar_name, slug}`) → creates bar + admin
- `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`
- `GET/PATCH /api/admin/bar` — settings incl. slug, tagline, payments_enabled (later)
- `GET/POST/DELETE /api/admin/shift-codes` (list never returns plaintext codes)
- `GET /api/admin/orders` — order history with filters

Exact request/response schemas are settled per-spec; keep fields snake_case and consistent
with the tables.

## Frontend routes (React Router or equivalent)

- `/` — landing: what Opentap is, links to admin login/signup and staff entry
- `/signup`, `/login` — host (admin) auth
- `/admin` — dashboard: menu manager, shift codes, orders history, bar settings, guest QR/link
- `/staff` — shift code entry; `/staff/queue` — live order queue; `/staff/menu` — menu manager
- `/b/:slug` — guest menu + cart + submit; `/b/:slug/orders` — my orders & live status
  (order confirmation state can be part of `/b/:slug` or its own route)

Mobile-first for guests and staff; admin can be desktop-friendly. No component library is
installed; add one only via a spec.

## Non-goals for the MVP

- Real payment processing, tabs, tips, refunds
- Inventory counting/depletion, recipes/ingredients, modifiers (e.g. "no ice" is only a free
  text note), drink photos upload (image_url is a URL only)
- Push notifications/websockets (polling is fine)
- Guest accounts, social features, analytics dashboards beyond basic order history
- Native apps, printing, offline mode, i18n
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
