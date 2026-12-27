# 0018 — Systematic idea generation: G8 gap issues, deterministic signals, security issues, dogfood personas, triage discipline

**Status:** Accepted (2026-12-21) · amended 2026-12-27: live-smoke confirmation window is 1 day.

## Context

Idea generation relied on free-form Scout/UX-sim runs plus manual inbox notes. G8
(party-proof reliability & observability) still had backlog capabilities with no issue
tracking them (analytics/funnel, feedback channel, performance budgets, Worker error
monitoring). Out-of-scope bullets from merged specs disappeared after merge, security scan
failures did not create issues, and personas only covered guest/staff/admin-signed-out
surfaces rather than real party roles (host setup, bartender rush, group order). Human
triage could also leave raw ideas undecided for days.

## Decision

1. **Phase 2 definition of done in `docs/GOALS.md`** (G8): live smoke 1 day,
   full party-rehearsal golden path green (Chromium + WebKit), frontend + Worker error capture
   with deduped auto-filed issues, privacy-friendly funnel analytics, in-app feedback +
   post-party debrief loop, performance budgets gated in CI, zero serious/critical axe
   violations on shipped pages, low-risk auto-merge intact, phase exit review recorded.
2. **G8 gap issues filed** (`source:goal-gap`, label created) and linked in
   `docs/kb/graph.json`:
   - #52 privacy-friendly guest funnel analytics (`cap:analytics-funnel`);
   - #53 structured Worker/API error logging (`cap:worker-error-logging`);
   - #54 auto-file deduped bug issues from client/Worker errors
     (`cap:error-issue-pipeline`);
   - #55 accessibility closure: axe serious/critical gate + fixes (`cap:accessibility-closure`);
   - #56 post-party debrief template + feedback-to-backlog loop
     (`cap:post-party-feedback`, template at `docs/debriefs/TEMPLATE.md`);
   - existing G8 issues updated in graph: #41 feedback link (`cap:feedback-channel`),
     #42 performance budgets (`cap:performance-budgets`, merged PR #51, done), #43 frontend
     error capture (`cap:error-monitoring`, done).
3. **Deterministic signals for the Idea Scout:** new `scripts/idea_signals.py` generates a
   read-only report appended to `.github/agent/idea-prompt.md` on every Scout run:
   - **goal/capability gap audit** — capabilities in `backlog`/`in_progress` with no open
     `tracked_by` issue in `docs/kb/graph.json`;
   - **out-of-scope harvest** — deferred bullets from recently closed issue specs and merged
     PR bodies (deduped, capped);
   - **TODO/FIXME/HACK ledger** — `path:line` hits in source/scripts;
   - **recent failed workflow runs** — telemetry hints from `gh run list`.
   `idea-scout.yml` grants `pull-requests: read` and `actions: read` so the script can fetch
   those signals; `idea-scout.sh` injects the report into the prompt. Zero ideas remains a
   valid Scout result; the Scout still dedupes against open/closed issues and graph.
4. **Security scan telemetry → issue:** `security.yml` gains a `report-failure` job that on
   failures outside PRs (push to main, schedule, manual) opens/comments a deduped bug issue
   labeled `bug`, `lane:bug`, `source:security`, `priority:p1` with run/commit links. (PR
   failures stay visible in checks and do not spam issues.)
5. **Dogfood personas (3 new, 9 total × Chromium + WebKit):** `frontend/personas/journeys.spec.ts`
   adds `host-party-setup` (log in, dashboard/QR, create shift code, settings, order history),
   `bartender-rush` (sign in, walk-up order, advance queue through served), and
   `guest-group-order` (three-drink round with note → My orders). Critic prompt and
   `docs/kb/workflow/ux-sim.md` updated to treat those shipped surfaces as valid review
   targets.
6. **Human triage discipline:** `HUMAN.md` documents a backlog rubric (decide raw ideas
   within a few days — Yes → `groom`, Not now → decline; approve specs only after the five
   gates and within a 2–4 rolling window; use `priority:*`/`depends_on` deliberately; weekly
   prune; run debriefs after real parties via `docs/debriefs/TEMPLATE.md`). `source:goal-gap`
   and `source:security` are recognized in Agent Ops sourcing.

## Consequences

- Every G8 capability now has an issue or explicit completed slice; the gap audit in
  `idea_signals.py` will surface future untracked capabilities automatically.
- Out-of-scope follow-ups and failed-run/TODO evidence reach the Scout without manual
  curation, while remaining human-approved (nothing is built without `spec:approved`).
- More personas add ~10–15s to UX simulation runtime locally; runs remain bounded/capped.
- Performance budgets (#42 / PR #51) merged during this batch and are marked done; new
  issues #52–#56 will be auto-groomed while the spec review buffer has room; human triage
  decides which enter the building window (G8 reliability first, especially #53/#54/#55).
- Security failures outside PRs now enter the same backlog loop as live smoke and flake check
  issues, with dedupe by `source:security`.
