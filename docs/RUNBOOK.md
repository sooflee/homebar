# Opentap runbook

Step-by-step local development, verification, deployment, troubleshooting, and agent-workflow
commands. This is the operational companion to [`ARCHITECTURE.md`](../ARCHITECTURE.md) and the
knowledge base at [`docs/kb/README.md`](kb/README.md); when this runbook and repo config
disagree, the config (`Makefile`, `frontend/vite.config.ts`, `frontend/playwright.config.ts`,
`wrangler.jsonc`, `.github/workflows/*.yml`) is the source of truth.

## Local development

### Prerequisites

- `uv` with Python 3.13+
- Node 22+ (npm 11)
- Install dependencies:

  ```sh
  make install   # uv sync + npm install in frontend/
  ```

- Playwright Chromium (for e2e and UI validation):

  ```sh
  cd frontend && npx playwright install chromium
  ```

### API on :8100 (local SQLite)

```sh
make api-dev
```

This runs `PYTHONPATH=src HOMEBAR_LOCAL_DB=homebar.db uv run uvicorn main:app --reload --port 8100`.
The local database is the ignored SQLite file `homebar.db`; every `migrations/*.sql` file is
applied in sorted order automatically on startup, so no manual migration step is needed. Check
`http://127.0.0.1:8100/api/health` and Swagger docs at `http://127.0.0.1:8100/api/docs`.

Auth endpoints (`/api/auth/*`) require `SESSION_SECRET` and fail closed with 500 when it is
unset. For local API dev, supply a throwaway value, e.g.
`SESSION_SECRET=dev-secret make api-dev` (never reuse a production secret).

### Frontend on :5173

```sh
make web-dev
```

Starts Vite on `:5173` and proxies `/api` to `http://127.0.0.1:8100` (see
`frontend/vite.config.ts`; the `:8000` text in `make help` is stale). Run `make api-dev` in a
second terminal.

### Real Workers runtime on :8787

```sh
make db-migrate-local
make worker-dev
```

`make worker-dev` runs `uv run pywrangler dev`: the real Cloudflare Workers runtime on `:8787`
with local D1 and static assets from `frontend/dist` (run `make web-build` first if assets are
missing). Apply local D1 migrations with `make db-migrate-local` before first use.

### Migrations

- **Local SQLite (`make api-dev`):** `LocalDatabase` auto-applies every `migrations/*.sql` in
  sorted order on startup — no manual step.
- **Local D1 (`make worker-dev`):** `make db-migrate-local`, which runs
  `npx wrangler d1 migrations apply homebar-db --local`.
- **Remote D1:** `make db-migrate-remote`, which runs
  `npx wrangler d1 migrations apply homebar-db --remote`.
- **New migrations:** name files `migrations/<UTC YYYYMMDDHHMM>_issue-<N>_<slug>.sql` (for
  example `202612211530_issue-3_create_orders.sql`). They are append-only and idempotent
  (`IF NOT EXISTS`); never edit an applied migration.

### Resetting `homebar.db`

Stop the API server, delete the file, and restart so migrations re-apply:

```sh
rm -f homebar.db
make api-dev
```

Optionally seed the demo bar (`/b/demo-bar`) beforehand:

```sh
PYTHONPATH=src uv run python scripts/seed_demo.py --db homebar.db
```

## Checks and tests

### `make check` (what CI runs)

```sh
make check   # lint + test + graph-check + web-build + web-test + web-lint
```

Components:

- `make lint` — `uv run ruff check .`
- `make test` — `uv run pytest -q`
- `make graph-check` — `uv run python scripts/check_graph.py`
- `make web-build` — `cd frontend && npm run build` (`tsc -b && vite build`)
- `make web-test` — `cd frontend && npm test` (Vitest, non-watch)
- `make web-lint` — `cd frontend && npm run lint` (oxlint)

### Backend

```sh
uv run pytest -q                        # full suite
uv run pytest tests/test_menu.py -q     # one file
```

Tests use the `client` and `db` fixtures from `tests/conftest.py` against in-memory SQLite.

### Frontend

```sh
make web-build              # or: cd frontend && npm run build
make web-test               # or: cd frontend && npm test
make web-lint               # or: cd frontend && npm run lint
```

### E2E (Playwright)

```sh
make e2e
# same as: npm --prefix frontend run test:e2e
cd frontend && npx playwright test e2e/guest-menu.spec.ts   # single file
```

Playwright auto-starts the seeded API (`scripts/e2e-backend.sh`, database
`/tmp/homebar-e2e.db` on port 8100) and Vite on port 4173, mobile viewport Chromium. The demo
bar is `/b/demo-bar` from `scripts/seed_demo.py`. Set `SHOT_DIR=/tmp/shots` to have the
`screenshot()` helper save full-page screenshots.

### CI

`.github/workflows/ci.yml` runs four jobs: `api` (ruff, graph check, pytest), `web` (oxlint,
Vitest unit tests, build), `e2e` (Playwright Chromium + performance budgets against the seeded
demo bar), and `e2e-webkit` (WebKit golden-path/accessibility gate).

## Cloudflare deployment

### Topology and resources

- **Pages project `homebar`** → https://homebar-8d5.pages.dev — React SPA build plus
  `functions/` (SPA fallback + `/api/*` proxy).
- **Worker `homebar`** → https://homebar.priceguess.workers.dev — FastAPI Worker.
- **D1 database `homebar-db`** bound as `DB` in `wrangler.jsonc`; migrations live in
  `migrations/`.

See [`ARCHITECTURE.md`](../ARCHITECTURE.md) and
[`docs/kb/operations/environments.md`](kb/operations/environments.md) for details.

### Authentication and secrets

```sh
npx wrangler login
npx wrangler whoami
npx wrangler secret put SESSION_SECRET
```

`SESSION_SECRET` is required before auth ships. `PUBLIC_BASE_URL` is a non-secret Worker var
configured in `wrangler.jsonc` (`https://homebar-8d5.pages.dev`, the public app origin) and is
used for table QR payloads and payment redirect URLs; keep it aligned with the public app
origin and never derive it from the request `Host` header. Never commit `.env` or `.dev.vars`,
and never print or paste secret values.

### Manual deploy

```sh
make db-migrate-remote   # apply schema changes first — make deploy does NOT run migrations
make deploy              # deploy-worker + deploy-pages
```

Individual targets: `make deploy-worker` (build frontend + `pywrangler deploy`) and
`make deploy-pages` (build frontend + `wrangler pages deploy`).

Live smoke resolves its expected release from the **latest successful Actions `Deploy`
workflow's `deploy-release` artifact first**. `DEPLOYED_SHA` is only a fallback when no
successful Deploy artifact exists (for example the first local-only deploy):

```sh
gh variable set DEPLOYED_SHA --body "$(git rev-parse --short=7 HEAD)" -R sooflee/opentap
```

Once an Actions `Deploy` has uploaded an artifact, changing `DEPLOYED_SHA` alone is ignored;
trigger `Deploy` via `workflow_dispatch` after a local `make deploy` to record a new
`deploy-release` baseline (it needs the Cloudflare secrets). Verify
`https://homebar-8d5.pages.dev/api/health` and the Pages `<meta name="homebar-release">` both
report the deployed short SHA, then run live smoke.

### GitHub Actions deploy (batched, human-approved CD)

`.github/workflows/deploy-candidate.yml` runs on push to `main` (plus a daily cron) and
compares production's deployed release with `main`. After ~10 pending merged commits
(`DEPLOY_EVERY_N_PRS`, default 10) **and** a natural stopping point (no open PRs and no
active agent builds; forced at `DEPLOY_MAX_PENDING`, default 15), it creates/updates one
issue titled `[deploy] Approve production deploy — N merged changes` with `deploy:ready` and
`priority:p1`, assigned to `ISSUE_ASSIGNEE`, listing every pending commit and the exact
target SHA.

**To deploy:** review that issue and add the `deploy:approved` label. The `Deploy` workflow
checks out the issue's recorded target SHA, builds the frontend (`npm ci && npm run build`
with `VITE_RELEASE=<target>`), runs `uv sync --frozen`, applies D1 migrations
(`wrangler d1 migrations apply homebar-db --remote`), deploys the Worker
(`uv run pywrangler deploy --var RELEASE:<short>`), deploys Pages
(`wrangler pages deploy frontend/dist --project-name homebar --branch main`), uploads the
`deploy-release` artifact, and closes the approval issue with the run link. On failure it
comments on the issue and removes `deploy:approved` so you can retry after fixing.

Manual `workflow_dispatch` of `Deploy` deploys current `main` immediately. It needs repo
secrets:

- `CLOUDFLARE_API_TOKEN` — Cloudflare API token with Workers Scripts, Pages, and D1 edit
- `CLOUDFLARE_ACCOUNT_ID`

Live smoke prefers the latest successful Actions `Deploy` run's `deploy-release` artifact;
`DEPLOYED_SHA` is only the fallback before any such artifact exists.

## Backup and restore (D1)

### Automated backups

`.github/workflows/d1-backup.yml` runs **daily at 03:30 UTC** and on manual
`workflow_dispatch`. It exports production `homebar-db` with `wrangler d1 export`, runs the
dry-run restore check, encrypts the dump with AES-256-CBC/PBKDF2 using the
`D1_BACKUP_PASSPHRASE` repo secret, deletes the plaintext, and uploads only the encrypted
artifact `d1-backup-<run_id>` with **14-day retention**. The repo is public, so the passphrase
secret is required (the workflow fails closed without it) and plaintext dumps are never
uploaded. Decrypt locally with:

```sh
openssl enc -d -aes-256-cbc -pbkdf2 -in d1-backup-<run>.sql.enc -out d1-backup.sql
```

Artifacts are never committed to git; never paste backup contents or passphrases into issues
or PRs. Failures open or comment on a deduped bug issue labeled `source:d1-backup` with the
run URL, commit SHA, and the tail of the backup log only.

Before installing dependencies or exporting, the `Check backup prerequisites` step runs
`scripts/check_d1_backup_env.py` to fail fast if any required repository secret is missing or
blank. The three required secrets are:

- `CLOUDFLARE_API_TOKEN` — needs D1 export/read access for backups (and D1 edit if shared
  with deploy)
- `CLOUDFLARE_ACCOUNT_ID`
- `D1_BACKUP_PASSPHRASE` — required to encrypt the dump on a public repo

Set any missing secret from a trusted machine (values are prompted, never passed on the
command line or pasted into issues/PRs):

```sh
gh secret set CLOUDFLARE_API_TOKEN -R sooflee/opentap
gh secret set CLOUDFLARE_ACCOUNT_ID -R sooflee/opentap
gh secret set D1_BACKUP_PASSPHRASE -R sooflee/opentap
```

The preflight only checks presence (no network calls) and prints generic wrangler auth errors
if the token is invalid; secret values are never printed.

Manual trigger:

```sh
gh workflow run d1-backup.yml --repo sooflee/opentap
```

(or Actions → **D1 backup** → Run workflow).

### Manual export

Writes to `/tmp` (delete after use):

```sh
(cd frontend && npm ci)
frontend/node_modules/.bin/wrangler d1 export homebar-db --remote --output "/tmp/d1-backup-$(date -u +%Y%m%dT%H%M%SZ).sql"
```

### Dry-run restore check

```sh
python3 scripts/verify_d1_backup.py /tmp/d1-backup-<stamp>.sql
```

Restores the dump into a throwaway in-memory SQLite database, runs `PRAGMA integrity_check`,
and verifies the core tables (`bars`, `users`, `shift_codes`, `categories`, `drinks`,
`orders`, `order_items`, `order_events`) exist. No network or Cloudflare writes.

### Restore into a fresh/restored D1 (human-operated)

> **Warning:** never import a backup over production without a human decision, and never
> paste backup contents into issues or PRs.

1. Create or select the target `homebar-db` database and make sure the Worker's `database_id`
   in `wrangler.jsonc` points at it (a human-owned change; agents must not edit it).
2. Import the verified dump:

   ```sh
   npx --yes wrangler d1 execute homebar-db --remote --file /tmp/d1-backup-<stamp>.sql
   ```

3. Apply any pending migrations:

   ```sh
   make db-migrate-remote
   ```

4. Verify health — expect HTTP 200 and `"status":"ok"`:

   ```sh
   curl -fsS https://homebar-8d5.pages.dev/api/health
   ```

5. Check the demo bar at `/b/demo-bar` and trigger the live smoke:

   ```sh
   gh workflow run live-smoke.yml --repo sooflee/opentap
   ```

## Troubleshooting

### Pyodide / Workers constraints

- No `sqlite3` or native C wheels on the Worker path (Pyodide runs Python in WebAssembly).
- Keep `src/` modules flat with absolute imports; no package-relative imports.
- Never import `local_db` or `sqlite3` at top level on the Worker path — lazy-import only in
  the local lifespan branch.
- Add any new flat module name to `pyproject.toml` `known-first-party` so ruff/isort is happy.
- Smoke-test runtime-specific code with `make worker-dev`.

### D1 migrations

- Local: `npx wrangler d1 migrations apply homebar-db --local`
- Remote: `npx wrangler d1 migrations apply homebar-db --remote`
- Inspect applied remote migrations: `npx wrangler d1 migrations list homebar-db --remote`
- Never edit an applied migration — add a new timestamped idempotent file.

### `pywrangler` artifacts

`.wrangler/`, `.venv-workers/`, `python_modules/`, and `pylock.toml` are generated and
gitignored. They are safe to delete and recreate via `make worker-dev` or
`make deploy-worker`. If `pywrangler` is missing, run `uv sync`.

### Common local issues

- Port 8100 or 4173 already in use: stop the other server (or another agent's dev server).
- Missing Playwright browser: `cd frontend && npx playwright install chromium`.
- Stale e2e database: `scripts/e2e-backend.sh` removes and re-seeds `/tmp/homebar-e2e.db` on
  each start.
- `make help` still says Vite proxies `/api` to `:8000`; the real target is
  `127.0.0.1:8100` in `frontend/vite.config.ts`.

## Agent workflow quick reference

1. Open an issue, then add the `groom` label (or dispatch **Groom spec** with `issue_number`).
   The workflow posts a spec comment and sets `spec:ready-for-review`.
2. A human reviews and adds `spec:approved`.
3. The **Scheduler** enforces WIP limit 8 (3 auto-grooms), file locks, hot paths, and
   priorities from `docs/kb/concurrency.json`, then dispatches the build.
4. The build runs `make check`, the repro gate, and Playwright user validation, then a fresh
   reviewer loop and the goal-alignment check.
5. Small, non-protected `risk:low`/`risk:med` PRs that are `agent:reviewed` + `goal:aligned`
   with all checks green auto-merge via the **Merge gate**; high, oversized, protected-path,
   or blocking-label PRs await human merge. Conflicting branches are handled by **Conflict
   repair**.

Labels: `idea`, `groom`, `spec:ready-for-review`, `spec:approved`, `lane:*`, `risk:*`,
`priority:p0`, `priority:p1`, `agent:queued`, `agent:running`, `agent:needs-human`,
`blocked:conflict`, `agent:reviewed`, `needs-revision`, `goal:aligned`,
`needs-goal-confirmation`.

Switching agents via repo variables (no workflow edits): `AGENT` = `deepseek` (default),
`claude`, `opencode` (default model `deepseek/deepseek-flash`), or `codex` (DeepSeek
OpenAI-compatible API, default model `deepseek-chat`); optional `AGENT_MODEL` (e.g.
`deepseek-chat`). Secrets: `DEEPSEEK_API_KEY` and/or `ANTHROPIC_API_KEY` /
`CLAUDE_CODE_OAUTH_TOKEN`. Read-only roles enforce per-harness restrictions (Claude
`--allowedTools`/`--disallowedTools`, OpenCode V2 permission denies with no `--auto`, Codex
`-s read-only`); builds run write-mode. "Allow GitHub Actions to create and approve pull requests"
must stay enabled in repo settings.

Scheduler dry-run:

```sh
GITHUB_REPOSITORY=sooflee/opentap python3 .github/scripts/scheduler.py --dry-run
```

Details: [`docs/kb/workflow/`](kb/workflow/) (spec pipeline, build pipeline, parallel
development, UI validation, review loop, goal alignment).
