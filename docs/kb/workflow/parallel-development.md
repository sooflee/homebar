# Parallel development: scheduler, WIP limit, and conflict-free builds

**Status:** Current (see also [decisions/0006-parallel-development-and-scheduler.md](../decisions/0006-parallel-development-and-scheduler.md))

Multiple approved specs can be built at the same time without stepping on each other. Two
layers make that work: a **parallel-safe repo structure** (so features touch different
files) and a **scheduler** (so overlapping work never runs concurrently).

## 1. Parallel-safe structure

| Area | Rule | Why |
|---|---|---|
| Backend endpoints | Add to the domain router in `src/routes_auth.py` (`/api/auth`), `src/routes_public.py` (`/api/bars`), `src/routes_staff.py` (`/api/staff`), `src/routes_admin.py` (`/api/admin`) using `db: DbSession` from `src/deps.py`. Routers are registered once in `src/main.py`. | Feature PRs never edit `main.py`/`deps.py`; each domain is its own file. |
| Backend helpers | Flat modules in `src/` owned by one domain (e.g. `src/menu.py`, `src/auth.py`). | Workers bundler flattens `src/*.py`; no package dirs. |
| Migrations | `migrations/<UTC YYYYMMDDHHMM>_issue-<N>_<slug>.sql`. `0001_initial.sql` stays as the baseline. | Timestamp names never collide between parallel PRs. |
| Frontend pages | Create `frontend/src/pages/<Name>Page.tsx` exporting `export const path = '/pattern'` + default component; Vite's `import.meta.glob` in `routes.tsx` registers it. Own CSS file next to the page/component. | No shared route table or `App.tsx`/`App.css` edits. |
| Tests | One test file per feature (`tests/test_<domain>.py`, `frontend/e2e/<feature>.spec.ts`). | Per-feature files merge cleanly. |
| Demo data | Extend `scripts/seed_demo.py` keeping existing items intact. | Shared e2e data stays stable. |

Router/page slots exist now even where empty, so the first feature PR for a domain just fills
its files.

## 2. Scheduler (`Scheduler` workflow → `.github/scripts/scheduler.py`)

`build.yml` is **only** dispatched by the scheduler (or a human via `workflow_dispatch`).
Approving a spec (`spec:approved`) queues it; the scheduler decides *when* it runs.

Triggers (`.github/workflows/scheduler.yml`): issue labeled/unlabeled (`spec:approved`,
`agent:needs-human`, `blocked:conflict`, …), a `Build spec` run completing, a PR closing, a
30-minute cron safety net, and manual dispatch. Concurrency group `scheduler` serializes
scheduler runs.

### Config: `docs/kb/concurrency.json`

- `wip_limit` — max concurrent builds (issues labeled `agent:running` or `agent:queued`).
  Currently **3**; override with env `SCHEDULER_WIP_LIMIT` for experiments.
- `serialize_paths` — exclusive "hot" paths: `src/main.py`, `src/deps.py`, `src/worker.py`,
  `frontend/src/App.tsx`, `App.css`, `routes.tsx`, `main.tsx`, `pyproject.toml`, `uv.lock`,
  `frontend/package.json`, `frontend/package-lock.json`, `tests/conftest.py`, `wrangler.jsonc`,
  `docs/GOALS.md`, `.github/`. A spec touching a hot path only starts when **no** other build
  is running/queued and no open PR is editing that hot path; after dispatching it, no further
  dispatches happen in that scheduler run.
- `shared_overlap_paths` — paths that may be edited concurrently by open PRs and
  running/queued builds alike (currently `docs/kb/`, since nearly every spec updates the KB
  and graph); merge conflicts there are resolved on rebase. Hot/serialized paths are **never**
  exempt. (Before this fix the exemption only covered open PR files, so a running build's
  `docs/kb/graph.json` made every other spec look conflicted.)

### Predicted paths for an issue

1. The spec's `- Touches:` header line (backticked paths + un-backticked comma paths).
2. Backticked path-like tokens in the spec's `## In scope` section.
3. `paths` of any capability in `docs/kb/graph.json` with `tracked_by → issue:<N>`.

Specs should therefore list **exact file paths** in `Touches:` / `In scope` — the groomer is
instructed to do this.

### Decision order (candidates = open issues with `spec:approved`, not `agent:running` /
`agent:queued` / `agent:needs-human`, and with no open `agent/issue-<N>` PR)

0. **Spec required, auto-groomed if missing:** a candidate needs a groomed spec comment
   (`<!-- homebar-agent:spec -->`). If `spec:approved` is present without one, the scheduler
   auto-dispatches **Groom spec** (up to `groom_wip_limit` = 2 concurrent, issue labeled
   `agent:grooming`; others wait with `needs-spec`) and never sends it to the builder until
   the spec exists. Raw `idea` issues are also pre-groomed to `spec:ready-for-review` while
   fewer than `spec_review_buffer` (3) await review. See [auto-groom.md](auto-groom.md).
1. Sort by `priority:p0` > `priority:p1` > default, then issue number.
2. Block the issue (`blocked:conflict` label) if:
   - any predicted path overlaps files changed in an open PR (except `shared_overlap_paths`,
     and never for hot paths), or
   - any predicted path overlaps paths of builds already `agent:running` / `agent:queued` or
     dispatched earlier in this run, or
   - a predicted hot path is requested while any build is active, or an open PR edits that hot
     path.
3. Otherwise dispatch if a WIP slot is free; slots are FIFO by priority (no label for plain
   capacity waits — they just stay `spec:approved`).
4. On dispatch: add `agent:queued` (removed, then `agent:running` added when the build starts),
   `gh workflow run build.yml -f issue_number=<N>`.
5. `blocked:conflict` is re-evaluated every run and removed once the conflict clears.

### Labels used

| Label | Meaning |
|---|---|
| `spec:approved` | Queued for scheduling (human approval gate) |
| `priority:p0`, `priority:p1` | Optional priority (p0 first, p1 next, default after) |
| `agent:queued` | Dispatched by scheduler, waiting for the runner to start |
| `agent:running` | Build workflow is running |
| `blocked:conflict` | Scheduler is holding this spec because of a file/PR/hot-path conflict |
| `agent:needs-human` | Build failed or alignment needs a human; excluded from scheduling until removed |

## 3. Dry-run locally

```sh
GITHUB_REPOSITORY=sooflee/homebar python3 .github/scripts/scheduler.py --dry-run
```

Prints WIP, open PRs, candidates, per-issue DISPATCH / BLOCKED / WAIT decisions — no
mutations.

## 4. What is not automatic yet

- **Auto-rebase / update branch** on PRs when `main` moves, and a GitHub merge queue are not
  wired yet; `shared_overlap_paths` conflicts are resolved manually/on rebase for now.
- **Auto-merge** is still off (decision 0004).
- **Agent PRs still don't get separate CI check runs** (GITHUB_TOKEN recursion guard); the
  build workflow itself runs `make check`, repro gate, e2e, and alignment.
