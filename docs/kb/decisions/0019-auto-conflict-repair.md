# 0019 — Auto conflict repair: agent merges main into conflicting PR branches and resolves conflicts

**Status:** Accepted (2026-12-21)

## Context

When another PR merged into `main`, open agent PR branches became conflicted (`mergeable:
CONFLICTING` / "This branch has conflicts that must be resolved"). Nothing repaired them:
`merge-gate.sh` only detected conflicts and commented/skipped (and only ran for low-risk PRs),
`fix.yml` only reacted to failed CI/Review `workflow_run`s, the Scheduler only gates builds
before they start, and GitHub Free has no native merge queue / auto-update-branch. A clean,
reviewed PR (e.g. #57 for issue #53) could sit blocked until a human rebased it; #35 needed a
manual conflict resolution.

## Decision

Add a bounded **Conflict repair** workflow (`.github/workflows/conflict-repair.yml` +
`.github/scripts/conflict-repair.sh` + `.github/agent/conflict-prompt.md`):

1. **Triggers:** `push` to `main` (the moment branches become conflicted), every 4 hours as a
   safety net, and manual `workflow_dispatch` with `pr_number` + optional `force=true`.
2. **Cheap detection first:** a `Find conflicting open PRs` step queries open non-draft,
   non-fork PRs and uses `gh pr view --json mergeable,mergeStateStatus` (falling back past
   `gh pr list`'s transient `UNKNOWN`) to select `CONFLICTING` / `DIRTY` ones. Checkout,
   dependency setup, Playwright and agent CLI installation only run when conflicts exist.
3. **Per PR:** merge latest `origin/main` into the PR branch (merge commit, no force-push),
   run a write-mode agent on the conflicted files with instructions to preserve both main's
   and the PR's intent (including merging `docs/kb/graph.json` additions without dropping
   nodes/edges), then the harness verifies no conflict markers remain, completes the merge
   commit, runs `make check` + Playwright e2e, and pushes with `AGENT_PUSH_TOKEN` so
   CI/Review/Alignment/Merge gate re-run.
4. **Guardrails:** max **2** attempts per PR counted via `<!-- homebar-agent:conflict-repair -->`
   comments; failures abort the merge and reset the branch (nothing broken is pushed), post a
   comment with resolved conflict files / check tail, and add **`agent:needs-human`**; PRs
   with `agent:needs-human` are skipped unless `force=true`; forks/dependabot branches are
   skipped; workflow `concurrency` serializes runs; goal-alignment/human-only decisions are
   untouched.
5. **Failure/retry UX:** exhausted PRs get one `<!-- homebar-agent:conflict-exhausted -->`
   comment and `agent:needs-human`; manual retry:
   `gh workflow run conflict-repair.yml -R sooflee/homebar -f pr_number=<N> -f force=true`.
6. **Dashboard:** Agent Ops flags conflicting PRs in Needs you / Open PRs / PM plan / stats.

## Consequences

- A merge conflict on an agent PR self-heals once the next main push/schedule runs; the PR
  gets a merge commit, fresh CI/Review/Alignment results, and returns to `MERGEABLE` without
  human rebasing.
- Agent + setup cost is only paid when at least one PR actually conflicts (detection is a
  few seconds of `gh` calls).
- Ambiguous semantic conflicts may still end at `agent:needs-human`; the cap prevents loops
  and failed attempts never push partial/broken conflict markers.
- `AGENTS` role variable `AGENT_CONFLICT` (fallback `AGENT_FIX` → `AGENT`) with matching
  `AGENT_MODEL_CONFLICT` lets a different harness/model be used for conflict repair.
