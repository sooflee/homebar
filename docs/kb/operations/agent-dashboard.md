# Agent Ops — local ops dashboard

**Status:** Current

A local mission-control page that shows what agents are doing right now and what is in the
pipeline: active workflow runs (which agent + current step), the issue pipeline (ideas → spec
review → approved → building), open PRs with their gates (review clean, on goal, risk), the
**Backlog** panel that asks "Do we need this feature?" for each Idea Scout / UX-sim / backlog
item with Yes / Approve / Regenerate / Not now buttons, items that need a human decision
(goal questions, revisions, failures), the last build's test/verification steps, recent
activity, and goal progress.

## Run it

```sh
make dashboard            # → http://127.0.0.1:4310
# or: node tools/dashboard/server.mjs
# custom: DASHBOARD_PORT=5000 DASHBOARD_REPO=owner/repo node tools/dashboard/server.mjs
```

- Binds **127.0.0.1 only** (never exposed to the network).
- Zero dependencies: Node stdlib HTTP server + one static HTML/JS/CSS page, no build step.
- Data comes from your local **`gh` CLI login** (`gh issue list`, `gh pr list`, `gh run list`,
  `gh run view --json jobs`, `gh pr view --json comments/reviews`, `gh issue view --json comments`)
  plus local repo files (`docs/kb/concurrency.json`, `docs/kb/graph.json`, `docs/GOALS.md`).
- The only mutations are the **Backlog decisions** via `POST /api/action`
  (`{issue, action}` with `action` ∈ `approve` | `need` | `regenerate` | `decline`, validated,
  issue must be open): `approve` adds `spec:approved`; `need`/`regenerate` adds `groom`;
  `decline` adds `idea:declined`, comments, and closes the issue as "not planned".
- The page refreshes every 10 seconds (pauses when the tab is hidden); the server caches for
  4 seconds and dedupes concurrent refreshes. `↻ Refresh` forces a fresh read.

## What each panel shows

| Panel | Source | What it tells you |
|---|---|---|
| **Stats row** | derived | Agents working now (agent workflows only), WIP slots used/limit + queued (`docs/kb/concurrency.json`), open PRs, items needing you, backlog calls (specs + raw ideas awaiting your yes/no) |
| **Agents working now** | active Actions runs + `run view --json jobs` | One card per active agent run: which agent (Builder / Reviewer + revision / Alignment reviewer / Spec groomer / Fresh reviewer), issue title, current step, steps done/total, elapsed, branch; a muted line lists active **infra** runs (CI, Scheduler, Deploy) |
| **Work pipeline** | open issues + labels | Four columns: Ideas & triage (no spec label / idea), Spec review (`spec:ready-for-review`), Approved / queue (`spec:approved`, shows `blocked:conflict` chip, priority chip), Building / queued (`agent:running`/`agent:queued`); issues with an open `agent/issue-N` PR are linked as "Linked to open PRs" |
| **Open pull requests** | open PRs + labels | PR title/number/branch/linked issue/age, risk & lane chips, and **gates**: `✓ review clean` (`agent:reviewed`) or `needs revision`, `✓ on goal` (`goal:aligned`) or `goal question` (`needs-goal-confirmation`), diffstat +/-; `automerge` chip if present |
| **Backlog — do we need it?** | open `spec:ready-for-review` (not approved) issues + raw `idea` issues without a spec | Each item asks **"Do we need this feature?"** with the spec's Problem excerpt and goal ids (from the spec comment / issue body), source badge (Scout / UX simulation / Idea), lane + goal chips, age. Buttons: specs → ✓ Approve spec & build (`spec:approved`), ↻ Regenerate (`groom`), ✕ Not now (decline & close); raw ideas → ✓ Yes — draft spec (`groom`), ✕ Not now. Errors show in a banner; state refreshes after each action. |
| **Needs you** | PR labels needing human action + issue `agent:needs-human` | Goal-confirmation questions (extracted from the alignment comment), revision summaries from the reviewer comment, failed/blocked builds — each linked |
| **Latest build pipeline** | latest non-skipped `Build spec` run + step statuses | Verification checklist for the most recent build: implement → `make check` → repro gate → Playwright e2e → open PR → review loop → goal alignment (✓/✗/•/–) with run conclusion + link |
| **Goals** | `docs/GOALS.md` phase + `docs/kb/graph.json` | G1–G7 with status pill and how many capabilities are active/in review out of total |
| **PM plan — what's next** | open issues + labels + PRs + graph `depends_on` | Ordered work queue with next action per issue: `needs you` → `building` → `ready to build` → `PR ready (risk med/high)` → `spec review` → `idea` → `blocked: conflict` → `blocked: dependency` (unmet deps shown as #numbers) |
| **Throughput & run time** | workflow runs (last 7d) + merged PRs | Runs, success %, total Actions minutes with per-workflow bars, merged PRs in 7d, average PR→merge hours. LLM token cost is billed separately by DeepSeek |
| **Recent activity** | last 12 non-skipped workflow runs | Newest runs first (workflow, event, title, ✓/✗/•, relative time, link). Zero-job `pull_request` failure stubs from `GITHUB_TOKEN`-created agent branches are hidden |

## Notes / limits

- Backlog buttons handle need/approve/regenerate/decline. Other actions (dispatch, re-run
  alignment, merge, label edits) are still done via GitHub labels/comments or `gh` commands.
- It reflects GitHub state within a few seconds — a just-dispatched run appears on the next
  refresh.
- If `gh` fails (not logged in, rate limited, network), the page keeps the last good snapshot
  and shows a red "refresh failed" banner with the error.
- Port 4310 avoids the local dev ports (FastAPI 8100, Vite 5173, Playwright 4173).
