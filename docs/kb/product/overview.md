# Product overview

**Status:** Current (MVP scope; see `docs/PRD.md` for the full requirements)

Opentap is a restaurant-first table-ordering product. Today's shipped MVP runs a host's
bar/venue: guests open `/b/{slug}` (QR/link) on their phone, browse the menu, build a cart,
and submit an order without an account. Bartenders/servers work the live order queue from a
shift-code session and keep the menu up to date. A few friends can each run their own bar
from the same deployment — bars are isolated by slug and staff sessions. Internal
`bars`/`drinks` table names and `/b/{slug}` flows stay supported for compatibility.

Restaurant table QR ordering (`/t/{qr_token}`, tables, staff table views) is planned as
Phase 3 work (epic #347, slices #348–#355) and is not shipped yet; see the planned section
below.

## Roles at a glance

| Role | Auth | Core capabilities |
|---|---|---|
| Guest | none (`guest_token` in localStorage) | view menu, place orders, track own orders |
| Server / Bartender | shift code → staff session cookie | order queue + status transitions, place orders for guests, manage categories/drinks/availability |
| Admin (host) | email + password → admin session cookie | everything staff can do, plus bar settings, shift codes, order history, (later) payments |

## Flow

1. Host signs up, gets a bar slug, adds menu and creates shift codes.
2. Guests order from `/b/{slug}`; orders land in the queue as `pending`. If a drink becomes
   unavailable while it is in a guest's cart, `POST /api/bars/{slug}/orders` returns `409`
   with a named `detail` (`<Name> is not available`, or `<A> and <B> are not available` for
   several items) plus `unavailable_drink_ids`; the guest menu removes those cart lines, shows
   `<detail>. Removed from cart.`, refreshes the menu so the drink renders as `Sold out`, and
   disables `Place order` when the cart is empty. Responses without `unavailable_drink_ids`
   (such as legacy or generic errors) leave the cart unchanged. Staff can also
   create a walk-up order for a guest from `/staff/queue` using the inline "New walk-up order"
   form (optional guest name, available menu drinks and quantities, plus optional order and
   per-drink notes such as table numbers or "no ice"). The draft total shows a formatted zero
   (`$0.00`) until an item is selected; `Free` appears only for an actual zero-priced
   selection. After a walk-up order is created, the
   queue shows a `role="status"` confirmation (`Order added for <name>` or `Guest`), scrolls
   the new card into view once and focuses/highlights its heading, while keeping the
   oldest-first serving order. The confirmation and new-card highlight clear after a local
   action, and also clear once a later poll reports the tracked order is no longer in the
   active queue (for example when another staff device serves or cancels it). Queue cards
   label both per-drink notes (`Note: ...`, indented under the drink) and order-level notes
   (`Note: ...` in a card-level block after the item list) so notes cannot be misattributed
   to the wrong drink.
3. Staff advance `pending → accepted → preparing → ready → served` (or `cancelled` before
   served). Cancelling an active order asks the staff member to confirm first, while forward
   actions stay one-tap. Each transition is recorded in `order_events`.
4. Guests track their own orders on the same device at `/b/{slug}/orders`. Each order card
   labels both per-item notes (`Note: ...`, under the drink) and order-level notes
   (`Note: ...`, below the item list) so notes cannot be misattributed to the wrong drink or
   mistaken for a drink description.

Admins review order history at `/admin/orders` via `GET /api/admin/orders`, filtering by
status and an optional `From`/`To` date range. The UI's date inputs pick local calendar days
in the browser's timezone and convert them to UTC timestamp bounds (`start`/`end`) for the
selected local days; the API accepts both bare `YYYY-MM-DD` UTC days and
`YYYY-MM-DDTHH:MM:SSZ` timestamps. History rows expand via an explicit "Show items"/"Hide
items" disclosure to reveal items, notes, and timestamps, which are displayed in the browser's
local time.

## Layout

Opentap is mobile-first for guests and staff. Below `1024px` the main screens (landing, guest
menu and orders, staff queue, menu manager, and admin screens) use the narrow single-column
mobile layout. At `@media (min-width: 1024px)` every main shell widens to a centered
`max-width: 72rem` (~1152px at 1440px, filling 1024px) and the content-heavy screens use
two-column grids: guest menu categories, guest order cards, staff queue cards, menu manager
categories/drinks (with a two-column drink list), admin dashboard sections vs guest QR/share,
admin settings form vs guest link, shift-code form vs list, and admin order rows. Auth forms
and dialogs stay narrow and centered by design. Desktop layout assertions and screenshots
live in `frontend/e2e/desktop-layout.spec.ts`.

## Restaurant Phase 3 — table QR ordering (planned, not yet shipped)

The restaurant pivot is staged across #348–#356 while keeping existing bar and payment
behavior compatible. None of the table routes, schema, or UI listed here exist yet; each
lands with its slice:

- **Scope:** table data model + admin table management (#348), per-table QR token and QR
  generation/printing (#349), public `/t/{qr_token}` landing and table-scoped guest ordering
  (#350), restaurant food/drink menu items and Opentap copy (#351), staff table view/filter
  and table session close/clear (#352), admin tables/QR UI (#353), table QR e2e + a11y
  (#354), QR token lifecycle/rotation and table-order access isolation (#355), and
  payment/acceptance compatibility + docs (#356).
- **Non-goals:** reservations, kitchen display routing, table-to-table transfer, online
  delivery/takeaway, tablet POS hardware, and live payment charges.
- **Compatibility:** internal `bars`, `drinks`, and `/b/{slug}` names/flows remain supported.
  Table orders will derive `bar_id` and table metadata server-side from the active QR token;
  table metadata must never bypass bar isolation, server-side totals/currency snapshots,
  order-state transitions, acceptance gating, or comp/void rules. With `payments_enabled = 0`
  table orders will stay `not_required` with no provider calls.

## Payments

Free today: `bars.payments_enabled = 0`, orders are created with `payment_status =
'not_required'`. Prices (`price_cents`), totals (`total_cents`), and payment status are
modeled now so a payment provider (Stripe / tap-to-pay) can be added later behind the flag.
The Phase 3 design is **accepted** in
[ADR 0025](../decisions/0025-phase-3-payments-design.md) (hosted Stripe Checkout, additive
`payment_sessions`/`payment_webhook_events`/`payment_review_events`/`price_reentry_events`
schema on the shipped #281
`payments`/`payment_events` ledger, webhooks, comp/void, stub-provider tests, human rollout
gate); the #281 payments persistence migration and #282 local/test `StubPaymentProvider`
seam are already shipped, while no Stripe/live provider integration or secrets exist yet —
see `docs/PRD.md` "Payments (designed now, wired later)".

Staff and admins can mark an `unpaid` order as `comped` or `void` via
`POST /api/staff/orders/{order_id}/payment` (`{action: "comp"|"void", reason?}`, reason
trimmed and ≤200 chars). The endpoint is bar-scoped, accepts bartender/server shift sessions
and admin sessions, rejects every other payment transition with 409, and appends one audit
row to `payment_action_events` per successful transition (actor role, action, from/to status,
bounded reason, timestamp). When a #281 `payments` ledger row exists for the order, the same
atomic batch updates its status and appends the matching `payment_events` row. `paid`
transitions, refunds, `paid → void`, and provider calls remain out of scope; the staff/admin
comp/void UI is a follow-up.

Shared frontend display helpers live in `frontend/src/money.ts`: one `MoneyMode`
(`legacy_100` default | `minor_units`) and `{ mode }` option drive `formatMoney`,
`formatMoneyAmount`, `parseMoneyToMinorUnits`, and menu-manager input formatting. Legacy
mode keeps integer cents divided by 100 (e.g. USD `1250` -> `$12.50`, `Free` for 0);
`minor_units` uses the ADR 0025 currency exponent allowlist so zero-decimal `JPY`/`KRW`
`500` renders `¥500`/`₩500` and `USD` `500` renders `$5.00`. `formatPaymentStatus` maps
the stored status codes to human labels (`Not required`, `Unpaid`, `Paid`, `Comp`, `Void`),
and `paymentStatusLabel` renders those labels behind a visible `Payment:` prefix (e.g.
`Payment: Not required`), falling back to the raw status for unrecognized codes. Guest
menu/cart prices use the bar's current `currency` + `price_exponent_mode`; confirmation
cards use the order-create response snapshots. Guest order cards, staff queue cards, and
admin order history render totals/items with each order's `currency` +
`price_exponent_mode` snapshots, treating a NULL or missing snapshot mode as `legacy_100`
rather than the mutable bar mode. The menu manager hydrates/saves prices with the bar's
persisted mode and shared parser. Guests see the same payment status on My orders cards
and the order confirmation card only when the bar payload's `payments_enabled` is true;
when payments are disabled the guest pages render no payment-status text, no pay controls,
and make no payment or provider requests. The only payment seam is the documented comment
in that module — no provider code, pay button, or secrets belong in the frontend until
`payments_enabled` is turned on in Phase 3.

## Non-goals (MVP)

Inventory counts, recipes/modifiers, tabs/tips/refunds, push notifications/websockets, guest
accounts, native apps, printing, i18n.
