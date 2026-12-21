# AGENTS.md — rules for coding agents in Homebar

Read `ARCHITECTURE.md` and `docs/PRD.md` before changing anything. Specs live in GitHub
issues; the issue is the source of truth for a task.

## Commands

```sh
make check      # ruff + pytest + frontend typecheck/build + oxlint — must pass before a PR
make test       # backend tests only
make web-build  # frontend build only
npm --prefix frontend run test:e2e   # Playwright e2e vs seeded demo bar (starts servers itself)
```

Local dev uses ports **8100** (FastAPI) and **5173** (Vite), plus 4173 for Playwright's Vite
server. Project docs: `docs/PRD.md`, `ARCHITECTURE.md`, the knowledge base at
`docs/kb/README.md`, and `HUMAN.md` for the human ops manager role / gates you must never
bypass (goal edits, `spec:approved`, merges).

## Before writing code: the reuse-first ladder (ponytail)

Write only what the task needs — the best code is the code you never wrote. Walk this ladder
and stop at the first rung that holds:

1. **Does this need to exist at all?** (re-check the spec and goals)
2. **Is it already in this codebase?** Look for an existing helper/component/route first.
3. **Does the standard library do it?** (Python stdlib / browser platform APIs)
4. **Is there a native platform feature?** (e.g. `<input type="date">`, `Intl.NumberFormat`)
5. **Does an installed dependency already do it?** Reuse it; don't add a new one.
6. **Can it be one line?**
7. **Only then:** the minimum that works, plus one small test if it has logic (a branch, loop,
   parser, money, or security).

Lazy about the solution, never about reading or safety: never cut validation, error handling,
security, or accessibility. In the PR summary, say what you skipped or did not check and any
risk worth knowing.

## Non-negotiable rules

1. **One spec per PR, small diffs.** Keep PRs under ~300 changed lines; if a spec is bigger,
   stop and note a split instead of sprawling.
2. **Fail-before / pass-after.** Bug fixes and behavior changes must include a test that
   fails on `main` and passes with the change. Use the `client`/`db` pytest fixtures. Never
   weaken or delete an existing test to make something pass.
3. **Flat `src/` modules and domain routers.** No package-relative imports in `src/`. Never
   import `sqlite3` / `local_db` at top level in code reachable from `worker.py` (Pyodide has
   no sqlite3). `local_db` is only imported lazily for local dev. **Add API endpoints to the
   matching domain router** — `src/routes_auth.py` (`/api/auth`), `src/routes_public.py`
   (`/api/bars`), `src/routes_staff.py` (`/api/staff`), `src/routes_admin.py` (`/api/admin`) —
   using `db: DbSession` from `src/deps.py`. Do **not** edit `src/main.py` or `src/deps.py` in
   a feature PR; the routers are already registered there. If you truly need a new top-level
   module, keep it flat in `src/`.
4. **Migrations are append-only, collision-free names.** New files are named
   `migrations/<UTC YYYYMMDDHHMM>_issue-<N>_<slug>.sql` (e.g.
   `202612211530_issue-3_create_orders.sql`) so parallel PRs never pick the same number.
   Never edit an applied migration (including `0001_initial.sql`). Keep migrations idempotent
   (`IF NOT EXISTS`). New write paths must work on `LocalDatabase` (pytest) and ideally
   `D1Database` (the adapter lives in `src/db.py`).
5. **No new dependencies without a clear need.** Backend deps must be Pyodide/Workers
   compatible (stdlib + FastAPI/Pydantic are safe; no native C extensions like bcrypt or
   asyncpg). Prefer stdlib (`hashlib.pbkdf2_hmac`, `hmac`, `secrets`, `uuid`). Frontend: keep
   deps minimal and update `package-lock.json` via `npm install`.
6. **Conventions:** JSON API under `/api`, snake_case fields, integer cents for money,
   UTC ISO-8601 timestamps (`...Z`), IDs are `uuid4().hex`, error bodies use FastAPI's
   `{"detail": ...}`.
7. **Never touch secrets or send real payments.** Payments are modeled in data only in the
   MVP; no live Stripe calls. Do not print env values or commit `.env`/`.dev.vars`.
8. **Respect tenancy.** Every bar-scoped query filters by `bar_id`; staff/admin sessions only
   see their own bar. Guest endpoints only expose public menu data and the caller's own
   orders (matched by `guest_token`).
9. **Frontend:** TypeScript strict, React function components, relative `/api/...` fetches,
   mobile-first (guests order from phones). Keep `npm run lint` and `npm run build` green.
   **Pages are auto-routed:** add `frontend/src/pages/<Name>Page.tsx` exporting
   `export const path = '/some/:param'` (react-router pattern) and a default component; Vite's
   `import.meta.glob` in `src/routes.tsx` registers it automatically. Put feature styles in
   that feature's own `*.css` file imported by the component/page — do **not** edit
   `App.tsx`, `routes.tsx`, `main.tsx`, or `App.css` to add a page or feature styles.
10. **Do not push to `main` directly or edit `.github/workflows`/scripts** unless the spec
    explicitly says so. Leave commits on the PR branch.
11. **Frontend changes need user validation.** Add or update a Playwright test under
    `frontend/e2e/` that acts as a real user (mobile viewport) and call
    `await screenshot(page, "<name>.png")` from `./helpers` for each important state. Never
    commit PNG files; the build workflow sets `SHOT_DIR` and publishes them to the PR. Seeded
    demo data lives in `scripts/seed_demo.py` (`/b/demo-bar`).
12. **Keep the knowledge base current.** When behavior, architecture, workflow, or operations
    change, update the matching file in `docs/kb/` and `docs/kb/graph.json` (or add a decision
    record). Run `uv run python scripts/check_graph.py` to validate the graph.
13. **Stay on goal.** Before planning or implementing, read `docs/GOALS.md` (human-owned
    goals + non-goals) and `docs/kb/graph.json` (knowledge graph). Every PR is checked against
    both by the **Goal alignment** workflow; aligned PRs get `goal:aligned`, anything unclear,
    new, or off-goal gets `needs-goal-confirmation` and must wait for a human. Never invent or
    silently rewrite goals or expand scope: implement only the aligned part and flag the
    conflict. Goal changes happen only through human-approved edits to `docs/GOALS.md` and
    goal nodes in `docs/kb/graph.json`.
14. **Respect parallel ownership.** Several specs may be building at once; the scheduler
    (`.github/scripts/scheduler.py`, config `docs/kb/concurrency.json`) locks predicted paths
    from the spec's `Touches:` line + `In scope` + `graph.json`. Edit only your spec's files;
    keep the spec's `Touches:` list accurate (exact paths); avoid touching hot/serialized paths
    (listed in `docs/kb/concurrency.json`) unless your spec explicitly owns them. See
    `docs/kb/workflow/parallel-development.md`.
15. **Reviewer findings.** Every PR gets a fresh-context reviewer (bugs, security, missing
    tests, reuse/minimalism, spec fidelity). `must_fix` findings block; the harness runs up to
    two revision rounds. Fix must_fix properly (tests first for bugs), fix or answer
    should_fix, and never expand scope or add features to satisfy a reviewer. Never weaken
    tests. `clean` PRs get `agent:reviewed`; otherwise `needs-revision`.

## PR description

Include: linked issue (`Closes #NN`), what changed, the repro/test command proving
fail-before/pass-after (or why the lane has no repro), and `make check` output summary.
