# AGENTS.md — rules for coding agents in Homebar

Read `ARCHITECTURE.md` and `docs/PRD.md` before changing anything. Specs live in GitHub
issues; the issue is the source of truth for a task.

## Commands

```sh
make check      # ruff + pytest + frontend typecheck/build + oxlint — must pass before a PR
make test       # backend tests only
make web-build  # frontend build only
```

## Non-negotiable rules

1. **One spec per PR, small diffs.** Keep PRs under ~300 changed lines; if a spec is bigger,
   stop and note a split instead of sprawling.
2. **Fail-before / pass-after.** Bug fixes and behavior changes must include a test that
   fails on `main` and passes with the change. Use the `client`/`db` pytest fixtures. Never
   weaken or delete an existing test to make something pass.
3. **Flat `src/` modules only.** No package-relative imports in `src/`. Never import
   `sqlite3` / `local_db` at top level in code reachable from `worker.py` (Pyodide has no
   sqlite3). `local_db` is only imported lazily for local dev.
4. **Migrations are append-only.** Add `migrations/NNNN_name.sql`; never edit an applied one.
   Keep them idempotent (`IF NOT EXISTS`). New write paths must work on `LocalDatabase`
   (pytest) and ideally `D1Database` (the adapter lives in `src/db.py`).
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
10. **Do not push to `main` directly or edit `.github/workflows`/scripts** unless the spec
    explicitly says so. Leave commits on the PR branch.

## PR description

Include: linked issue (`Closes #NN`), what changed, the repro/test command proving
fail-before/pass-after (or why the lane has no repro), and `make check` output summary.
