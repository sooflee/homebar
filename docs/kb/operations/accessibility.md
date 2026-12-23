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
| Landing | `/` — heading `Homebar` + `Open menu` button (no health-status copy) |
| Guest menu + open cart dialog | `/b/demo-bar` — add Negroni, open `Cart (1)`, analyze menu and dialog |
| My orders | `/b/demo-bar/orders` — `localStorage.homebar_guest_token = 'demo-guest-token'`, seeded orders visible |
| Staff login | `/staff` — heading `Staff sign in` |
| Staff queue | `/staff/queue` — staff session via `DEMO-2345-6789`, heading `Order queue` |
| Admin login + signup | `/login`, `/signup` — headings `Log in`, `Create your bar` |
| Admin dashboard | `/admin` — demo admin login, heading `The Home Bar` + `Guest menu link` |
| Bar settings | `/admin/settings` — demo admin login, heading `Bar settings` |
| Order history | `/admin/orders` — demo admin login, heading `Order history` + order count |
| Shift codes | `/admin/shift-codes` — demo admin login, heading `Shift codes` |
| Not-found | `/this-page-does-not-exist`, `/b/does-not-exist` — `Page not found`, `Bar not found` |

Failures name the surface, each rule id/impact/help, and the failing node targets so CI
output is actionable. Every surface also saves a screenshot through
`screenshot(page, "<name>.png")` (published when `SHOT_DIR` is set). All states are
read-only, reusing the seeded demo fixtures from `scripts/seed_demo.py`, so the spec is
safe under `fullyParallel`.

## Severity rule

Only `critical` and `serious` axe violations fail the test. Fix violations in place in the
owning component/CSS; do not add rule exclusions or weaken the gate.

## QR accessible-name pattern

`frontend/src/pages/AdminPage.tsx` exposes the guest-menu QR code as one accessible image:
the wrapper `<div className="admin-qr-code" role="img" aria-label="QR code for <guestUrl>">`
carries the role and label, and the inner `<QRCodeSVG>` is marked `aria-hidden="true"`
`focusable="false"`. This avoids the `svg-img-alt` / `non-empty-title` serious violations on
the unnamed inner `<svg>` while keeping `getByRole('img', { name: 'QR code for ...' })`
working.

## Local commands

```sh
cd frontend && npx playwright test e2e/accessibility.spec.ts   # the gate
cd frontend && npx playwright test e2e/admin-qr.spec.ts         # QR role/label regression
```

## CI wiring

No workflow edit is needed: the CI `e2e` job runs `npm run test:e2e`, and
`frontend/playwright.config.ts` uses `testDir: './e2e'`, so the gate runs automatically in
the `mobile-chromium` project.

## WebKit

WebKit axe reporting stays in the persona simulation (`frontend/personas/` on Chromium +
WebKit, surfaced as recorded observations). Adding a WebKit project to the CI gate needs
workflow browser-install and serialized hot-path changes, so it is a follow-up.
