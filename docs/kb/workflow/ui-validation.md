# UI validation and PR screenshots

**Status:** Current

Frontend changes must be validated as a real user in a real browser, and the PR must show
what the user sees.

## Tooling

- **Playwright** (`@playwright/test`) in `frontend/`, config `frontend/playwright.config.ts`:
  headless Chromium, mobile viewport 390×844, testDir `frontend/e2e`.
- **`webServer`** starts two servers automatically:
  1. `bash ../scripts/e2e-backend.sh` → seeds `/tmp/homebar-e2e.db` with the demo bar via
     `scripts/seed_demo.py`, exports a local-only fake `SESSION_SECRET` so auth works
     in tests, sets `HOMEBAR_E2E_DISABLE_RATE_LIMITS=1` alongside `HOMEBAR_LOCAL_DB` so
     the repeated parallel suite sharing one client IP does not trip abuse throttles, and
     runs uvicorn on `127.0.0.1:8100` (`HOMEBAR_LOCAL_DB`). The bypass only activates when
     **both** env vars are set — production never sets either, and `make api-dev` does not
     set the flag, so rate limits stay active outside Playwright.
  2. Vite dev server on `127.0.0.1:4173` (proxies `/api` → `127.0.0.1:8100`).
- **Demo bar** (`scripts/seed_demo.py`, idempotent): slug `demo-bar`, "The Home Bar":
  - Classics: Negroni $12, Margarita $11, Old Fashioned $13
  - Beer & Wine: House Lager (unavailable/sold out), Red Wine $9
  - Zero Proof: Sparkling Water (price 0 → "Free")
  - Guest orders for `demo-guest-token`: `order-preparing` (Alex, preparing, Negroni +
    Margarita, total $23.00) and `order-served` (Alex, served, 2× Sparkling Water, Free).
    `order-other-guest` (Sam, pending, Red Wine) belongs to `other-guest-token` and must
    never appear for the demo guest. Demo order and event timestamps are relative to seed
    time (`T-2m` to `T-87m`), so seeded active orders stay fresh; the staff queue flags open
    orders older than 2 hours as stale (`Stale · <age>`) and sorts them after fresh orders.
  - Admin host login: `demo@example.com` / `demo-password` (a fixed local demo/test
    fixture seeded locally by `scripts/seed_demo.py`; local-only and never emitted by
    `--emit-sql`, not a production secret).
- **Local-only e2e fixtures** (`scripts/seed_demo.py --with-e2e-fixtures`, passed only by
  `scripts/e2e-backend.sh`; never emitted by `--emit-sql`): an isolated bar `history-bar`
  ("History Bar") with admin `history-host@example.com` / `history-password-123` and 24
  deterministic orders (1 pending, 1 preparing, 22 served) so admin order-history tests are
  not affected by parallel tests that mutate `demo-bar`.

## Screenshots

- `frontend/e2e/helpers.ts` exports `screenshot(page, name)`. It writes a full-page PNG into
  `process.env.SHOT_DIR` when set, otherwise does nothing — no PNGs are committed from tests.
- The build workflow sets `SHOT_DIR=/tmp/ui-shots`. The agent must call `screenshot()` for
  every important state (loaded, sold out, error/not-found, admin view, …).
- `.github/scripts/open-pr.sh` copies `SHOT_DIR/*.png|jpg|jpeg|webp` into a temp clone of the
  `pr-assets` orphan branch under `issue-<N>/<file>` (keeping earlier issues' folders, no
  binaries in `main`) and embeds them in the PR body:
  `![caption](https://github.com/sooflee/opentap/blob/pr-assets/issue-<N>/<file>?raw=true)`
  plus an "Open full size" link. Captions come from the agent result JSON `screenshots[]`
  matched by filename.
- The agent result also includes a `ui_validation` markdown paragraph describing the
  user-level flow it exercised.

## Commands

```sh
npm --prefix frontend run test:e2e          # all e2e (auto-starts seeded API + Vite)
SHOT_DIR=/tmp/shots npm --prefix frontend run test:e2e   # also save screenshots
cd frontend && npx playwright test e2e/guest-menu.spec.ts  # single file
cd frontend && npx playwright install webkit             # install the WebKit engine (once)
cd frontend && npm run test:e2e:webkit                   # golden path + a11y/touch/dialog + payment gates, WebKit 390×844
cd frontend && npx playwright test e2e/payment-display.spec.ts  # payment flag-off regression (Chromium)
```

CI runs the `e2e` job (`npm run test:e2e`, Chromium + performance budgets) and the parallel
`e2e-webkit` job (`npm run test:e2e:webkit`, config
`frontend/playwright.webkit.config.ts`, `testMatch`
`/(golden-path|accessibility|touch-targets|dialog-a11y|payment-display)\.spec\.ts$/`,
project `mobile-webkit`, `retries: 0` in CI and locally) so WebKit-only failures are never
hidden by retries. The WebKit gate covers the golden path, the axe accessibility gate, the
touch-target gate, the dialog-a11y keyboard/focus contract, and the `payment-display.spec.ts`
flag-off regression (`payments_enabled = 0`: guest order stays `not_required`, no pay/checkout
controls, zero provider/off-origin requests). Run the flag-off regression alone with
`cd frontend && npx playwright test e2e/payment-display.spec.ts` (or add
`--config playwright.webkit.config.ts` for WebKit). Each job installs only its own engine
(`npx playwright install --with-deps chromium` / `webkit`) and uses a per-browser Playwright
cache key. The default `npm run test:e2e` stays Chromium-only and fast.
`frontend/e2e/golden-path.spec.ts` is the north-star **party rehearsal**: host signup +
admin/shift code → staff builds the menu via `/staff/menu` (category + available drink) →
guest orders from the new bar's landing code → staff serves via `/staff/queue` → guest My
orders shows Served → admin order history shows the served order with items — all on the
newly created bar (it must stay green and be extended as new surfaces ship). The separate
seeded `demo-bar` specs stay unchanged.

## Writing a good e2e test (for agents)

- Navigate and interact like a user: `page.goto('/b/demo-bar')`, click buttons by role/text,
  assert with `expect(page.getByRole(...)).toBeVisible()` / `toContainText`.
- Cover the primary new behavior and at least one important state (sold out, error, empty,
  or second step). Never weaken an existing e2e test.
- If new demo data is needed, extend `scripts/seed_demo.py` without removing existing items.
- Keep tests deterministic: no network beyond the local app, no real timers/payments.
