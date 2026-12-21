# 0010 — Auto-groom returns specs for human approval; dependency-gated scheduling

**Status:** Accepted (2026-12-21)

## Context

0009 let auto-groom inherit a pre-existing `spec:approved`: approving an un-specced issue
auto-groomed it and then built immediately, so the human never confirmed the actual spec.
The owner asked to (1) stop auto-groom from inheriting approval, (2) approve a rolling window
in dependency order instead of the whole backlog, and (3) handle the 11 bulk-approved issues.
The scheduler also had no notion of issue order/dependencies; it built by issue number and
conflict locks only.

## Decision

1. **No inherited approval.** When the Scheduler auto-grooms a `spec:approved` issue that has
   no spec, it removes `spec:approved` at dispatch; `post-spec.sh` also strips
   `spec:approved` when it sees `agent:grooming` (auto-groom). The finished spec returns as
   `spec:ready-for-review`; a human must add `spec:approved` after reading it. Manual `groom`
   flow is unchanged.
2. **Dependencies in the graph.** `depends_on` edges were added between issues
   (`issue:N depends_on issue:M`), validated by `scripts/check_graph.py` (issue→issue only,
   cycle detection). The Scheduler treats a dependency as satisfied only when that issue is
   closed. Candidates with unmet dependencies are held with the **`blocked:dependency`**
   label; raw-idea auto-groom skips ideas whose dependencies are not done. Scheduler triggers
   on issue close as well.
   Edges: #5→#1, #7→#5, #3→#2, #4→#3, #6→#3+#5, #9→#5, #10→#1+#3, #8→#1, #12→#3+#6.
3. **Rolling window preserved:** raw-idea auto-groom only runs while fewer than
   `spec_review_buffer` (3) specs wait in `spec:ready-for-review`; `groom_wip_limit` 2;
   building keeps `wip_limit` 3 with conflict/hot-path locks. Bulk approvals of un-groomed
   issues were cleared back to raw ideas so the buffer fills in dependency order.

## Consequences

- Approve → spec drafted → you confirm the actual spec → build. The spec review stop is
  restored while `groom` stays automatic.
- Out-of-order approvals are held with `blocked:dependency` instead of building against
  missing foundations (#5 staff auth waits for #1, etc.).
- The graph is now the ordering source; keep `depends_on` edges updated when capabilities
  land. A future PM planner can consume the same edges.
