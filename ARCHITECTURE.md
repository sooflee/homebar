# Architecture

Homebar is a React SPA on Cloudflare Pages plus a fastapi API on a Cloudflare Worker backed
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
        │   /api/docs       -> OpenAPI docs             │
        │   /{path:path}    -> env.ASSETS.fetch(...)    │
        │                      └─ SPA copy + 404 for /api │
        │ env.DB (D1 binding) ──► D1 "homebar-db"       │
        └──────────────────────────────────────────────┘
```

Because `/api/*` is proxied on the same Pages origin, cookies set by FastAPI are first-party
on the `pages.dev` domain and the frontend keeps using relative `/api/...` URLs. The Worker's
own `workers.dev` URL (and its bundled SPA) still works directly for smoke checks.

Locally:

```text
Vite dev server :5173 ──(/api proxy)──► uvicorn :8000 ──► SQLite homebar.db
```

## Backend

**Flat module layout (`src/`).** Cloudflare's Python Workers bundler flattens the modules
next to the entrypoint into top-level modules, so `src/` has no package directory and imports
are absolute:

- `src/worker.py` — Workers entrypoint: `Default = asgi.entrypoint(app)`
- `src/main.py` — `create_app()`, `get_db()`, lifespan, health route, SPA catch-all
- `src/db.py` — `Database` protocol + `D1Database` adapter
- `src/local_db.py` — `LocalDatabase` (sqlite3) adapter, imported lazily

Rules that follow from this:

- Never use package-relative imports (`from .x import y`) in `src/`.
- Never import `local_db` (or `sqlite3`) at module top level in anything reachable from
  `worker.py`. Import it inside the local-dev lifespan branch only.
- Keep new backend modules importable as top-level modules (add them to
  `[tool.ruff.lint.isort] known-first-party` and ideally a test).
- Prefer split `src/*.py` modules (`auth.py`, `orders.py`, `menu.py`, …) over huge files.

**Database access.** No ORM. `get_db(request)` returns a `Database`:

- `app.state.db` is set in tests and in local dev (`HOMEBAR_LOCAL_DB` lifespan branch).
- Otherwise on Workers, `request.scope["env"].DB` is wrapped in `D1Database`.
- Interface: `async fetch_all(sql, params)`, `async fetch_one(sql, params)`,
  `async execute(sql, params) -> rows_changed`.
- Params use `?` placeholders. Rows come back as dicts. Timestamps are UTC ISO-8601 strings
  (`2026-12-21T15:04:05Z`). IDs are application-generated UUID4 hex strings. Money is integer
  cents (`price_cents`, `total_cents`).
- For multi-statement atomic writes, extend both adapters consistently (D1 `batch()`,
  `LocalDatabase.execute_many`) and cover the local path with tests.

**Migrations.** `migrations/NNNN_name.sql`, append-only, idempotent (`CREATE TABLE IF NOT
EXISTS`, `CREATE INDEX IF NOT EXISTS`). Never edit a migration that has been applied to D1 on
`main`; add a new one. Local SQLite runs all migrations on startup; D1 uses
`wrangler d1 migrations apply` (`make db-migrate-remote`).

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
and oxlint. Vite proxies `/api` to `http://localhost:8000` in dev. In production the build in
`frontend/dist` is uploaded to the Cloudflare Pages project `homebar`; `functions/[[path]].js`
serves the matching asset or falls back to `index.html` for client-side routes (e.g.
`/b/some-slug`), and `functions/api/[[path]].js` forwards `/api/*` to the FastAPI Worker
(`https://homebar.priceguess.workers.dev`). Pages Functions are plain JS on the Workers
runtime; keep them tiny and free of business logic. API calls are same-origin relative paths
(`/api/...`) and cookies ride along automatically. Guest token lives in `localStorage`.

## CI / CD

- `.github/workflows/ci.yml` — on PR and push to `main`: `ruff check`, `pytest`,
  frontend `npm run lint` + `npm run build`.
- `.github/workflows/deploy.yml` — on push to `main` when repo variable `DEPLOY_ENABLED` is
  `true`: apply D1 migrations, build frontend, `pywrangler deploy` (Worker), then
  `wrangler pages deploy frontend/dist` (Pages SPA + Functions).
- `.github/workflows/groom.yml` — issues labeled `groom` get an agent-drafted spec comment.
- `.github/scripts/agent-run.sh` — interchangeable agent CLI adapter (deepseek / claude /
  opencode), used by GitHub workflows.

## Testing conventions

- Backend tests: pytest in `tests/`, use the `client` and `db` fixtures from `conftest.py`
  (in-memory SQLite with all migrations applied, `TestClient`). No network, no Workers needed.
- Every bug fix PR includes a test that fails on `main` and passes on the branch.
- Frontend tests are not set up yet (a backlog item); until then keep logic testable and rely
  on typecheck/build.
