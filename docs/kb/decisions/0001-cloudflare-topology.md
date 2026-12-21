# 0001 — Cloudflare topology: Pages SPA + Pages Functions proxy + Python Worker + D1

**Status:** Accepted (2026-12-21)

## Context

Homebar needs a public HTTPS origin for guest QR codes, a Python FastAPI backend, a SQLite-
compatible database, and minimal ops. The owner already uses Cloudflare. A single Worker with
static assets works, but the requested public URL style is a `*.pages.dev` domain.

## Decision

- React/Vite SPA is deployed to a **Cloudflare Pages project** (`homebar` →
  `homebar-8d5.pages.dev` only because `homebar.pages.dev` was already taken globally).
- Pages Functions (plain JS, Workers runtime) live in `functions/`:
  - `functions/api/[[path]].js` proxies `/api/*` to the FastAPI Worker
    (`homebar.priceguess.workers.dev`).
  - `functions/[[path]].js` serves static assets and falls back to `index.html` for SPA routes.
- The FastAPI app still runs in a **Python Worker** deployed with `pywrangler` from `src/`
  (flat modules because Cloudflare's bundler flattens `src/*.py`; D1 binding `DB`; D1 database
  `homebar-db`).
- The Worker keeps `assets` + its own catch-all for direct `workers.dev` smoke checks.

## Alternatives considered

- **All Cloudflare with Workers Static Assets only** — simpler (one deploy), but no
  `pages.dev` domain.
- **Pages + external backend (Fly.io/Railway/Render + Postgres)** — conventional async Python,
  but a second platform to operate and pay for.
- **Pages + home Mac behind Cloudflare Tunnel** — free but depends on a machine at party time.

## Consequences

- One public origin means first-party cookies and no CORS work when auth ships.
- Two deploy targets (Worker + Pages) must stay in sync; `make deploy` and `deploy.yml` handle
  both.
- `_redirects` SPA rules are rejected by Workers Static Assets validation, so SPA fallback is
  implemented in a Pages Function instead.
- Pages Functions are the right place only for routing/proxying, not business logic.
- Local dev uses uvicorn + Vite (ports 8100/5173) and SQLite; Playwright starts its own
  seeded servers.
