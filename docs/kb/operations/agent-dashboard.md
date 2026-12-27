# Agent Ops — local ops dashboard

**Status:** Current

A local mission-control page that shows what agents are doing right now and what is in the
pipeline: active workflow runs (which agent + current step, duplicate-run warnings),
**Production & deploy** (release vs main HEAD, API health, D1 migrations, last deploy/live
smoke), **Security & errors** (open security findings, security scan/audit/error monitor
runs), a full-width five-column issue pipeline, open PRs with gates, per-check linked chips,
fixer/conflict-repair status, and safe action buttons, the **Backlog** panel for human
triage, a complete **Needs you** queue (blocked labels, ready merges, failing checks, stale
deploy, specs waiting), grouped PM plan with Scheduler blocker details, goals + stale
warning, and monthly/daily throughput metrics.

## Run it

```sh
make dashboard            # → http://127.0.0.1:4310
# or: node tools/dashboard/server.mjs
# custom: DASHBOARD_PORT=5000 DASHBOARD_REPO=owner/repo node tools/dashboard/server.mjs
```

- Binds **127.0.0.1 only** (never exposed to the network). Every request must carry a local
  `Host` (`127.0.0.1:<port>` or `localhost:<port>`, else `403`), blocking DNS rebinding;
  requests with an `Origin` header must be `http://127.0.0.1:<port>` or
  `http://localhost:<port>` (else `403`). `GET /api/state` returns a per-run `csrfToken`.
- Zero dependencies: Node stdlib HTTP server + one static HTML/JS/CSS page, no build step.
- Data comes from your local **`gh` CLI login** (`gh issue list`, `gh pr list`, `gh run list`,
  `gh run view --json jobs`, `gh pr view --json comments/reviews`, `gh issue view --json comments`)
  plus local repo files (`docs/kb/concurrency.json`, `docs/kb/graph.json`, `docs/GOALS.md`).
- Mutations via `POST /api/action` require `Content-Type: application/json` (else `415`) and an
  `X-Dashboard-Token` header matching the per-run token from `/api/state` (else `403`), in
  addition to the Host/Origin checks, and are validated before any `gh` call:
  - **Backlog decisions** `{issue, action}` (`approve` adds `spec:approved`; `need`/`regenerate`
    adds `groom`; `decline` adds `idea:declined`, comments, closes) — issue must be open.
  - **Bulk approval** `{action: 'approve_all_specs'}` adds `spec:approved` to every open
    `spec:ready-for-review` issue not already approved; returns 409 when none are waiting.
  - **Workflow actions** `{action}` or `{action, pr}`: `run_scheduler`, `run_live_smoke`,
    `run_security_audit`, `run_error_monitor`, `run_conflict_repair`, plus per-PR
    `retry_fix`, `rerun_review`, `rerun_alignment`, `repair_conflict_pr` — dispatch via `gh
    workflow run` (PR must be open).
- Initial load shows a mission-control launch card (starfield, hovering rocket, progress bar);
  when `/api/state` arrives the rocket flies upward before the dashboard appears (reduced-motion
  users get a quick reveal without animation).
- The **Local sync** button (`GET /api/sync-status`) fetches `origin/main`, compares the local
  checkout (`ahead`/`behind`/dirty count), and warns when local `main` is at or above
  `DASHBOARD_BEHIND_WARN` commits behind (default 10). It shows a small notice for smaller
  drift and never mutates the working tree.
- The page auto-refreshes every 10 seconds with a countdown; it pauses when the tab is
  hidden, while you are interacting (5s after pointer/keyboard input), or while an action is
  running. The server caches state for 4 seconds (auxiliary production/workflow data 30s;
  D1 migration status 5 min). `↻ Refresh` forces a fresh read. A sticky top bar has anchor
  links to Needs you, Ops, PRs, Backlog, Pipeline, Goals. Open `<details>`, focus and scroll
  position are preserved across refreshes; the last snapshot is cached in localStorage for
  instant reloads and an optional browser-alert button requests Notification permission.
- PR mergeability uses `gh pr list --json mergeable,mergeStateStatus,statusCheckRollup`; when
  GitHub returns `UNKNOWN` (common right after `main` moves) the server falls back to a
  per-PR `gh pr view` so branch conflicts surface reliably.

## What each panel shows

| Panel | Source | What it tells you |
|---|---|---|
| **Stats row** | derived | Agents working now (agent workflows only), WIP slots used/limit + queued (`docs/kb/concurrency.json`), open PRs (amber + "branch conflicts — rebase needed" count when any PR conflicts), items needing you, backlog calls (specs + raw ideas awaiting your yes/no) |
| **Production & deploy** | `GET /api/health`, `gh api commits/main`, latest Deploy/Live smoke runs, `wrangler d1 migrations list --remote` (5-min cache) | Production release vs main HEAD (`in sync` / `stale deploy` + `make deploy` hint), API health/latency, D1 migration status/local count, last deploy workflow/live smoke runs, **Run Live smoke** / **Run Scheduler** buttons |
| **Security & errors** | open `security` / `source:security-audit` / `source:error-monitor` issues + latest Security scan/audit/Error monitor runs | Open security findings with severity + age, open error-monitor issues, last scan/audit/monitor run status, **Run Security audit** / **Run Error monitor** buttons |
| **Agents working now** | active Actions runs + `run view --json jobs` | One card per active agent run: agent role, issue title, current step, steps done/total, elapsed, agent branch (non-main), workflow run id; **duplicate run** chip + header warning when multiple active `Build spec` runs target the same issue; a muted line lists active **infra** runs (CI, Scheduler, Deploy, Fix checks…) |
| **Work pipeline** | open issues + labels + open PRs | Full-width, five columns: Ideas & triage (no spec label / idea), Spec review (`spec:ready-for-review`), Approved / queue (`spec:approved`, shows `blocked:conflict` chip, priority/source chips), Building / queued (`agent:running`/`agent:queued`), In PR / review (issues with an open `agent/issue-N` PR, colored PR chip: red if conflicting, green if reviewed clean + aligned) |
| **Open pull requests** | open PRs + labels + `mergeable`/`statusCheckRollup` + comments | Sorted by urgency (needs-human → ready human merge → failing checks → conflict → pending): title/branch/linked issue/age, gates, **per-check chips** linked to job logs, conflict chip (`agent repair pending` vs `repair needs human`), `auto-merge ready` / `needs your merge`, fixer/conflict-repair attempts & last outcome (`fix attempts 1/2`, `conflict repair failed 1/2`, active chips), last automation summary, and action buttons (`Open PR`, `Re-run review`, `Re-run alignment`, `Retry fix`, `Repair conflicts`) |
| **Backlog — do we need it?** | open `spec:ready-for-review` (not approved) issues + raw `idea` issues without a spec | Header has **✓ Approve spec & build all (N)** (confirm dialog; adds `spec:approved` to every waiting spec, disabled at 0). Each item asks **"Do we need this feature?"** with the spec's Problem excerpt and goal ids (from the spec comment / issue body; G1–G8), source badge (Scout / UX simulation / Goal gap / Security / Idea), lane + goal chips, age. Buttons: specs → ✓ Approve spec & build (`spec:approved`), ↻ Regenerate (`groom`), ✕ Not now (decline & close); raw ideas → ✓ Yes — draft spec (`groom`), ✕ Not now. Errors show in a banner; state refreshes after each action. Empty state explains the daily Scout/UX cadence and links to GitHub issues. |
| **Needs you** | labels + derived state | Complete human queue: goal-confirmation/revision/agent:needs-human blockers, **ready risk med/high merges** (clean + aligned + all checks green), **failing checks with no active Fix checks run**, **stale production deploy / failed health check**, and **specs awaiting approval**; each with link and relevant action buttons. Plain conflicts handled by Conflict repair are not listed until the agent fails (`agent:needs-human`) |
| **Latest build pipeline** | latest non-skipped `Build spec` run + step statuses | Verification checklist for the most recent build: implement → `make check` → repro gate → Playwright e2e → open PR → review loop → goal alignment (✓/✗/•/–), current step chip (`now: ...`) while running, run conclusion + link; graceful "starting" message when steps are not posted yet |
| **Goals** | `docs/GOALS.md` phases + DoD + `docs/kb/graph.json` + git history | Current phase badge and phase roadmap (completed / current / upcoming), G1–G8 with status colors/capability breakdown, Phase 2 DoD progress + checklist, and a **staleness warning** when `docs/GOALS.md` is ≥5 commits behind HEAD (shows commits since last change) |
| **PM plan — what's next** | open issues + labels + PRs + graph `depends_on` + Scheduler `--dry-run` | Grouped collapsible sections (Needs you / Active-ready / Waiting-backlog) with Scheduler blocker detail naming the blocking PRs/paths (e.g. `PR #90 touches frontend/...`), summary chips over all open issues |
| **Throughput & run time** | workflow runs (last 7d + current month) + merged PRs | Runs, success %, Actions minutes, per-workflow bars, **monthly Actions minutes vs 2,000 Free cap** (approx, from runs), 7-day daily sparkline, merged PRs (7d) split auto-merge vs human, average PR→merge, fix runs / conflict repairs. LLM token cost is still not instrumented (billed separately by DeepSeek) |
| **Recent activity** | last 12 non-skipped workflow runs | Newest runs first (workflow, event, title, ✓/✗/•, relative time, link). Zero-job `pull_request` failure stubs from `GITHUB_TOKEN`-created agent branches are hidden |

## Notes / limits

- Backlog buttons handle need/approve/regenerate/decline and bulk approve-all; Ops/PR buttons dispatch existing
  workflows (validated local-only requests with a per-run CSRF token). Merging PRs, edits to labels/specs, and enabling CI deploy
  are still done directly on GitHub or with `gh`.
- It reflects GitHub state within a few seconds — a just-dispatched run appears on the next
  refresh.
- If `gh` fails (not logged in, rate limited, network), the page keeps the last good snapshot
  and shows a red "refresh failed" banner with the error.
- Port 4310 avoids the local dev ports (FastAPI 8100, Vite 5173, Playwright 4173).
