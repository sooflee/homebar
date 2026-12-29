# Product overview

**Status:** Current (MVP scope; see `docs/PRD.md` for the full requirements)

Opentap is a **restaurant-first** table-ordering app for food and drinks, retaining existing
bar/walk-up ordering and payment capability. An operator (admin) runs a venue; guests scan a
table QR code at `/t/{qr_token}` (or open a venue's `/b/{slug}` guest link), browse Food and
Drinks, build a cart, and submit an order without an account. Bartenders/servers work the
live order queue from a shift-code session and keep the menu up to date. Existing
bar-ordering flows remain a compatibility path while restaurant table ordering (G9,
#347–#356) rolls out; venues are isolated by slug and staff sessions. Internal names
(`bars`, `bar_id`, `/b/{slug}`, `HOMEBAR_LOCAL_DB`) stay unchanged.

## Roles at a glance

| Role | Auth | Core capabilities |
|---|---|---|
| Guest | none (`guest_token` in localStorage) | view menu, place orders, track own orders |
| Server / Bartender | shift code → staff session cookie | order queue + status transitions, place orders for guests, manage categories/menu items (food or drink)/availability |
| Admin (host) | email + password → admin session cookie | everything staff can do, plus bar settings, shift codes, table/QR management, order history, and admin payments settings/re-entry/review UI (#339) |

## Flow

1. Host signs up, gets a bar slug, adds categories and menu items (marked as food or drink; existing rows default to drink) and creates shift codes.
2. Guests open the restaurant menu at `/b/{slug}` (or a table QR `/t/{qr_token}`), see clear Food and Drinks sections, and order; orders land in the queue as `pending`. If a drink becomes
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

### Table QR codes

Table-scoped orders share existing order/payment contracts: creation snapshots
`currency`/`price_exponent_mode` and sets `not_required` while `payments_enabled = 0`;
when enabled, positive totals start `unpaid` and zero totals `paid`. Acceptance gating,
comp/void, tenancy, and currency/order-state rules are unchanged. Covered by
`tests/test_table_orders.py`, `tests/test_payments.py`, and `tests/test_table_security.py`.

**Phase 3 scope/non-goals:** see `docs/PRD.md` — restaurant table QR ordering and
payment-flow compatibility are in scope; reservations, kitchen display/printing, split
bills, shared carts, POS/pay-at-table, delivery, and live payments are out.

Each dining table has an opaque `qr_token`; its public URL is the canonical origin plus
`/t/{qr_token}` (for example `https://app.example/t/demo-table-token`). The origin comes from
`PUBLIC_BASE_URL` (canonical `scheme://host[:port]`, matching the payments config; set to the
production app origin in `wrangler.jsonc`). Missing or invalid `PUBLIC_BASE_URL` fails closed
(500) rather than deriving a printable origin from the request `Host` header; only explicit
local dev/tests (`HOMEBAR_LOCAL_DB` set) fall back to the request origin. A table QR encodes
only that URL — never admin session data, guest tokens, or other secrets.

Admins generate per-table QR codes from `/admin/tables/qr` (linked from the admin dashboard):
the page lists the bar's tables, previews the selected active table's QR card (table label,
QR, and URL), offers SVG and PNG downloads, and provides a print-friendly card layout. The
server endpoint `GET /api/admin/tables/{table_id}/qr` is admin-only and bar-scoped: default
`?format=json` returns `{table, url, svg}`, `?format=svg`/`?format=png` return deterministic
in-process generated images (ISO/IEC 18004 byte mode, error correction M, versions 1–10; no
third-party QR service or native dependency), and `?download=1` sets an attachment filename
`table-<label>-qr.<ext>`. The stdlib-only encoder is isolated in `src/table_qr.py` because
the frontend's `qrcode.react` is browser-only and cannot run in the Python Worker or produce
server-side PNG downloads. Unknown or cross-bar tables return 404; inactive tables return 409
(`Table is inactive`) and their `/t/{qr_token}` URL resolves to the public 410
`Table is unavailable` state. Unknown or rotated-away tokens return 404.

Admins manage tables and their QR codes at `/admin/tables` (linked from the admin dashboard;
`/admin/tables/qr` remains a QR-focused entry to the same view). The page lists each table
with Active/Inactive and QR ready/QR disabled badges, creates and edits table labels
(1–80 characters, unique per bar, with inline validation and server error messages), and
deactivates or reactivates tables after confirmation. Creating a table generates its QR
token immediately; the selected active table shows its QR card preview, SVG/PNG download
links, and a print-friendly card. Rotating a QR code requires confirmation warning that old
printed codes stop working immediately and calls the admin-only, bar-scoped
`POST /api/admin/tables/{table_id}/qr/rotate` endpoint; the old `/t/{qr_token}` URL returns
404 right away, while inactive tables return 410 until reactivated. Loading, empty,
validation, and server error states are covered, and the UI never exposes admin sessions or
guest tokens.

Admins review order history at `/admin/orders` via `GET /api/admin/orders`, filtering by
status and an optional `From`/`To` date range. The UI's `From`/`To` text inputs accept typed
local calendar days in `YYYY-MM-DD` format (the placeholder; blank means no bound) in the
browser's timezone and convert them to UTC timestamp bounds (`start`/`end`) for the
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

## Payments

Free today: `bars.payments_enabled = 0`, orders are created with `payment_status =
'not_required'`. Prices (`price_cents`), totals (`total_cents`), and payment status are
modeled now so a payment provider (Stripe / tap-to-pay) can be added later behind the flag.
The Phase 3 design is **accepted** in
[ADR 0025](../decisions/0025-phase-3-payments-design.md) (hosted Stripe Checkout, additive
`payment_sessions`/`payment_webhook_events`/`payment_review_events`/`price_reentry_events`
schema on the shipped #281 `payments`/`payment_events` ledger, webhooks, comp/void,
stub-provider tests, human rollout gate). Shipped slices include #281/#282 (ledger + stub
seam/toggle), #284 (guest payment-status display), #286 (staff comp/void actions), #287 (payment
e2e + flag-off regression), #330 (schema migration), #331 (Stripe adapter, kill switch,
reconcile/expire helpers), #332 (order snapshots, acceptance gating, legacy fixups), #333
(staff checkout-session endpoint + shared `src/checkout.py` helper), #335 (admin
payment-review API), #336 (frontend money-mode migration), and #338 (admin price-reentry
endpoint); #283 (guest checkout), #334 (public webhook route + atomic state writes), #337
(comp/void extensions), #339 (admin payments settings/price-reentry/review UI + ops digest),
and #285 (Stripe webhook signature verification/parsing helpers) are also shipped.

No live money moves yet: production provider env is unset (fail-closed), `payments_enabled
= 0`, and the owner must approve live mode. All Phase 3 payment slices are shipped — see
`docs/PRD.md` "Payments (Phase 3 — implemented, gated off)".

Staff and admins can mark an `unpaid` order as `comped` or `void` via
`POST /api/staff/orders/{order_id}/payment` (`{action: "comp"|"void", reason?}`, reason
trimmed and ≤200 chars). The endpoint is bar-scoped, accepts bartender/server shift sessions
and admin sessions, rejects every other payment transition with 409, and appends one audit
row to `payment_action_events` per successful transition (actor role, action, from/to status,
bounded reason, timestamp). When a #281 `payments` ledger row exists for the order, the same
atomic batch updates its status and appends the matching `payment_events` row. `paid`
transitions, refunds, and `paid → void` remain out of scope; comp/void makes no provider
call itself (active `payment_sessions` rows are marked `cancelled` locally and provider
session expiry is armed via #337); staff/admin comp/void UI controls are API-only for now
(not part of the Phase 3 payment slices).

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
and make no payment or provider requests. The frontend contains no provider code, pay
button, or secrets; the guest checkout API shipped in #283 and the admin payments UI shipped
in #339, while the guest UI still has no pay button/checkout flow.

## Non-goals (MVP)

Inventory counts, recipes/modifiers, tabs/tips/refunds, push notifications/websockets, guest
accounts, native apps, receipt/kitchen printing, offline mode, i18n (printable table QR cards
are in Phase 3 scope).
