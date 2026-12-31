# Accessibility gate (axe critical/serious)

**Status:** Current (issue #55, serves G8 + G7).

Shipped pages are gated in the Playwright e2e suite by `frontend/e2e/accessibility.spec.ts`.
Each surface must have **zero `critical` and `serious` axe violations**; `moderate` and
`minor` findings are ignored by the gate (no `disableRules` or element exclusions are used).
This is the G8 Phase 2 exit bar: "axe finds zero serious/critical issues on shipped pages".

## Gate file and covered states

`frontend/e2e/accessibility.spec.ts` imports `@axe-core/playwright` (already a devDependency
used by `frontend/personas/helpers.ts`) and runs `AxeBuilder` on fully loaded states after
waiting for the page heading / key content. One test per surface:

| Surface | Path / setup |
|---|---|
| Landing | `/` — heading `Opentap` + `Open menu` button (no health-status copy) |
| Guest menu + open cart dialog | `/b/demo-bar` — add Negroni, open `Cart (1)`, analyze menu and dialog |
| Guest table menu + cart + confirmation | `/t/demo-table-token` — seeded Table 4, add Negroni, open cart, place order, analyze menu, dialog, and confirmation |
| My orders | `/b/demo-bar/orders` — `localStorage.homebar_guest_token = 'demo-guest-token'`, seeded orders visible |
| Staff login | `/staff` — heading `Staff sign in` |
| Staff queue | `/staff/queue` — staff session via `DEMO-2345-6789`, heading `Order queue` |
| Staff table sessions + filter | `/staff/queue` — staff session, heading `Table sessions`, `Filter by table` set to `Table 4`, filtered queue |
| Staff menu manager | `/staff/menu` — staff session via `DEMO-2345-6789`, heading `Menu manager` + `Categories`/`Menu items` + `Negroni` |
| Admin menu manager | `/staff/menu` — demo admin login, heading `Menu manager` + `The Home Bar` + `Negroni` |
| Open feedback dialog | `/b/demo-bar` — click `Send feedback`, dialog named `Send feedback` with `Type`/`Message` controls (not submitted) |
| Open walk-up order form | `/staff/queue` — staff session, click `New walk-up order`, `aria-expanded="true"`, region with `Margarita`, quantity `1` so item-note renders (not submitted) |
| Admin login + signup | `/login`, `/signup` — headings `Log in`, `Create your restaurant` |
| Admin dashboard | `/admin` — demo admin login, heading `The Home Bar` + `Guest menu link` |
| Admin tables | `/admin/tables` — demo admin login, heading `Tables`, `Tables list`, selected `Table 4` + QR image |
| Admin table QR | `/admin/tables/qr` — heading `Table QR codes`, selected `Table 4` QR, then inactive `Table 12` notice |
| Restaurant settings | `/admin/settings` — demo admin login, heading `Restaurant settings` |
| Order history | `/admin/orders` — demo admin login, heading `Order history` + order count |
| Shift codes | `/admin/shift-codes` — demo admin login, heading `Shift codes` |
| Not-found | `/this-page-does-not-exist`, `/b/does-not-exist` — `Page not found`, `Restaurant not found` |

Failures name the surface, each rule id/impact/help, and the failing node targets so CI
output is actionable. Every surface also saves a screenshot through
`screenshot(page, "<name>.png")` (published when `SHOT_DIR` is set). Most states are
read-only against the seeded demo fixtures from `scripts/seed_demo.py`; the table/legacy
confirmation tests each submit one guest order with a unique guest name (no shared fixture
mutation), so the spec stays safe under `fullyParallel`.

## Restaurant table QR ordering e2e coverage

`frontend/e2e/table-ordering.spec.ts` covers the restaurant table journey end to end on the
mobile viewport, using the seeded demo tables in `scripts/seed_demo.py`:

- `Table 4` (`/t/demo-table-token`, active) and `Table 12` (`/t/demo-table-inactive-token`,
  inactive) are seeded idempotently; `tests/test_seed_demo.py` asserts the emitted D1 SQL
  contains them and re-seeding keeps one active and one inactive row.
- Guest journey: open the table QR URL, browse the menu, add items, see the table label in
  the cart/confirmation/orders page, place the order, and track it at
  `/t/demo-table-token/orders` (axe checks on menu, confirmation, and tracked orders).
- Staff journey: sign in with the demo shift code, open `/staff/queue`, filter to `Table 4`,
  and see the table label and guest order in the queue.
- Admin journey: sign in as the demo admin and open `/admin/tables/qr` to verify the table's
  QR preview and public table URL.
- Recovery and compatibility: unknown/inactive QR tokens show the `Table unavailable` state
  with a `Back to Opentap` link (axe checked), the empty-menu and load-error/retry states
  are covered, and the legacy `/b/demo-bar` flow still places a tableless order with
  payments off.

Screenshots: `table-menu.png`, `table-cart.png`, `table-order-success.png`,
`table-order-tracked.png`, `table-ordering-staff-queue.png`, `table-ordering-admin-qr.png`,
`table-unavailable-invalid.png`, `table-unavailable-inactive.png`, `table-menu-empty.png`,
`table-menu-error.png`, `table-menu-retry.png`, `table-legacy-order-success.png`
(`a11y-table-*`, `a11y-staff-table-sessions.png`, `a11y-admin-tables.png`, and
`a11y-admin-table-qr*.png` in the accessibility spec).

## Dialog keyboard and focus contract

Custom modal dialogs (`role="dialog"` + `aria-modal="true"`) use the shared
`frontend/src/useModalDialog.ts` hook so axe's static checks are backed by real keyboard
behavior:

- On open, focus moves into the dialog — the first focusable control in DOM order (the header
  `Close` button in both current dialogs), or the dialog container (`tabIndex={-1}`) when it
  has no focusable controls.
- While open, Tab and Shift+Tab are trapped within the dialog and wrap from last to first and
  first to last; focus never lands on background controls.
- Escape (`preventDefault()`) closes the dialog through the same path as its Close button.
- On close/unmount, focus returns to the recorded trigger if it is still connected and not
  disabled (closing the cart after ordering or emptying it skips restoration when `Cart` is
  disabled). Dialogs pass their trigger element to `useModalDialog` via `triggerRef`
  (`GuestMenu` cart button, `FeedbackForm` trigger), so restoration works after pointer/tap
  activation on WebKit/Safari even though those engines do not focus the button. When no
  trigger ref is supplied, the hook falls back to `document.activeElement` only if it is an
  `HTMLElement` other than `document.body`/`document.documentElement`.
- Existing roles, `aria-modal`, `aria-labelledby`, accessible names, and visual styles are
  unchanged.

Applied to the guest cart dialog (`frontend/src/GuestMenu.tsx`) and the shared feedback
dialog (`frontend/src/FeedbackForm.tsx`, covering guest menu, My orders, and staff queue).
Behaviour is covered by Vitest (`frontend/src/test/FeedbackForm.test.tsx`,
`frontend/src/test/GuestMenu.test.tsx`) and Playwright
(`frontend/e2e/dialog-a11y.spec.ts`).

## Document titles (WCAG 2.4.2)

Every routed page sets a page-specific `document.title` of the form `"<Page> — Opentap"`
(em dash, spaces) through the shared `frontend/src/usePageTitle.ts` helpers
(`formatPageTitle(page)` and `usePageTitle(page)`), so tabs, browser history, and screen-reader
page-load announcements distinguish screens instead of all reading the static `Opentap`
fallback in `frontend/index.html`. The hook (not a route list) sets the title from each
component's state:

- Landing `/`: `Restaurant ordering — Opentap`.
- Guest menu `/b/:slug`: `Loading menu` / `Restaurant not found` / `Could not load menu` /
  `<bar name> menu` (e.g. `The Home Bar menu — Opentap`).
- My orders `/b/:slug/orders`: `Loading orders` / `Restaurant not found` / `Could not load orders` /
  `Your orders`.
- Staff: `/staff` `Staff sign in`, `/staff/queue` `Order queue` (or `Staff sign in required`
  when signed out), `/staff/menu` `Menu manager`.
- Host auth: `/login` `Log in`, `/signup` `Create your restaurant`, `/admin` `Admin` (or
  `Could not load admin`), `/admin/settings` `Restaurant settings`, `/admin/orders` `Order history`,
  `/admin/shift-codes` `Shift codes`.
- Fallbacks: unmatched routes `Page not found`; `ErrorBoundary` recovery screen
  `Something went wrong` (set via `formatPageTitle` in `componentDidCatch`).

The static `<title>Opentap</title>` in `index.html` stays as the initial fallback before React
mounts. Covered by `frontend/src/test/pageTitles.test.tsx`,
`frontend/src/test/ErrorBoundary.test.tsx`, and `frontend/e2e/page-titles.spec.ts` (plus the
title assertion in `frontend/e2e/error-boundary.spec.ts`).

## Severity rule

Only `critical` and `serious` axe violations fail the test. Fix violations in place in the
owning component/CSS; do not add rule exclusions or weaken the gate.

## My orders live status announcements

`frontend/src/pages/GuestOrdersPage.tsx` renders one persistent, visually hidden live region
(`p.orders-live-region`, `role="status"`, `aria-live="polite"`, `aria-atomic="true"`,
`aria-label="Order status updates"`) for the whole ready state, including the empty state.
In `poll()`, fetched orders are diffed by `id` against the previous poll; only status changes
on existing orders are announced, formatted as `Order for <guest_name> (<drink> × <qty>):
<Status>` (or `Order ...` with a blank guest name) using `statusLabel`. Initial load and
unchanged or newly appearing orders stay silent, and the region text is not cleared or
rewritten on unchanged polls. Covered by `frontend/src/test/GuestOrdersLiveRegion.test.tsx`
and the `announces polled order status changes` Playwright test in
`frontend/e2e/guest-orders.spec.ts`.

Sighted guests also see a visible helper line
(`p.orders-auto-refresh`, text `Status updates automatically while this page is open`)
directly below the header and above the order list whenever at least one displayed order
has an active status (`pending`, `accepted`, `preparing`, `ready`, via the existing
`hasActiveOrders` / `ACTIVE_STATUSES` logic). It is not a second live region (no `role` /
`aria-live`), and it is omitted in the empty state and when every order is terminal
(`served` or `cancelled`). Covered by `frontend/src/test/GuestOrdersPage.test.tsx` and the
`shows the auto-update helper while an order is active` / `hides the auto-update helper once
all orders are served` Playwright tests in `frontend/e2e/guest-orders.spec.ts`.

When a poll fails in the ready state (non-OK response other than the table-token case below,
or a network/JSON parse error), the page keeps the last known orders and shows a polite inline
status (`p.orders-poll-error`, `role="status"`, `aria-live="polite"`, text
`Couldn't refresh order status — retrying…`) in the same slot as the auto-refresh helper,
hiding the helper while failures persist. Polling continues on the 3-second schedule while
active orders remain, so the status persists across consecutive failures and clears on the
first successful poll (restoring the helper if active orders remain). It is separate from the
named `orders-live-region`, whose status-change announcements are unchanged. In table mode,
a 404 or 410 on a polled orders fetch stops polling and transitions to the existing
`Table unavailable` (`not-found`) view without a retry form; bar-mode 404/410 polls are
treated as generic poll failures. Covered by the `GuestOrdersPage polling failures` Vitest
block in `frontend/src/test/GuestOrdersPage.test.tsx` and the `My orders polling failures`
Playwright block in `frontend/e2e/guest-orders.spec.ts`.

## Guest cart live status announcements

`frontend/src/GuestMenu.tsx` renders one persistent, visually hidden live region
(`p.cart-live-region`, `role="status"`, `aria-live="polite"`, `aria-atomic="true"`,
`aria-label="Cart updates"`) for the whole ready state, including when the cart is empty and
while the cart dialog is open or closed. It starts empty and stays mounted across cart updates.
Activating `Add <drink>` or the cart `−` / `+` steppers updates it without moving focus from
the activated control:

- Add: `<Drink> added. Cart: <n> item(s), <total>.` (using `formatMoney`, so a zero-price
  drink reads `Free`). At the 99-quantity cap it announces
  `<Drink> quantity 99. Cart: <n> item(s), <total>.` rather than claiming another was added.
- Stepper while the line remains: `<Drink> quantity <newQuantity>. Cart: <n> item(s), <total>.`
- Removing a line while others remain: `<Drink> removed. Cart: <n> item(s), <total>.`
- Removing the last item: `<Drink> removed. Cart is empty.` (the dialog closes as before.)

Counts are the total quantity across cart lines (matching the visible `Cart (n)` button), with
singular `1 item`. Note/name/order-note edits, opening/closing the cart, reorder prefill, and
submission errors remain silent. A successful order submission clears the cart announcement to
`''`; the post-submit confirmation remains a `role="status"` section (`section.order-success`)
and now carries `aria-label="Order confirmation"` so the two status regions are
distinguishable. Covered by `frontend/src/test/GuestMenu.test.tsx`,
`frontend/src/test/GuestReorder.test.tsx`, `frontend/src/test/guestFunnel.test.tsx`, and
`frontend/e2e/guest-cart-announcements.spec.ts`.

## QR accessible-name pattern

`frontend/src/pages/AdminPage.tsx` exposes the guest-menu QR code as one accessible image:
the wrapper `<div className="admin-qr-code" role="img" aria-label="QR code for <guestUrl>">`
carries the role and label, and the inner `<QRCodeSVG>` is marked `aria-hidden="true"`
`focusable="false"`. This avoids the `svg-img-alt` / `non-empty-title` serious violations on
the unnamed inner `<svg>` while keeping `getByRole('img', { name: 'QR code for ...' })`
working.

## Repeated row-action accessible names (WCAG 2.5.3 / 4.1.2)

When a list repeats the same action label on every row, give each button a target-specific
`aria-label` that starts with the visible label (so Label in Name still holds) while leaving
the visible text, styling, disabled state, and click behavior unchanged:

- `frontend/src/pages/StaffQueuePage.tsx` order actions:
  `aria-label={`${action.label} order for ${name}`}` where `name` is the trimmed guest name
  or `Guest` for blank — e.g. `Accept order for Alex`, `Cancel order for Sam`, `Mark ready
  order for Riley`. When two or more active orders resolve to the same base display name
  (including multiple unnamed `Guest` orders), the card `h2` visibly shows only the base name
  (`Riley`, `Guest`) and appends the disambiguating detail `placed <local order time>` inside a
  `.visually-hidden` span, so the heading's accessible name is e.g. `Riley placed 12/26/2026,
  3:31:47 AM`; action labels use the same detail (`Accept order for Riley placed 12/26/2026,
  3:31:47 AM`). If the formatted times also match, `#<first 6 id chars>` is appended to make
  the names distinct. The single visible `<time>` line stays directly beneath the heading, but
  for these disambiguated cards it is marked `aria-hidden="true"` so the timestamp is not
  announced twice (the heading already carries `placed <time>`); unique-name cards keep an
  unmodified accessible `<time>` line as the single timestamp source. Visible button text
  stays `Accept` / `Cancel` /
  `Start preparing` / `Mark ready` / `Mark served`, and unique-name orders keep the plain
  heading and `Accept order for <name>` labels.
- `frontend/src/pages/AdminShiftCodesPage.tsx` revoke actions:
  `aria-label={`Revoke shift code ${code.label || 'Unlabeled'} created ${formatTime(code.created_at)}`}`
  — the visible text stays `Revoke`.
- `frontend/src/MenuManager.tsx` category actions:
  `aria-label={`Edit category ${category.name}`}` and
  `aria-label={`Delete category ${category.name}`}` — e.g. `Edit category Classics`,
  `Delete category Beer & Wine`; visible text stays `Edit` / `Delete`.
- `frontend/src/MenuManager.tsx` menu item actions:
  `aria-label={`${drink.is_available ? 'Mark sold out' : 'Mark available'} ${drink.name}`}`,
  `aria-label={`Edit item ${drink.name}`}`, and
  `aria-label={`Delete item ${drink.name}`}` — e.g. `Mark sold out Negroni`,
  `Mark available House Lager`, `Edit item Negroni`, `Delete item Negroni`; visible text
  stays `Mark sold out` / `Mark available` / `Edit` / `Delete`.
- `frontend/src/pages/GuestOrdersPage.tsx` reorder links:
  `aria-label={`Order again: ${describeOrder(order)} placed ${formatTime(order.created_at)}`}`
  — e.g. `Order again: Order for Alex (Negroni × 1, Margarita × 1) placed …`; visible text
  stays `Order again` and the `?reorder=<order.id>` URL is unchanged.

Screen-reader and voice-control users can then target the right row instead of hearing
repeated bare `Accept` / `Cancel` / `Revoke` / `Edit` / `Delete` / `Order again` names.
Covered by `frontend/src/test/StaffQueuePage.test.tsx`,
`frontend/src/test/AdminShiftCodesPage.test.tsx`,
`frontend/src/test/MenuManager.test.tsx`, `frontend/src/test/GuestReorder.test.tsx`,
`frontend/e2e/staff-queue.spec.ts` (`repeated order actions have distinct accessible
names`), `frontend/e2e/admin-shift-codes.spec.ts` (`repeated revoke buttons have distinct
accessible names`), `frontend/e2e/menu-manager.spec.ts` (`repeated menu-manager row actions
have distinct accessible names`), and `frontend/e2e/guest-orders.spec.ts` (`repeated Order
again links have distinct accessible names`, plus `frontend/e2e/staff-queue.spec.ts`'s
`same-name queue cards have distinct headings and action names`). Two menu rows with the same
name or non-queue rows with identical guest name, items, and creation time still share a name
by design; disambiguating those is a possible follow-up. Staff queue cards with the same guest
name (or multiple unnamed `Guest` orders) are disambiguated as described above; unit coverage
of the `aria-hidden` `<time>` (duplicate-name vs unique-name) lives in
`frontend/src/test/StaffQueuePage.test.tsx` (`hides the duplicate visible timestamp from
assistive tech on same-name cards only`), and the staff queue e2e specs assert the same
attribute split.

## Guest phone touch targets (44x44 CSS px)

Guest-reachable phone controls that guests tap repeatedly one-handed are at least
**44x44 CSS px** (`2.75rem` at the 16px root), matching the staff queue convention. The sizes
are applied unconditionally (no media query) and keep existing padding, gaps, radii, colors,
and font sizes so the 390px cart layout still fits.

| Surface | Control | Selector |
|---|---|---|
| Guest menu `/b/:slug` | `Add <drink>` pills | `.drink-add` (`min-height: 2.75rem`) |
| Guest menu `/b/:slug` | `My orders` link | `.menu-orders-link` (`min-height: 2.75rem`) |
| Guest menu / My orders | `Send feedback` trigger | `.feedback-trigger` (`min-height: 2.75rem`) |
| Guest cart dialog | `Close` | `.cart-close` (`min-height: 2.75rem`) |
| Guest cart dialog | `Decrease` / `Increase` steppers | `.cart-stepper button` (`2.75rem` square) |
| Guest cart dialog | `Note for <drink> (optional)` inputs | `.cart-line-note input` (`min-height: 2.75rem`) |
| Guest cart dialog | `Name (optional)` / `Order note (optional)` | `.cart-field input`, `.cart-field textarea` (`min-height: 2.75rem`) |
| Guest feedback dialog | `Close` | `.feedback-close` (`min-height: 2.75rem`) |
| Guest feedback dialog | `Type` select / `Message` textarea | `.feedback-field select`, `.feedback-field textarea` (`min-height: 2.75rem`) |
| My orders `/b/:slug/orders` | `Back to menu` link | `.orders-back-link` (`min-height: 2.75rem`) |
| My orders `/b/:slug/orders` | `Order again` link | `.order-again-link` (`min-height: 2.75rem`) |

`Send` in the feedback dialog (`.feedback-send`) is already `min-height: 3rem`. Out of scope:
other admin/staff forms and any redesign of cart layout or spacing. Axe does not flag target
size, so the rule is gated by `frontend/e2e/touch-targets.spec.ts` at the 390x844 viewport: it
measures `boundingBox()` width and height >= 44 for each control above and asserts the
three-drink cart and feedback dialogs and page have no horizontal overflow
(`scrollWidth <= clientWidth` / `<= 390`). It is read-only against the seeded demo bar and
runs on Chromium and WebKit.

## Admin, login, and menu-manager touch targets (44x44 CSS px)

Issue #212 extends the 44x44 target convention to admin/staff surfaces:

| Surface | Control | Selector |
|---|---|---|
| Admin login/signup | `Sign up` / `Log in` switch link | `.host-auth-switch a` (`min-height`/`min-width: 44px`) |
| Admin dashboard | `View guest menu` link | `.admin-guest-link` (plus `.admin-sections a`; `min-height`/`min-width: 44px`) |
| Admin dashboard | guest-menu URL link | `.admin-guest-url a` (`min-height`/`min-width: 44px`, `max-width: 100%`, wraps at 320px without horizontal overflow) |
| Menu manager | `Available` checkbox label wrapping the native input + text | `.menu-form .field-checkbox .checkbox-label` (`min-height`/`min-width: 44px`) |

The checkbox stays a native `<input type="checkbox">` with role `checkbox`, accessible name
`Available`, and Space toggling; only the wrapping `<label>` carries the larger hit area.
Covered by `frontend/e2e/touch-targets.spec.ts` at 390x844 and 320x568 on Chromium and
WebKit, including toggling the checkbox with keyboard Space.

## Local commands

```sh
cd frontend && npx playwright test e2e/accessibility.spec.ts   # the gate
cd frontend && npx playwright test e2e/table-ordering.spec.ts    # table QR e2e journey
cd frontend && npx playwright test e2e/dialog-a11y.spec.ts      # dialog keyboard/focus contract
cd frontend && npx playwright test e2e/touch-targets.spec.ts   # 44x44 touch targets
cd frontend && npx playwright test e2e/admin-qr.spec.ts         # QR role/label regression
```

## CI wiring

CI runs two parallel jobs: `e2e` runs `npm run test:e2e` (Chromium + performance budgets),
and `e2e-webkit` runs `npm run test:e2e:webkit`, so the gate runs in CI on both browsers:

- **Chromium:** `frontend/playwright.config.ts` uses `testDir: './e2e'`, so the gate runs
  automatically in the `mobile-chromium` project.
- **WebKit:** `frontend/playwright.webkit.config.ts` matches
  `/(golden-path|accessibility|touch-targets|dialog-a11y|payment-display)\.spec\.ts$/`, so the `mobile-webkit`
  run executes the golden path, the axe gate, the touch-target gate, and the dialog-a11y
  contract.

## WebKit

WebKit axe reporting also runs in the persona simulation (`frontend/personas/` on Chromium +
WebKit, surfaced as recorded observations), and now the CI accessibility gate itself runs on
WebKit through `frontend/playwright.webkit.config.ts` (issue #111).

## Shift code creation and copy announcements

`frontend/src/pages/AdminShiftCodesPage.tsx` renders the created-code panel as a
`<section aria-labelledby="new-shift-code-heading">` with a visible `h2` "New shift code"
(`tabIndex={-1}`). When a code is created, focus moves to that heading; since the panel
precedes the creation form in DOM order, one Tab from the heading lands on the **Copy code**
button. The one-time code and "This code will not be shown again." warning sit inside a
`div role="status" aria-live="polite" aria-atomic="true"` so the code is announced on
insertion, and a second `p role="status"` announces copy results
("Code copied to clipboard." / "Could not copy code. Copy it manually.") alongside the
existing button label swap. Covered by `frontend/src/test/AdminShiftCodesPage.test.tsx` and
the `a new shift code is announced, focused, and Copy code is reachable by keyboard`
Playwright test in `frontend/e2e/admin-shift-codes.spec.ts`.
