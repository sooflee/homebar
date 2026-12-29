# Agent recovery (auto-clear stale `agent:needs-human` labels)

**Status:** Current

`agent:needs-human` is added when a build/review/fix/conflict/alignment path gives up, but
nothing removed it after the condition cleared. That sticky label hid healthy PRs from the
Merge gate and made Conflict repair / Fix checks skip them. The **Recover stale labels**
workflow clears the label only when a PR has real green evidence, updates its linked issue,
and leaves one deduped recovery comment.

## Components

| Piece | Path | Role |
|---|---|---|
| Workflow | `.github/workflows/recover.yml` | Triggers on `workflow_run` completion of CI, Review, Goal alignment, Conflict repair, Fix checks; hourly cron (`17 * * * *`); manual `workflow_dispatch`; concurrency group `recover-stale` (`cancel-in-progress: false`: one active recovery finishes while newer queued runs replace pending ones) |
| Script | `.github/scripts/recover_stale.py` | stdlib + `gh` CLI; lists open PRs labeled `agent:needs-human`, evaluates recoverability, removes the label from the PR and its linked issue, posts one deduped comment; `--dry-run` prints the plan without mutating |
| Tests | `tests/test_recover_stale.py` | Fake `gh` executable in `PATH`: recoverable/blocked/issue-untouched/dedupe/dry-run/error fail-closed cases |

## Recoverability criteria

A PR is recovered only when **all** hold:

- state `OPEN`, not draft, `mergeable` `MERGEABLE` (anything else — `CONFLICTING`,
  `UNKNOWN` — fails closed), `mergeStateStatus` not `DIRTY`;
- labels include `agent:reviewed` and `goal:aligned`;
- labels do **not** include `needs-revision`, `needs-goal-confirmation`, `blocked:conflict`,
  or `blocked:dependency`;
- all required checks `api`, `web`, `e2e`, `e2e-webkit`, `review`, `alignment` exist for the **current
  head SHA** and concluded `success` (same REST check-runs + commit-status source as
  `.github/scripts/merge-gate.sh`, so stale checks from older commits are ignored; duplicate
  draft-skipped runs are ignored when the same check also succeeded, while all-skipped still
  fails closed).

Any `gh` lookup error skips that PR and logs to stderr without mutating labels (fail closed).
Blocked states — conflicting branch, missing/failing check, `needs-revision`,
`needs-goal-confirmation`, `blocked:*` — keep `agent:needs-human`. An issue is never touched
unless its linked PR is recoverable and open.

## Flow

1. **List:** `gh pr list --state open --label agent:needs-human`.
2. **Evaluate:** fetch PR state, labels and head SHA; query check-runs + commit statuses for
   that exact SHA; resolve the linked issue from `Closes #N` in the PR body or branch
   `agent/issue-<N>` (PR view + issue view are reads done before any mutation).
3. **Recover:** if the linked issue is open and labeled `agent:needs-human`, remove the
   label there; post one comment containing `<!-- homebar-agent:recovered -->` with the head
   SHA and green checks (skipped if that marker already exists on the PR); finally remove
   `agent:needs-human` from the PR. The PR label is removed last because it is the script's
   selector: an earlier failure leaves the PR discoverable for a retry, and the comment
   marker plus idempotent label removal keep retries safe.
4. **Hand off:** label mutations use `RECOVER_MUTATE_TOKEN` (`secrets.AGENT_PUSH_TOKEN`, with
   fallback to `github.token`) so GitHub fires the `pull_request: unlabeled` and `issues:
   unlabeled` events that re-run Merge gate and Scheduler. Events produced by the built-in
   `GITHUB_TOKEN` do not trigger workflows, so without the PAT the labels are cleared but the
   follow-up runs are suppressed until the next cron/manual trigger; the workflow dispatches
   no duplicate runs.

## Manual use

```sh
gh workflow run recover.yml -R sooflee/opentap
python3 .github/scripts/recover_stale.py --dry-run   # local/preview with GH_TOKEN set
```

Requires `GH_TOKEN` and `GITHUB_REPOSITORY`; optional `RECOVER_MUTATE_TOKEN` (writer PAT)
for label/comment mutations. The workflow uses the built-in `github.token` for reads with
`contents: read`, `issues: write`, `pull-requests: write`, `actions: read`, `checks: read`,
`statuses: read` (commit-status REST lookup).
