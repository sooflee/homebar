# 0004 — Build workflow opens PRs only; auto-merge deferred

**Status:** Accepted (2026-12-21)

## Context

The target workflow is "human spot-checks + auto-merge low-risk PRs", with a repro gate and
green checks as the gate. Auto-merge on GitHub (`gh pr merge --auto`) only waits safely when
branch protection requires status checks; without branch protection, auto-merge can merge
immediately before CI finishes. Branch protection and required checks (`api`, `web`, `e2e`)
have not been configured yet.

## Decision

- `build.yml` opens/updates a PR labeled `lane:*` and `risk:*` and stops there. A human
  reviews every PR for now.
- No `automerge` label is applied by the harness yet.
- Next step (separate change, after branch protection + required checks exist): enable
  auto-merge for `risk:low` PRs within the size budget when the repo setting
  `allow_auto_merge` is on, and wire `automerge` labeling/merge queue.

## Consequences

- Safe by default; nothing merges without a human until the gate is configured.
- The 20 PRs/day goal is not yet reached end-to-end — a human must review each PR until the
  auto-merge step lands.
