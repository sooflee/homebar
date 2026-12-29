# System overview

**Status:** Current

Opentap is two Cloudflare pieces behind one public origin, plus a local-dev setup that runs
the same FastAPI app on SQLite.

```text
Guest / Staff / Admin browser
        │  https://homebar-8d5.pages.dev   (Cloudflare Pages project "homebar")
        ▼
Cloudflare Pages ── React SPA build (frontend/dist)
   functions/[[path]].js      → serve static asset, else index.html (SPA fallback)
   functions/api/[[path]].js  → proxy /api/* to the Worker
        │
        ▼
Cloudflare Worker "homebar"  (https://homebar.priceguess.workers.dev)
   FastAPI app (src/main.py via src/worker.py, workers.asgi)
   ├── /api/* JSON routes
   ├── /api/docs, /api/openapi.json (local-dev only: HOMEBAR_LOCAL_DB set; 404 in production)
   └── /{path:path} → env.ASSETS (SPA copy) or JSON 404 for unknown /api/*
   env.DB (D1 binding) → D1 database "homebar-db"
```

Local dev:

```text
Vite :5173 ──/api──► uvicorn :8100 ──► SQLite file (homebar.db or :memory: in tests)
Playwright :4173 ──/api──► uvicorn :8100 ──► seeded /tmp/homebar-e2e.db
```

## Key components

- **`src/main.py`** — composition root: `create_app()`, lifespan, health route, static
  catch-all, and one-time router registration (feature PRs don't edit it).
- **`src/deps.py`** — `get_db()` dependency + `DbSession` annotation.
- **`src/routes_auth.py`, `routes_public.py`, `routes_staff.py`, `routes_admin.py`** — domain
  router slots (prefixes `/api/auth`, `/api/bars`, `/api/staff`, `/api/admin`); plus
  **`src/routes_internal.py`** (`/api/internal`, bearer `ERROR_MONITOR_TOKEN`) serving
  `GET /api/internal/error-digest` for the Error monitor workflow (issue #54). Features add
  endpoints here, never in `main.py`. `routes_public.py` serves
  `GET /api/bars/{slug}` (public menu, from issue #2), guest order routes (a `409` for
  unavailable drinks names every offending drink and returns `unavailable_drink_ids` in
  first-seen order; staff `POST /api/staff/orders` shares the same helper and payload), and
  `POST /api/bars/client-errors` (bounded client error reports stored in `client_errors` and
  logged to `homebar.client_errors`, from issue #43; the four public write routes reject
  lone-surrogate JSON strings in keys or values with a static `422{"detail":
  "Invalid UTF-8 string"}` before Pydantic validation or any DB write, issue #104);
  the same shared lone-surrogate JSON guard (`reject_non_utf8_json`) also covers
  `POST /api/staff/feedback` and `POST /api/staff/orders` (issue #123);
  `routes_staff.py` serves shift sessions,
  the order queue, `/api/staff/menu/categories` + `/api/staff/menu/drinks` CRUD
  (staff/admin, bar-scoped; issue #7), staff/admin payment comp/void (#286), and
  `POST /api/staff/orders/{order_id}/checkout-session` for walk-up checkout sessions (#333);
  `routes_admin.py` also serves `/api/admin/payment-reviews` (#335) and
  `/api/admin/bar/price-reentry` (#338).
- **`src/menu.py`** — menu queries and serializers shared by public and staff routes:
  `fetch_public_menu` (bar, categories, drinks) plus category/drink fetch + validation helpers
  (`is_valid_image_url`); Worker-safe (no `sqlite3`/`local_db`).
- **`src/payments.py`** — payment ledger/state machine (#281/#286), admin payment-review
  helpers (#335), fail-closed provider config seam (`stub` local/test provider and stdlib
  HTTPS/REST `StripeProvider` adapter with injectable transport, kill switch, canonical
  `PUBLIC_BASE_URL`), reconciliation/expire maintenance helpers (#331), and pure Stripe
  webhook verification/parsing helpers (`verify_stripe_signature`, `parse_stripe_event`,
  `verify_and_parse_stripe_event`: stdlib HMAC-SHA256 over raw request bytes, timestamp
  tolerance, payload size cap, event allowlist validation, redacted errors), plus the public
  webhook route (`POST /api/bars/payments/webhook`, #334) with ADR 0025 atomic idempotent
  state writes (`batch_changes`). Worker-safe (no `sqlite3`/`local_db`).
- **`src/checkout.py`** — shared Worker-safe Checkout Session helper (#333): per-attempt
  `payment_sessions` lifecycle, provider idempotency/leases, kill switch, supported-currency
  allowlist, and checkout rate limits; called by the staff walk-up checkout route (guest
  checkout #283 remains a later slice).
- **`src/security_headers.py`** — pure ASGI middleware installed in `create_app()` after error
  logging (outermost), setting/replacing the canonical security headers (`Content-Security-Policy`
  with `frame-ancestors 'none'`, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`,
  `Permissions-Policy`, `Strict-Transport-Security`) on every response including 404/500. The
  same headers are applied by Pages Functions (`functions/_lib/security-headers.js`) and static
  `frontend/public/_headers`. `/api/docs` + `/api/openapi.json` are enabled only when
  `HOMEBAR_LOCAL_DB` is set (local dev); production returns JSON 404 (issue #82).
- **`src/error_logging.py`** — pure ASGI middleware installed in `create_app()`. An unhandled
  exception on `/api` or `/api/*` emits one sorted-JSON line to `homebar.server_errors`, best-
  effort inserts a bounded, redacted row into `server_errors` (nullable `bar_id` resolved from
  the public slug or a validated staff/admin session), and returns the stable generic
  `{"detail": "Internal server error"}` 500 response; handled HTTP/validation/404 errors and
  non-`/api` requests are untouched (issue #53). Records include `release` and are pruned by
  `src/error_store.py` (30 days / newest 1000 rows per table, best effort; issue #68).
- **`src/release.py`** — resolves `RELEASE` (Workers env binding / process env; full git SHAs
  normalized to 7 chars); `/api/health` returns `{"status","database","release"}` and error
  reports/logs carry the same release (issue #75).
- **`src/db.py`** — `Database` protocol + `D1Database` (JsProxy → Python via `to_py()`).
- **`src/local_db.py`** — `LocalDatabase` SQLite adapter; imported lazily for local dev/tests
  only (Pyodide on Workers has no `sqlite3`).
- **`src/worker.py`** — Workers entrypoint: ASGI app via `workers.asgi.entrypoint(app)` plus a
  `scheduled` Cron Trigger handler (`wrangler.jsonc` `triggers.crons` = `*/15 * * * *`) that
  calls `run_scheduled_payments` for bounded payment reconciliation/expire retries, failing
  closed without provider calls when config is unavailable or invalid.
- **`frontend/`** — React 19 + Vite + TypeScript SPA with `react-router-dom`; `/api` proxy to
  `127.0.0.1:8100` in dev. Root `ErrorBoundary.tsx` renders a recovery screen for uncaught
  render errors and `errorReporting.ts` posts bounded, token-redacted reports with the app
  `release` (plus global `error`/`unhandledrejection` handlers installed in `main.tsx`); Vite
  injects `__APP_RELEASE__` + `<meta name="homebar-release">` at build time. Pages are auto-discovered: each
  `frontend/src/pages/<Name>Page.tsx` exports `path` + a default component
  (`import.meta.glob` in `src/routes.tsx`); own CSS per page/component.
  `pages/GuestMenuPage.tsx` (`/b/:slug`) renders the read-only guest menu
  (`GuestMenu.tsx` + `GuestMenu.css`); on an unavailable-drink `409` with
  `unavailable_drink_ids` it removes those cart lines, shows the named alert, best-effort
  refetches the menu, and disables `Place order` when the cart is empty; its order
  confirmation card shows a human-readable
  status and links to live status (`/b/:slug/orders`), sharing `orderStatus.ts` status labels
  with `pages/GuestOrdersPage.tsx`. Each order card on My orders has an `Order again` link to
  `/b/:slug?reorder=<order_id>`; GuestMenu reuses the guest-scoped
  `GET /api/bars/{slug}/orders/{order_id}` endpoint to prefill available drinks at current
  menu prices, opens the cart for confirmation without auto-submitting, and reports
  unavailable items that were skipped. Guest menu and My orders initial-load error states
  both offer a Retry button that returns to loading and re-runs the fetch (issue #185);
  not-found states and post-load poll failures are unchanged. `pages/MenuManagerPage.tsx` (`/staff/menu`) renders
  the staff/admin menu manager (`MenuManager.tsx` + `MenuManager.css`), with shared
  `money.ts` price formatting; its signed-in header cross-links to `/staff/queue` (`Order
  queue`) and offers `Sign out` (staff → `DELETE /api/staff/session` → `/staff`; admin →
  `POST /api/auth/logout` → `/login`), matching the `/staff/queue` header's `Menu` link
  (issue #63). The admin dashboard (`pages/AdminPage.tsx`, `/admin`) links to `/staff/menu`
  from its `Admin sections` nav.
- **`docs/kb/concurrency.json` + `.github/scripts/scheduler.py`** — WIP limit, conflict locks,
  hot paths, priorities; scheduler workflow dispatches builds.
- **`frontend/e2e/`** — Playwright tests + `screenshot()` helper; config starts seeded API + Vite.
- **`scripts/seed_demo.py`** — deterministic demo bar ("The Home Bar", slug `demo-bar`) for
  local e2e and screenshots.
- **`scripts/e2e-backend.sh`** — seeds `/tmp/homebar-e2e.db` and starts uvicorn on :8100.
- **`functions/`** — Pages Functions (plain JS, Workers runtime): API proxy + SPA fallback.
- **`migrations/`** — append-only SQL, applied to local SQLite on startup and D1 via wrangler.

## Conventions that matter

- Workers Python bundler flattens `src/*.py` into top-level modules: use absolute imports
  (`from db import ...`), never package-relative imports.
- No top-level `sqlite3` / `local_db` imports on the Worker-reachable path.
- Same-origin API: cookies set by FastAPI through the Pages proxy are first-party on
  `pages.dev`; frontend always calls relative `/api/...`.
- Deployed architecture decision: [decisions/0001-cloudflare-topology.md](../decisions/0001-cloudflare-topology.md).
- Details and developer commands: `ARCHITECTURE.md`, `README.md`.
