# 0023 — Phase 1 closure and G8 feature completion

**Status:** Accepted (2026-12-26, owner-directed) · amended 2026-12-27: live-smoke operational window is 1 day.

## Context

Decision 0017 left Phase 1 open with two carry-over items: #7 menu management (PR #35) and
#12 payment-ready display. Since then both shipped, the golden path now builds the new bar's
menu in the same rehearsal, and the G8 feature set (#41–#43, #52–#56) is closed and deployed.
This decision supersedes the open status in 0017 without rewriting that historical record.

## Decision

1. **Phase 1 is complete.** G1, G2, G3 and G5's payment-ready foundation are shipped; #7/#12
   and follow-ups #40/#41 are closed; G4 remains an ongoing isolation invariant.
2. **G8 features are shipped** — error capture/recovery + Worker logging + error monitor
   (#43/#53/#54), privacy-friendly funnel analytics (#52), in-app feedback + debrief loop
   (#41/#56), performance budgets (#42), and accessibility closure on Chromium + WebKit
   (#55). The full golden path runs on Chromium and WebKit.
3. **Phase 2 remains open only for operational confirmation**: 1 day of green
   live smoke on production, a live-party debrief triaged to backlog/inbox, and the Phase 2
   exit review decision.
4. `docs/GOALS.md` and `docs/kb/graph.json` reflect these statuses; a scripted rehearsal
   debrief (`docs/debriefs/2026-12-26-demo-bar-rehearsal.md`) was triaged to
   `docs/inbox/` to exercise the loop while the live-party debrief remains pending.

## Consequences

- Agents should treat Phase 2 operational confirmation as the active phase; no Phase 1
  carry-over work is pending.
- Historical decision 0017 stays unchanged; this record explains the closure delta.
