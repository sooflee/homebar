# 0024 — Phase 2 exit review: G8 complete, Phase 3 (guest payments) next

**Status:** Accepted (2026-12-27, owner-directed)

## Context

Decision 0023 closed Phase 1 and G8 feature work, leaving Phase 2 open for operational
confirmation: a green live-smoke window, a triaged post-party debrief, and this exit review.
The owner shortened the live-smoke window from 7 consecutive days to 1 day during this review
(see the amendments on decisions 0018 and 0023) and directed closure of the remaining
confirmation tickets (#269, #270, #271).

This review verifies the Phase 2 definition of done in `docs/GOALS.md` and marks G8 done.

## Definition-of-done verification

| DoD item | Status | Evidence |
|---|---|---|
| **Live smoke green for 1 day** (2-hourly + post-deploy); no open `source:live-smoke` failure | **Verified** | 8/8 non-skipped `Live smoke` runs succeeded from `2026-12-26T01:01Z` through `2026-12-27T01:06Z` (4 scheduled, 4 dispatch); last failure was `2026-12-25T23:37Z`; no open `source:live-smoke` issues. Tracked in #269 (closed 2026-12-27). |
| **Full party-rehearsal golden path green** on Chromium + WebKit | **Verified** | `frontend/e2e/golden-path.spec.ts` runs the single-bar chain (host signup → shift code → staff menu → guest order → staff serves → guest status → admin history) on both engines in CI; #64/#65 closed. |
| **Error monitoring live** | **Verified** | Frontend recovery + bounded `client_errors` (#43), structured Worker/API `server_errors` (#53), and scheduled deduped error→issue monitor (#54) shipped; Error monitor run `2026-12-27T03:03Z` succeeded. |
| **Privacy-friendly analytics/funnel live** | **Verified** | Cookie-free aggregate funnel counters (`POST /api/bars/{slug}/funnel-events`) and `scripts/funnel_report.py` report menu → cart → order → status per bar/day with no per-person identifiers (#52 closed). |
| **Feedback loop live** | **Verified** | In-app feedback (#41) and debrief template + `scripts/debrief_to_inbox.py` converter (#56) shipped. Rehearsal debrief `docs/debriefs/2026-12-26-demo-bar-rehearsal.md` converted to `docs/inbox/2026-12-26-demo-bar-rehearsal-debrief.md`; follow-ups triaged (#264/#265 closed). #270 closed 2026-12-27; live-party debriefs continue as the post-party ritual (`HUMAN.md` §4H). |
| **Performance budgets gate CI** | **Verified** | Landing + guest-menu LCP and gzip bundle-size budgets enforced in CI (#42, PR #51). |
| **Accessibility closure** | **Verified** | Zero serious/critical axe violations across shipped pages, enforced in CI on Chromium + WebKit (#55/#111 closed). |
| **Low-risk auto-merge healthy + human gates intact; exit review recorded** | **Verified** | Audited 2026-12-27: recent low-risk PRs #279, #278, #277, #276, #274 carried `risk:low` + `agent:reviewed` + `goal:aligned` (plus `automerge`) with zero failing checks and were merged by successful **Merge gate** runs. Risk:med/high and `needs-*` PRs (#261, #256, #253, #251, #231, #247) were not auto-merged, confirming human gates stayed intact. Tracked in #271. |

## Goal and phase status

- **G1** done, **G2** done, **G3** done, **G5** done, **G6** current, **G7** in progress,
  **G8** done; **G4** remains an ongoing isolation invariant.
- **Phase 2 is complete.** **Phase 3 — Guest payments** is the current phase: Stripe /
  tap-to-pay behind `payments_enabled`, order payment states, webhooks, and staff
  comp/void flows, subject to a human-approved Phase 3 spec.
- `docs/GOALS.md` and `docs/kb/graph.json` reflect these statuses (G8 and its capabilities
  marked done; decision 0024 linked).

## Production note

At review time `/api/health` was `ok` on production release `2e1d9fa`; `main` was `d1a68d5`
(recent docs and bug-fix merges after the last manual deploy). The deployed release contains
the G8 feature set verified by live smoke; deploying the latest `main` remains a normal
human-approved runbook step, not a Phase 2 gap.

## Consequences

- Phase 2 is closed; no G8 gap issues remain open. #269, #270, and #271 are closed.
- Agents should treat Phase 3 (guest payments) as the active product direction and wait for
  an approved spec; no real payments move while `payments_enabled` is off.
- Keep the operational loops running: live smoke, golden-path e2e, low-risk Merge gate audit,
  and the post-party debrief → inbox ritual after every real party.
- Historical decisions 0017, 0018, and 0023 keep their original records (with dated
  amendment notes for the live-smoke window); this decision supersedes the remaining open
  status in 0023.
