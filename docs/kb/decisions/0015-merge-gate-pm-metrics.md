# 0015 — Merge gate (low-risk auto-merge on GitHub Free), golden-path e2e, PM plan + metrics in Agent Ops

**Status:** Accepted (2026-12-21); update (2026-12-25): small safe `risk:med` PRs (≤300
changed lines, no protected paths) may now also auto-merge; high, oversized, protected-path,
and blocking-label PRs stay human.

## Context

Branch protection, required status checks, and merge queue are unavailable on a private repo
under GitHub Free (API: "Upgrade to GitHub Pro or make this repository public"). Human
merging was the bottleneck. The owner also asked for a golden path test and cost/duration
telemetry + a PM planner panel.

## Decision

1. **Golden-path e2e** (`frontend/e2e/golden-path.spec.ts`): the "party rehearsal" — guest
   opens landing with bar code → menu → cart → places order → verifies API snapshot
   (`pending`, `payment_status: not_required`, `total_cents`, item prices) → My orders shows
   Pending. Runs in CI's normal e2e job; extend it as staff-serve/admin-history stages land.
2. **Merge gate** (`.github/workflows/merge-gate.yml` + `.github/scripts/merge-gate.sh`):
   because native auto-merge has no required-check gate without branch protection, a custom
   workflow triggered on CI/Review/Goal-alignment completion, PR label/sync events, and
   manual dispatch evaluates each open PR: labels must include `risk:low`, `goal:aligned`,
   `agent:reviewed`; none of `needs-goal-confirmation`, `needs-revision`, `agent:needs-human`,
   `blocked:*`; state OPEN, not draft; mergeable not CONFLICTING; and all five checks
   `api web e2e e2e-webkit review alignment` must be `success`. If all pass it squash-merges with the
   writer PAT (`AGENT_PUSH_TOKEN`) and deletes the branch (adds `automerge` label). Med/high
   risk PRs and anything with blocking labels stay for a human. Conflict case comments once
   (marker) and skips.
   - Repository flags `allow_auto_merge` and `allow_update_branch` were enabled (API allowed
     them even on Free), but the Merge gate does the gating itself.
   - Branch protection / required checks / merge queue remain unavailable until GitHub Pro or
     a public repo; note in HUMAN.md.
3. **Agent Ops: PM plan + throughput metrics** (`tools/dashboard/server.mjs` + `app.js`):
   - `pmPlan`: ordered list of open issues with status + next action, derived from labels,
     open PRs, review/alignment state, `depends_on` unmet deps, and conflict blocks
     (`needs you` → `building` → `ready to build` → `PR ready` → `spec review` → `idea` →
     `blocked: conflict` → `blocked: dependency`).
   - `metrics`: last-7-days workflow runs (count, success %, total Actions minutes, per
     workflow breakdown), merged PRs in 7d, and average PR→merge hours, computed from
     `gh run list` + merged PRs (no new secrets; LLM token cost remains on DeepSeek billing).
   - Layout updated: Backlog + PM plan in left column; Pipeline, latest build, Metrics,
     Goals, Activity on the right.

## Consequences

- Low-risk, fully green, aligned, reviewed PRs merge without a human (observed baseline:
  14 merged PRs, avg 1.4h PR→merge, 60 runs/70% success/128m Actions time in the last week).
- Risk med/high (e.g. #1 auth, #3 cart, #5 staff auth, #6 queue) still require human review.
- If a low-risk PR's branch conflicts with main after a parallel merge, the merge gate comments
  and skips; someone must rebase/re-run the build.
- Dashboard metrics are approximate (GitHub run durations include setup/install time); no
  token-level cost accounting yet.
