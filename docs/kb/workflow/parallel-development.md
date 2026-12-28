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
  Currently **8**; override with env `SCHEDULER_WIP_LIMIT` for experiments.
- `groom_wip_limit` — max concurrent auto-grooms (`agent:grooming`), currently **3**.
- `backlog_max_pending` — cap on pending human-review backlog (`idea`/`spec:ready-for-review`, excluding approved/declined); backlog generators stop filing above it and the ops digest alerts at cap. Currently **15**. Override with `BACKLOG_MAX_PENDING`.
- `auto_groom_ideas` — pre-groom raw `idea` issues while fewer than `spec_review_buffer`
  (**5**) specs await human review.
- `serialize_paths` — hot/exclusive paths: `src/main.py`, `src/deps.py`, `src/worker.py`,
  `frontend/src/App.tsx`, `App.css`, `routes.tsx`, `main.tsx`, `pyproject.toml`, `uv.lock`,
  `frontend/package.json`, `frontend/package-lock.json`, `tests/conftest.py`, `wrangler.jsonc`,
  `docs/GOALS.md`, `.github/`. A candidate conflicts only with an open PR or in-flight/planned
  build that touches the **same** hot path (or a coupled file in `hot_path_groups`) — not
  with unrelated builds.
- `hot_path_groups` — coupled hot files treated as one lock: `pyproject.toml` ↔ `uv.lock`,
  `frontend/package.json` ↔ `frontend/package-lock.json`,
  `App.tsx`/`App.css`/`routes.tsx`/`main.tsx`, `src/main.py`/`deps.py`/`worker.py`.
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
   auto-dispatches **Groom spec** (up to `groom_wip_limit` = 3 concurrent, issue labeled
   `agent:grooming`; others wait with `needs-spec`) and never sends it to the builder until
   the spec exists. Raw `idea` issues are also pre-groomed to `spec:ready-for-review` while
   fewer than `spec_review_buffer` (5) await review. See [auto-groom.md](auto-groom.md).
1. Sort by `priority:p0` > `priority:p1` > default, then issue number.
2. Block the issue (`blocked:conflict` label) if:
   - any predicted path overlaps files changed in an open PR (except `shared_overlap_paths`,
     and never for hot paths), or
   - any predicted path overlaps paths of builds already `agent:running` / `agent:queued` or
     dispatched earlier in this run, or
   - a hot path or coupled hot-path group file overlaps an active build or open PR (e.g.
     `package.json` vs `package-lock.json`; `App.tsx` vs `App.css`). Unrelated hot paths do
     **not** block each other (older rule blocked any hot path whenever any build was active —
     removed as too conservative).
3. Otherwise dispatch if a WIP slot is free; slots are FIFO by priority (no label for plain
   capacity waits — they just stay `spec:approved`).
4. On dispatch: add `agent:queued` (the build adds `agent:running` **before** removing
   `agent:queued`, and the scheduler also treats active `Build #N` workflow runs as in-flight
   so the same issue is never dispatched twice),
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
GITHUB_REPOSITORY=sooflee/opentap python3 .github/scripts/scheduler.py --dry-run
```

Prints WIP, open PRs, candidates, per-issue DISPATCH / BLOCKED / WAIT decisions — no
mutations.

## 4. What is not automatic yet

- **GitHub merge queue / required-check branch protection** is not wired yet; Conflict
  repair auto-merges `main` into open PR branches and resolves markers (decision 0019).
- **Auto-merge** is handled by the Merge gate for `risk:low` and small non-protected
  `risk:med` PRs with `agent:reviewed` + `goal:aligned` + all checks green (decision 0015);
  `risk:high`, oversized, protected-path, or blocking-label PRs stay human.
- **Agent PRs opened with `GITHUB_TOKEN`** may need workflow approval unless the
  `AGENT_PUSH_TOKEN` secret is configured (see [build-pipeline.md](build-pipeline.md)).

## 5. Merge gate serialization and graph resolver

The **Merge gate** workflow uses a single global concurrency group `merge-gate`
(`cancel-in-progress: false`), so only one PR is evaluated/merged at a time; two low-risk
merges can no longer race and create avoidable conflicts for open PRs. When a PR still
conflicts only on `docs/kb/graph.json`, conflict repair first runs
`.github/scripts/resolve_graph_conflicts.py` — a deterministic union of `nodes` by `id` and
`edges` by `(from, to, rel)` from the git index stages. If that clears all conflicts the LLM
conflict agent is skipped; a same-id content collision or remaining conflicted files still go
to the agent (see [conflict-repair.md](conflict-repair.md)).
