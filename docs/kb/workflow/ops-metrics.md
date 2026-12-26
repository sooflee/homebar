# Ops metrics: workflow health digest, stale-work alerts, and Actions budget freeze

**Status:** Current

The factory watches its own control plane so workflow failures, stale human-gated issues,
Actions budget burn, backlog pressure, generator health, and generated-issue yield do not
sit unnoticed.

## Workflow + script

- `.github/workflows/ops-metrics.yml` runs daily at `45 6 * * *` UTC and on
  `workflow_dispatch` (concurrency group `ops-metrics`, no cancel-in-progress). It ensures
  the labels `source:ops-metrics` and `ops:freeze` exist, then runs
  `python3 .github/scripts/workflow_metrics.py` with `GH_TOKEN` and `GITHUB_REPOSITORY`.
  It requests `actions: write` (instead of the spec's `actions: read`) so the scheduler
  nudge (`gh workflow run scheduler.yml`) can actually dispatch. Repository variables with
  the same names as the threshold env overrides below are passed through to the script.
- `.github/scripts/workflow_metrics.py` uses only the Python stdlib and the `gh` CLI.
  `--dry-run` (or `DRY_RUN=1`) prints the summary and planned actions with zero GitHub
  mutations.

## What it computes

Reads workflow runs via paginated `gh api repos/<repo>/actions/runs?created=...` covering
the full 7d and month-to-date windows (the spec's literal `gh run list --limit 200` only
covered ~2-3 days at this repo's scheduled-run volume) plus open issues/PRs:

| Metric | Notes |
|---|---|
| Last 24h | completed runs, failed runs, success rate %, Actions minutes (`updatedAt - createdAt` for completed non-skipped runs); skipped and neutral runs are excluded from the counted success/failure denominator |
| Last 7d | completed runs and failure rate |
| Month-to-date (UTC calendar month) | completed runs and Actions minutes |
| `agent:needs-human` | open count and oldest age; issues older than `STALE_NEEDS_HUMAN_HOURS` are flagged |
| Open PRs | open count and count carrying blocking labels (`needs-revision`, `needs-goal-confirmation`, `blocked:conflict`, `blocked:dependency`) |
| Backlog | pending open ideas + specs awaiting review (`idea`/`spec:ready-for-review`, excluding approved/declined) vs `backlog_max_pending`, raw ideas vs specs waiting, oldest pending age; alert at cap |
| Generator yield (all time) | per `source:*` label: total, open, `spec:approved`, closed after approval, `idea:declined` — tracks which generators produce actionable work |
| Generator health | last completed conclusion/time + 7d failure/run count for Idea scout, UX/user sims, prod/security audits, error monitor, security scan, live smoke, flake check, scoped red team; failing last runs alert and top failing workflows (7d) are listed |

Missing or malformed timestamps are handled defensively (no crash, zero minutes).

## Thresholds (env overrides)

| Env var | Default | Meaning |
|---|---|---|
| `ACTIONS_MONTHLY_CAP` | `2000` | GitHub Actions minutes per month (Free cap) |
| `ACTIONS_WARN_PCT` | `75` | Usage warning threshold in the digest |
| `ACTIONS_FREEZE_PCT` | `90` | Usage freeze threshold (guard issue) |
| `FAILURE_RATE_ALERT_PCT` | `40` | Alert when 24h failure rate is at/above this |
| `MIN_RUNS` | `5` | Minimum 24h counted runs (success + failed; skipped/neutral excluded) before failure-rate alerting |
| `STALE_NEEDS_HUMAN_HOURS` | `24` | Age after which an open `agent:needs-human` issue is stale |
| `BACKLOG_MAX_PENDING` | `docs/kb/concurrency.json` → `backlog_max_pending` (`15`) | Pending human-review backlog cap; digest alerts at cap and generators stop filing new ideas/specs above it |

Threshold comparisons are inclusive (`>=`) for warning/freeze/failure alerts and strict
(`>`) for "older than" stale issues.

## Issues and dedupe

- **Digest:** one open issue titled `[ops] Workflow health digest` labeled
  `source:ops-metrics`, updated in place (timestamp, metrics table, alert list) or created
  when missing. Finder matches by title across all open issues (independent of labels) and
  picks the lowest-numbered open match, so reruns never create duplicates; updating
  re-adds `source:ops-metrics` if it was removed.
- **Budget guard:** when month-to-date minutes are at or above
  `ACTIONS_MONTHLY_CAP * ACTIONS_FREEZE_PCT / 100`, one open issue titled
  `[ops] Actions budget guard — builds paused` is created (labels `ops:freeze` +
  `priority:p0`) or updated, and the scheduler is nudged (`gh workflow run scheduler.yml`).
  When usage drops below the threshold again (e.g. a new UTC month), the workflow removes
  `ops:freeze`, closes the guard with a recovery comment, and nudges the scheduler.
  The guard is matched by exact title among all open issues, independent of its current
  labels: an unrelated issue that happens to carry `ops:freeze` is never edited or closed,
  and removing `ops:freeze` from an open guard does not cause a duplicate guard to be
  created. Both digest and guard issues are created with `--assignee`
  (`ISSUE_ASSIGNEE`, default `sooflee`) because GITHUB_TOKEN-created issues do not trigger
  `auto-assign.yml`. Candidate issues are fetched via REST and filtered to trusted authors
  (OWNER/MEMBER/COLLABORATOR or `github-actions[bot]`), so external issues can never be
  edited, labeled, or closed even if retitled to match.

## Scheduler pause

`.github/scripts/scheduler.py` checks for an open `ops:freeze` issue at startup with one
`gh issue list --state open --label ops:freeze --limit 1 --json number,title,url` call.
If found it prints `scheduler: PAUSED — ops:freeze active (#N)`, makes no label/dispatch/
groom mutations, and exits 0 (also in `--dry-run`). Resume by closing the guard issue or
removing `ops:freeze`; a human can pause or resume immediately, but while month usage
remains at or above the freeze threshold the next daily `ops-metrics` run re-adds
`ops:freeze` to the open guard or recreates it if closed, re-pausing the scheduler. The
override lasts until then unless the cap/freeze threshold is raised or usage drops below
the threshold (for example in a new month), when the workflow auto-recovers.

## Local checks

```sh
uv run pytest tests/test_workflow_metrics.py tests/test_scheduler_freeze.py -q
python3 .github/scripts/workflow_metrics.py --dry-run   # needs gh auth + GITHUB_REPOSITORY
```
