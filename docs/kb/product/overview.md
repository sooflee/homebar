# Product overview

**Status:** Current (MVP scope; see `docs/PRD.md` for the full requirements)

Homebar is an online drink-ordering app for home bars. A host (admin) runs a bar; guests
scan a QR code or open `/b/{slug}` on their phone, browse the menu, build a cart and submit an
order without an account. Bartenders/servers work the live order queue from a shift-code
session and keep the menu up to date. A few friends can each run their own bar from the same
deployment — bars are isolated by slug and staff sessions.

## Roles at a glance

| Role | Auth | Core capabilities |
|---|---|---|
| Guest | none (`guest_token` in localStorage) | view menu, place orders, track own orders |
| Server / Bartender | shift code → staff session cookie | order queue + status transitions, place orders for guests, manage categories/drinks/availability |
| Admin (host) | email + password → admin session cookie | everything staff can do, plus bar settings, shift codes, order history, (later) payments |

## Flow

1. Host signs up, gets a bar slug, adds menu and creates shift codes.
2. Guests order from `/b/{slug}`; orders land in the queue as `pending`. Staff can also
   create a walk-up order for a guest from `/staff/queue` using the inline "New walk-up order"
   form (optional guest name, available menu drinks and quantities).
3. Staff advance `pending → accepted → preparing → ready → served` (or `cancelled` before
   served). Each transition is recorded in `order_events`.
4. Guests track their own orders on the same device.

## Payments

Free today: `bars.payments_enabled = 0`, orders are created with `payment_status =
'not_required'`. Prices (`price_cents`), totals (`total_cents`), and payment status are
modeled now so a payment provider (Stripe / tap-to-pay) can be added later behind the flag.
No payment provider code exists yet — see `docs/PRD.md` "Payments (designed now, wired later)".

## Non-goals (MVP)

Inventory counts, recipes/modifiers, tabs/tips/refunds, push notifications/websockets, guest
accounts, native apps, printing, i18n.
