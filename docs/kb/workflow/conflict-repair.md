# Conflict repair (bounded auto-resolution of PR merge conflicts)

**Status:** Current

When `main` moves while a PR is open, the PR branch can become conflicted ("This branch has
conflicts that must be resolved"). A write-mode agent resolves those conflicts automatically
instead of leaving the PR blocked until a human rebases it.

## Components

| Piece | Path | Role |
|---|---|---|
| Workflow | `.github/workflows/conflict-repair.yml` | Triggers on `push` to `main`, `pull_request` `[opened, synchronize, reopened, ready_for_review]`, 4-hourly cron safety net, manual `workflow_dispatch` (`pr_number`, `force`); detection polls `mergeable` up to 4× while GitHub reports `UNKNOWN`; setup + agent only when conflicts exist; concurrency group `conflict-repair` |
| Script | `.github/scripts/conflict-repair.sh` | For each conflicting PR: merge `origin/main` into the PR branch, try deterministic `docs/kb/graph.json` resolution first, run the conflict agent on any remaining conflicted files, check no markers remain, complete merge commit, run `make check` + Playwright e2e, push with `AGENT_PUSH_TOKEN`; on failure abort/reset, comment, add `agent:needs-human`; enforces attempt cap |
| Graph resolver | `.github/scripts/resolve_graph_conflicts.py` | Stdlib-only union of conflicted `docs/kb/graph.json` from git index stages: nodes by `id`, edges by `(from, to, rel)`, deterministic ordering; same-id differing content or malformed JSON exits 2 without touching the working file |
| Prompt | `.github/agent/conflict-prompt.md` | Read-only intent + write-mode edit of conflicted files only: preserve both main's and PR's changes, merge `docs/kb/graph.json` nodes/edges without duplicates, no scope creep, no commits/pushes |
| Decision | `docs/kb/decisions/0019-auto-conflict-repair.md` | Why + guardrails |

## Flow

1. **Detect:** on PR events it checks that PR; otherwise all open non-draft, non-fork PRs,
   polling `gh pr view --json mergeable,mergeStateStatus` up to 4× when GitHub reports
   `UNKNOWN` right after a push; if none conflict, the job stops before checkout.
2. **Skip / cap:** forks, dependabot branches, and closed/draft PRs are skipped. Automatic
   runs (push to `main`, PR events, 4-hourly cron) and manual dispatches default to
   `force=true`, so `agent:needs-human` PRs and the failed-attempt cap are ignored — conflict
   repair always retries (explicit `force=false` restores the skip/cap behavior; successful
   repairs never consume the cap as `main` keeps moving).
3. **Merge + resolve:** `git merge --no-edit origin/main` on the PR branch (merge commit, no
   force-push). If `docs/kb/graph.json` is conflicted, `resolve_graph_conflicts.py` runs first;
   when it succeeds that file is staged and removed from the conflicted list. If no conflicted
   files remain, the LLM conflict agent is skipped and the summary is
   `Resolved docs/kb/graph.json deterministically (union of nodes/edges, no content collisions).`
   Otherwise the agent resolves the remaining conflict markers (including any graph.json
   resolver fallback). The harness verifies every conflicted file is marker-free, stages and
   commits the merge, then runs `make check` + `npm --prefix frontend run test:e2e`.
4. **Push / comment:** on success pushes the merge commit with the PAT → CI/Review/Alignment/
   Merge gate re-run, and posts `### Auto conflict repair — resolved` with the agent summary,
   resolved files and pushed SHA.
5. **Give up safely:** if the agent errors, leaves markers, checks fail, or push fails, the
   merge is aborted and the branch reset (nothing broken pushed), a failure comment + local
   check tail is posted, and `agent:needs-human` is added.

## Manual use / retry

```sh
gh workflow run conflict-repair.yml -R sooflee/homebar -f pr_number=57
gh workflow run conflict-repair.yml -R sooflee/homebar -f pr_number=57 -f force=false  # opt out of force
```

Agent role variables: `AGENT_CONFLICT` / `AGENT_MODEL_CONFLICT` (fallback `AGENT_FIX` /
`AGENT_MODEL_FIX` → `AGENT` / `AGENT_MODEL`; default DeepSeek via Claude Code).

## Relationship to other loops

- **Fix checks** (`fix-checks.sh`) repairs red CI/Review on an open PR; **Conflict repair**
  fixes branch conflicts first (merge `main` + resolve markers + verify) and pushes so the
  normal checks run on the merged branch.
- **Merge gate** auto-merges `risk:low` PRs and small safe `risk:med` PRs (per
  `scripts/merge_policy.py`: ≤300 changed lines, no protected paths) that are `MERGEABLE` with
  green checks; it no longer has to wait on a human for conflict resolution.
- **Scheduler** still blocks *unbuilt* approved issues whose predicted files overlap open
  PRs; conflict repair only updates already-open PR branches.
