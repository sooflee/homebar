# 0006 — Parallel-safe structure + WIP/conflict scheduler

**Status:** Accepted (2026-12-21)

## Context

We want several issues in flight at once without stepping on each other. Before this change
every feature PR would have edited shared files (`src/main.py`, `frontend/src/App.tsx`,
`frontend/src/App.css`, sequential migration numbers, `tests/conftest.py`), and `build.yml`
auto-triggered on `spec:approved` with no concurrency limit, no file locks, and no priority.

## Decision

1. **Backend router slots.** Move `get_db` into `src/deps.py` (`DbSession` annotation) and add
   four domain routers registered once in `src/main.py`: `routes_auth.py` (`/api/auth`),
   `routes_public.py` (`/api/bars`), `routes_staff.py` (`/api/staff`), `routes_admin.py`
   (`/api/admin`). Feature PRs edit their router + helper module, never `main.py`/`deps.py`.
2. **Auto-routed frontend pages.** Add `react-router-dom`; `main.tsx` wraps `BrowserRouter`,
   `App.tsx` renders `useRoutes(routes)`, and `routes.tsx` builds routes from
   `import.meta.glob('./pages/*.tsx', { eager: true })`. Each `src/pages/<Name>Page.tsx`
   exports `path` + default component and imports its own CSS. New pages never touch
   `App.tsx`/`routes.tsx`/`App.css`.
3. **Collision-free migrations.** Keep `0001_initial.sql` (already applied to D1); new files
   are `migrations/<UTC YYYYMMDDHHMM>_issue-<N>_<slug>.sql`.
4. **Scheduler is the only dispatcher.** `build.yml` no longer triggers on `issues: labeled`;
   `.github/workflows/scheduler.yml` runs `.github/scripts/scheduler.py` on approval label
   events, build completion, PR close, a 30-min cron, and manual dispatch. It enforces:
   - `wip_limit` (default 3 concurrent builds = issues with `agent:running`/`agent:queued`),
   - file-conflict locks via predicted paths (spec `Touches:` + `In scope` + graph capability
     `paths`) vs open PR changed files and other in-flight/planned specs,
   - exclusive `serialize_paths` (hot paths) in `docs/kb/concurrency.json`,
   - `shared_overlap_paths` (`docs/kb/graph.json`) allowed to overlap,
   - priority labels `priority:p0` / `priority:p1`, then issue number.
   It applies `agent:queued` and `blocked:conflict`, and dispatches `build.yml` with
   `gh workflow run` (workflow_dispatch is exempt from the GITHUB_TOKEN recursion guard).
5. **Alignment JSON hardening.** `alignment-check.sh` retries once with a repair prompt when
   the model returns invalid JSON; the prompt now demands strict JSON. (The escalation test on
   PR #15 had failed to parse for a missing comma.)
6. **Prompt/rule updates.** `AGENTS.md` rules 3, 4, 9, 14, groom/build prompts, ARCHITECTURE,
   KB, and graph capability paths describe the new structure and scheduler ownership. PR #14
   (issue #2) was rebased onto the new structure: its endpoint now lives in
   `src/routes_public.py` and its page in `frontend/src/pages/GuestMenuPage.tsx`.

## Alternatives considered

- **Let every build run and resolve conflicts on merge** — cheap to build, but N parallel PRs
  all edit `App.tsx`/`main.py`/sequential migrations and thrash on rebases.
- **Human-managed parallelism via labels only** — no WIP/priority enforcement, easy to
  over-subscribe runners and conflict.
- **A long-running external orchestrator/queue service** — always-on infra; GitHub Actions
  scheduler + labels is enough for now and keeps state in GitHub.

## Consequences

- Specs must list accurate `Touches` paths or the locks are blind spots; the groomer enforces
  this and `blocked:conflict` makes waiting visible.
- Parallel edits to `docs/kb/graph.json` may still need a trivial merge-conflict resolution.
- A build touching a hot path runs alone — hot-path specs should be rare and are themselves
  candidates to be split out first.
- Existing open PRs created before this change (PR #14) had to be rebased once.
- Scheduler triggers on label events consume Actions minutes; the 30-min cron is a safety net
  only (label + build-complete events handle the normal path).
