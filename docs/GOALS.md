# Opentap — Goals

> **Owner:** Benson (human). This file is the source of truth for what Opentap is trying to
> achieve and what it deliberately is *not* doing yet. Agents read it together with
> `docs/kb/graph.json` before building and every PR is checked against both
> (`Alignment check` workflow). **Only humans edit the Goals section or goal nodes** —
> agents and PRs may propose changes, but they must be confirmed by a human.

## North star

A restaurant can run real table service on Opentap: guests scan a table QR code to order food
and drinks from their phones, staff manage tables and serve from a live queue, and hosts keep
the menu current — free today, ready for guest payments later — while an agentic workflow
ships small, verified PRs that stay on goal. Existing bar/home-bar ordering remains supported
while Opentap grows into restaurant table ordering.

## Current phase

**Phase 1 — MVP foundation (complete; exit review recorded in decision 0017).**
G1 (guest ordering), G2 (staff operations), G3 (host control) and G5's payment-ready display
are shipped and verified on production; the golden path rehearses the full party chain
(host setup → guest order → staff serves → guest status → admin history). All Phase 1 items
are closed: **#7 menu management**, **#12 payment-ready display**, QR/share #8, plus
follow-ups #40/#41. There are no open Phase 1 items; any remaining hardening is tracked
under Phase 2 below.

**Phase 2 — Party-proof hardening (complete; exit review recorded in decision 0024).**
G8 made the live product trustworthy for a real party — live smoke + full golden-path
coverage, error/feedback loops, privacy-friendly analytics/funnel, accessibility closure
(axe + WebKit parity), performance budgets, and human-free low-risk merges. All Phase 2
definition-of-done items are verified in the exit review below.

**Phase 3 — Guest payments + restaurant table QR ordering (current).**
Stripe/tap-to-pay behind `payments_enabled` (G5): order payment states, webhooks, and staff
comp/void flows (ADR 0025 accepted; no real money moves until a human approves live mode).
Restaurant table QR ordering (G9) is complete: tables, per-table QR codes, table-scoped guest
orders, staff/admin table tools, and food/drink menu items (epic #347 and #348–#356; exit
review recorded in decision 0026).

## Goals

### G1 — Party-ready guest ordering
A guest opens `/b/{slug}` (QR/link), no login, sees the menu grouped by category (including
sold-out and free items), builds a cart, submits an order, and tracks its status on the same
device.
- **Success signals:** guest can complete menu → cart → order → status in Playwright e2e;
  prices/totals are computed server-side; other guests' orders are not visible.
- **Tracked by:** #2 ✅, #3 ✅, #4 ✅, #18 ✅, #19 ✅, #8 ✅ (QR/share), #40 ✅
  (order-confirmation card links to live status). **Status:** shipped (done).

### G2 — Staff operations
A bartender or server signs in with a shift code, works the live order queue (accept → prepare
→ ready → served / cancel), takes orders for walk-up guests, and updates drinks, categories,
and availability.
- **Success signals:** shift-code sessions are bar-scoped and revocable; invalid transitions
  are rejected; menu edits are reflected on the guest menu.
- **Tracked by:** #5 ✅, #6 ✅, #7 ✅, #9 ✅, #38 ✅, #39 ✅ (shipped).
  **Status:** shipped (done).

### G3 — Host control
A host signs up and owns one bar: bar settings, staff shift codes (create/show-once/revoke),
and order history.
- **Success signals:** admin sessions are secure by default; an admin only sees their own
  bar; plaintext shift codes are shown once and never stored or listed.
- **Tracked by:** #1 ✅, #9 ✅, #10 ✅, #20 ✅, #21 ✅, #36 ✅, #37 ✅ (shipped).
  **Status:** shipped (done).

### G4 — Multi-bar isolation
A few friends can each host their own bar on the same deployment. Bars are isolated by slug,
sessions, and every bar-scoped query.
- **Success signals:** cross-bar reads/writes return 404/403; guest endpoints expose only
  public menu data and the caller's own orders.
- **Tracked by:** every feature spec (rule in `AGENTS.md` rule 8). **Status:** ongoing.

### G5 — Payments-ready, free today
Prices, order totals, and payment status are modeled from day one (`payments_enabled = 0`,
`payment_status = 'not_required'`), with a clear seam for Stripe/tap-to-pay later. No real
money moves in the MVP.
- **Success signals:** UI shows prices/totals/status correctly; no payment provider calls or
  secrets exist while the flag is off; enabling payments later requires only additive specs.
- **Tracked by:** #12 ✅ (payment-ready price/payment-status display shipped), future
  Stripe spec (Phase 3). **Status:** payments-ready foundation shipped (done).

### G6 — Trustworthy agent workflow
Work flows idea → groomed spec → human-approved → agent-built PR with proof: failing test on
`main` first, `make check`, Playwright user validation with screenshots, and a goal-alignment
check against this file and the knowledge graph. Misaligned or goal-ambiguous PRs stop for
human confirmation.
- **Success signals:** every agent PR has repro-gate proof, e2e validation, screenshots, an
  alignment verdict, a fresh review loop (inline comments + revision rounds) with a bounded
  fixer for red CI/Review checks, and low-risk PRs (`risk:low` + `agent:reviewed` +
  `goal:aligned` + all checks green) merge via the **Merge gate**; `needs-goal-confirmation`
  is resolved by a human before merge. Idea Scout (with systematic capability-gap,
  out-of-scope, TODO-ledger and failed-run signals), 9 dogfood UX personas (Chromium +
  WebKit), security-scan failure issues and live-smoke/flake issues feed the backlog; Agent
  Ops shows agents/pipeline/backlog/PM plan/metrics.
- **Tracked by:** the workflow itself (`.github/workflows/`, `docs/kb/`).
  **Status:** current.

### G7 — Quality, docs, operability
Green CI (api, web, e2e), one-command deploy to the `pages.dev` origin, an accurate knowledge
base, and a runbook a human can follow.
- **Success signals:** `make check` and CI pass on main (api with coverage gate ≥85%, web,
  e2e, Vitest); Dependabot + security scan (Bandit + npm audit) wired and failures open
  deduped `source:security` issues outside PRs; daily flake check; live smoke green against
  `https://homebar-8d5.pages.dev`; full party-rehearsal golden-path e2e green; KB/goals/graph
  match reality; runbook works from a clean machine.
- **Tracked by:** #11 ✅, #13 ✅, quality workflows (`.github/workflows/live-smoke.yml`,
  `flake-check.yml`, `security.yml`), docs/KB upkeep. **Status:** in progress.

### G8 — Party-proof reliability & observability (Phase 2)
The site is not just tested — it is watched and improved from real signals. A real party
should survive: no unexplained white screens, fast enough on phones, accessible, with
feedback and errors flowing back into the idea/backlog loop.
- **Success signals:** live smoke every 2h + after deploy passes read-only checks against
  production (landing, demo menu, /staff, 404s, /api/health); full party-rehearsal golden
  path (host setup → guest order → staff serves → guest tracks Served → admin history) is
  required in CI; error monitoring (frontend recovery screen + bounded client errors, Worker
  error logging) auto-files deduped bug issues; privacy-friendly aggregate analytics/funnel
  shows where guests drop (menu → cart → order → status); in-app feedback link + post-party
  debrief loop turn real friction into backlog issues; performance budget (LCP + bundle size)
  gates CI; personas run on Chromium + **WebKit**, axe finds zero serious/critical issues on
  shipped pages and gates CI.
- **Tracked by:** #43 ✅ (frontend error recovery + client error capture), #42 ✅ (performance
  budgets, PR #51), #41 ✅ (in-app feedback link), #52 ✅ (analytics/funnel), #53 ✅
  (Worker/API error logging), #54 ✅ (error→issue pipeline), #55 ✅ (accessibility closure),
  #56 ✅ (post-party debrief loop), plus `cap:*` nodes in `docs/kb/graph.json`.
  **Status:** shipped (done; Phase 2 exit review recorded in decision 0024).

### G9 — Restaurant table QR ordering (Phase 3)
A restaurant operator can create tables, generate/print per-table QR codes, and let guests
scan a table QR code to open that restaurant's menu and place orders bound to that table.
Staff can see/filter orders by table and close/clear a table session, and admins can rotate or
deactivate table QR tokens safely.
- **Success signals:** `tables` schema and admin table CRUD are bar-scoped; every active table
  has an unguessable QR token resolving to a mobile-friendly `/t/{qr_token}` menu/order flow;
  orders carry server-derived table metadata with cross-table/cross-bar isolation; staff queue
  shows table labels/filters and can close a table session; admin UI manages tables/QR
  preview/download/print/rotation; Playwright mobile e2e + axe accessibility coverage passes;
  existing guest/walk-up/payment flows remain compatible.
- **Tracked by:** epic #347 and slices #348 (table schema/admin CRUD), #349 (QR token and
  generation/printing), #350 (public table QR route and table-scoped ordering), #351
  (restaurant food/drink menu items and copy), #352 (staff table view/filter/session clear),
  #353 (admin tables/QR UI), #354 (table QR e2e + accessibility), #355 (QR token lifecycle and
  order access isolation), #356 (payment/acceptance compatibility and docs). Follow-on launch
  extras: #405 guest Pay now UI (gated off), #406 staff new-order alert, #407 bulk table
  creation/print-all QR sheet.
  **Status:** shipped (done; Phase 3 exit review recorded in decision 0026).

## Phase 2 definition of done (G8)

Phase 2 is complete when all of these are true on `main` and production:

- [x] **Live smoke green for 1 day** (2-hourly + post-deploy) and
      `source:live-smoke` has no open failure. (Verified 2026-12-27: 8/8 green runs from
      2026-12-26T01:01Z through 2026-12-27T01:06Z; #269 closed.)
- [x] **Full party-rehearsal golden path green** in CI on Chromium and WebKit
      (`frontend/e2e/golden-path.spec.ts`), including single-bar signup → menu → order →
      serve → history.
- [x] **Error monitoring live:** frontend recovery screen + bounded `client_errors` (#43),
      Worker/API structured error logging (#53), and a scheduled monitor that auto-files
      deduped bug issues (#54) with no PII/tokens.
- [x] **Privacy-friendly analytics/funnel live:** cookie-free aggregate counters (#52) show
      menu → cart → order placed → status conversion/drop-off per bar/day, with no
      per-person tracking.
- [x] **Feedback loop live:** in-app feedback link (#41) and post-party debrief
      template/conversion loop (#56) exist, and a debrief has been triaged into backlog
      issues/inbox notes. (Rehearsal debrief triaged 2026-12-26 to
      `docs/inbox/2026-12-26-demo-bar-rehearsal-debrief.md`; follow-ups #264/#265 closed;
      #270 closed 2026-12-27. Live-party debrief remains the standing post-party ritual.)
- [x] **Performance budgets gate CI:** landing + guest-menu LCP and bundle-size budgets
      enforced (#42, merged PR #51).
- [x] **Accessibility closure:** zero serious/critical axe violations across shipped pages,
      enforced in CI on Chromium + WebKit (#55).
- [x] **Low-risk auto-merge healthy** (`risk:low` + `agent:reviewed` + `goal:aligned` + all
      checks green) with human gates intact; Phase 2 exit review recorded. (Audited
      2026-12-27: PRs #279/#278/#277/#276/#274 auto-merged with all required checks green;
      risk:med/high and needs-* PRs stayed human-gated. Exit review: decision 0024.)

## Phases / roadmap

1. **Phase 1 — MVP foundation (complete; exit review 0017):** G1, G2, G3 and G5
   payment-ready foundation shipped; #7/#12 and follow-ups #40/#41 closed; G4 remains an
   ongoing invariant.
2. **Phase 2 — Party-proof hardening (complete; exit review 0024):** G8
   reliability/observability — G8 features shipped (#41–#43, #52–#56), 1-day live-smoke
   window green, debrief loop triaged, low-risk auto-merge audited.
3. **Phase 3 — Guest payments + restaurant table QR ordering (current):** Stripe/tap-to-pay
   behind `payments_enabled` (G5), order payment states, webhooks, staff comp/void flows,
   plus Opentap restaurant table QR ordering (G9, #347–#356; complete per decision 0026).

## Non-goals (MVP)

- Real payment processing, tabs, tips, refunds (Phase 3 at the earliest)
- Inventory counting/depletion, recipes/ingredients, drink modifiers (notes only), photo uploads
- Push notifications/websockets (polling is fine)
- Guest accounts, social features, invasive/ad-tech analytics or per-person tracking
  (privacy-friendly aggregate funnel counts are allowed under G8)
- Native apps, receipt/kitchen printing, offline mode, i18n (printable table QR cards are in Phase 3 scope)
- Charges for hosts or guests of any kind in the MVP
- Storing guest PII beyond the optional display name and order note

## How goals change (human intervention)

- A PR that introduces a new direction, contradicts a non-goal, or works on something no goal
  covers gets the `needs-goal-confirmation` label and a comment with one clear question.
- A human resolves it by: confirming the existing goal (comment + re-run **Alignment check**),
  declining the PR, or editing `docs/GOALS.md` and `docs/kb/graph.json` in a human-approved PR
  and re-running the alignment check.
- Agents must never silently invent or rewrite goals; they record proposals under
  "Suggested graph updates" / "Open questions".
