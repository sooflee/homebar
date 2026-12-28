# Architecture

Opentap is a React SPA on Cloudflare Pages plus a fastapi API on a Cloudflare Worker backed
by a D1 (SQLite-compatible) database. Both live behind one public origin,
`https://homebar-8d5.pages.dev`. Local development and tests run the same FastAPI app on
uvicorn against a local SQLite file.

```text
Guest phone / staff tablet / admin laptop
                │  HTTPS  https://homebar-8d5.pages.dev  (Pages project "homebar")
                ▼
        Cloudflare Pages ── static SPA build (frontend/dist)
        │  functions/[[path]].js      -> static asset or index.html (SPA fallback)
        │  functions/api/[[path]].js  -> proxy /api/* anonymously
        ▼
        Cloudflare Worker "homebar"  (https://homebar.priceguess.workers.dev)
        ┌──────────────────────────────────────────────┐
        │ FastAPI app (src/main.py, workers.asgi)      │
        │   /api/*          -> JSON API routes          │
        │   /api/docs       -> OpenAPI docs (local dev) │
        │   /{path:path}    -> env.ASSETS.fetch(...)    │
        │                      └─ SPA copy + 404 for /api │
        │ env.DB (D1 binding) ──► D1 "homebar-db"       │
        └──────────────────────────────────────────────┘
```

Because `/api/*` is proxied on the same Pages origin, cookies set by FastAPI are first-party
on the `pages.dev` domain and the frontend keeps using relative `/api/...` URLs. The Worker's
own `workers.dev` URL (and its bundled SPA) still works directly for smoke checks.

`/api/docs` and `/api/openapi.json` are enabled only when `HOMEBAR_LOCAL_DB` is set (local
dev); production returns a JSON 404 and exposes no API schema. Every response carries the
canonical security headers (`Content-Security-Policy` with `frame-ancestors 'none'` and no
`unsafe-inline`, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`,
`Permissions-Policy`, `Strict-Transport-Security`): FastAPI applies them via
`src/security_headers.py`, the Pages Functions via `functions/_lib/security-headers.js` (SPA
fallback and `/api/*` proxy), and static Pages assets via `frontend/public/_headers`.

Locally:

```text
Vite dev server :5173 ──(/api proxy)──► uvicorn :8100 ──► SQLite homebar.db
```

## Backend

**Flat module layout (`src/`).** Cloudflare's Python Workers bundler flattens the modules
next to the entrypoint into top-level modules, so `src/` has no package directory and imports
are absolute:

- `src/worker.py` — Workers entrypoint: `Default = asgi.entrypoint(app)`
- `src/main.py` — composition root: `create_app()`, lifespan, health route, SPA catch-all, and
  the one-time `include_router(...)` registrations
- `src/deps.py` — `get_db(request)` dependency and the `DbSession` annotation routers use
- `src/db.py` — `Database` protocol + `D1Database` adapter
- `src/security_headers.py` — pure ASGI middleware adding security headers to every response
  (installed outermost in `create_app()`; skips CSP for local `/api/docs` only)
- `src/local_db.py` — `LocalDatabase` (sqlite3) adapter, imported lazily
- **Domain routers (feature PRs edit these, never `main.py`/`deps.py`):**
  - `src/routes_auth.py` → `/api/auth` (issue #1)
  - `src/routes_public.py` → `/api/bars` (issues #2, #3, #4, #8: public menu, guest orders)
  - `src/routes_staff.py` → `/api/staff` (issues #5, #6, #7: shift session, queue, menu)
  - `src/routes_admin.py` → `/api/admin` (issues #5, #9, #10: shift codes, history, settings)

Rules that follow from this:

- Never use package-relative imports (`from .x import y`) in `src/`.
- Never import `local_db` (or `sqlite3`) at module top level in anything reachable from
  `worker.py`. Import it inside the local-dev lifespan branch only.
- Keep new backend modules importable as top-level modules (add them to
  `[tool.ruff.lint.isort] known-first-party` and ideally a test).
- Put endpoints in their domain router with `db: DbSession`; in a route module do
  `from deps import DbSession` and `router = APIRouter(prefix=..., tags=[...])` already exists.
  Logic helpers live in flat modules (e.g. `src/menu.py`, `src/auth.py`) owned by that domain.
- If a new shared dependency must be added to `src/deps.py`/`src/main.py`, that is a hot-path
  change — coordinate through the scheduler (see `docs/kb/workflow/parallel-development.md`).

**Database access.** No ORM. `get_db(request)` (in `src/deps.py`) returns a `Database`:

- `app.state.db` is set in tests and in local dev (`HOMEBAR_LOCAL_DB` lifespan branch).
- Otherwise on Workers, `request.scope["env"].DB` is wrapped in `D1Database`.
- Interface: `async fetch_all(sql, params)`, `async fetch_one(sql, params)`,
  `async execute(sql, params) -> rows_changed`.
- Params use `?` placeholders. Rows come back as dicts. Timestamps are UTC ISO-8601 strings
  (`2026-12-21T15:04:05Z`). IDs are application-generated UUID4 hex strings. Money is integer
  cents (`price_cents`, `total_cents`).
- For multi-statement atomic writes, extend both adapters consistently (D1 `batch()`,
  `LocalDatabase.execute_many`) and cover the local path with tests.

**Migrations.** Append-only, idempotent (`CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT
EXISTS`). `0001_initial.sql` is the baseline; new files use collision-free names:
`migrations/<UTC YYYYMMDDHHMM>_issue-<N>_<slug>.sql` (e.g.
`202612211530_issue-3_create_orders.sql`). Wrangler and local SQLite apply them in sorted
order. Never edit a migration that has been applied to D1 on `main`; add a new one. Local
SQLite runs all migrations on startup; D1 uses `wrangler d1 migrations apply`
(`make db-migrate-remote`).

**Auth (planned, see docs/PRD.md and the auth specs).** No auth library:

- Admin: email + password (PBKDF2 via stdlib `hashlib.pbkdf2_hmac`, per-user salt), session
  cookie signed HMAC-SHA256 with the `SESSION_SECRET` Worker secret (`HttpOnly`, `SameSite=Lax`,
  `Secure` in prod).
- Staff: per-bar shift codes, stored only as hashes; entering a code creates a signed staff
  session cookie carrying `bar_id`, `role`, `shift_code_id`.
- Guests: no login. A client-generated `guest_token` (UUID in `localStorage`) travels with
  order requests; an order is visible to guests only when the token matches.

**Workers constraints to keep in mind:**

- No long-running background processes; request handlers should finish fast. Scheduled work
  would be Cron Triggers, not in-process loops.
- Pyodide runtime: no `sqlite3`, no native wheels that aren't available in Pyodide. Check
  before adding a dependency; most tasks need nothing beyond FastAPI/Pydantic/stdlib.
- Runtime-specific code (anything touching `workers`, D1 `JsProxy` methods, cookies/headers
  edge cases) should be smoke-tested with `make worker-dev` (`pywrangler dev`). pytest covers
  app logic on `LocalDatabase`.

## Frontend

`frontend/` is a React 19 + Vite + TypeScript SPA with strict TS (`tsc -b` in `npm run build`)
and oxlint. Vite proxies `/api` to `http://127.0.0.1:8100` in dev. In production the build in
`frontend/dist` is uploaded to the Cloudflare Pages project `homebar`; `functions/[[path]].js`
serves the matching asset or falls back to `index.html` for client-side routes (e.g.
`/b/some-slug`), and `functions/api/[[path]].js` forwards `/api/*` to the FastAPI Worker
(`https://homebar.priceguess.workers.dev`). Pages Functions are plain JS on the Workers
runtime; keep them tiny and free of business logic. API calls are same-origin relative paths
(`/api/...`) and cookies ride along automatically. Guest token lives in `localStorage`.

**Auto-routed pages (parallel-safe).** `frontend/src/main.tsx` wraps the app in
`BrowserRouter`; `src/App.tsx` renders `useRoutes(routes)` from `src/routes.tsx`, which uses
`import.meta.glob('./pages/*.tsx', { eager: true })` to collect pages. Every file in
`frontend/src/pages/` that exports `export const path = '/pattern'` (react-router pattern, e.g.
`/b/:slug`) and a default React component becomes a route automatically. Feature styles live
in the page/component's own CSS file imported by it. To add a screen, create a new file under
`frontend/src/pages/` — never edit `App.tsx`, `routes.tsx`, `main.tsx`, or `App.css`.

## CI / CD

- `.github/workflows/ci.yml` — on PR and push to `main`: `api` job (`ruff`, graph check,
  `pytest`), `web` job (oxlint + Vitest unit tests + build), `e2e` job (Playwright Chromium +
  performance budgets against the seeded demo bar), and parallel `e2e-webkit` job (WebKit
  golden-path/accessibility gate).
- `.github/workflows/deploy-candidate.yml` + `.github/workflows/deploy.yml` — batched,
  human-approved CD: after ~10 merged changes (forced at 15) candidate opens a `deploy:ready`
  issue with the target SHA; a human adds `deploy:approved` (or manually dispatches `Deploy`)
  to apply D1 migrations, build frontend, `pywrangler deploy` (Worker), then
  `wrangler pages deploy frontend/dist` (Pages SPA + Functions). Nothing deploys automatically;
  live smoke compares production to the latest successful Deploy `deploy-release` artifact,
falling back to `DEPLOYED_SHA` only before the first Actions deploy.
- `.github/workflows/groom.yml` — issues labeled `groom` get an agent-drafted spec comment.
- `.github/workflows/scheduler.yml` + `.github/scripts/scheduler.py` — the single dispatcher:
  enforces WIP limit, file-conflict locks, hot-path serialization, and priority labels
  (`docs/kb/concurrency.json`), then calls `build.yml` via `workflow_dispatch`.
- `.github/workflows/build.yml` — implements an approved spec, runs `make check`, repro gate,
  Playwright e2e/screenshots, opens/updates the PR, runs the alignment check.
- `.github/workflows/alignment.yml` — checks every PR against `docs/GOALS.md` +
  `docs/kb/graph.json`; labels `goal:aligned` or `needs-goal-confirmation`.
- `.github/scripts/agent-run.sh` — interchangeable agent CLI adapter (deepseek / claude /
  opencode / codex), used by GitHub workflows; read-only roles enforce per-harness tool
  restrictions (OpenCode V2 permission denies, Claude `--disallowedTools`, Codex `-s read-only`).

## Testing conventions

- Backend tests: pytest in `tests/`, use the `client` and `db` fixtures from `conftest.py`
  (in-memory SQLite with all migrations applied, `TestClient`). No network, no Workers needed.
- Every bug fix PR includes a test that fails on `main` and passes on the branch.
- Frontend unit/component tests: Vitest + Testing Library in `frontend/src/test/` (jsdom,
  config in `frontend/vitest.config.ts`, include limited to `src/**/*.test.{ts,tsx}`). Run with
  `npm --prefix frontend test` or `make web-test` (also part of `make check` and CI). Stub
  `fetch` with `vi.stubGlobal`; setup restores globals and cleans up after each test.
- Frontend e2e: Playwright in `frontend/e2e/` runs against a seeded demo bar
  (`scripts/seed_demo.py`, `/b/demo-bar`) with `screenshot()` capture when `SHOT_DIR` is set;
  `npm --prefix frontend run test:e2e` starts the servers itself.
