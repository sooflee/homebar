# Homebar — Goals

> **Owner:** Benson (human). This file is the source of truth for what Homebar is trying to
> achieve and what it deliberately is *not* doing yet. Agents read it together with
> `docs/kb/graph.json` before building and every PR is checked against both
> (`Alignment check` workflow). **Only humans edit the Goals section or goal nodes** —
> agents and PRs may propose changes, but they must be confirmed by a human.

## North star

A host can run a real home-bar night on Homebar: guests scan a QR code and order drinks from
their phones, bartenders/servers serve them from a live queue and keep the menu current, and a
few friends can each run their own bar on the same deployment — free today, ready for guest
payments later — while an agentic workflow ships small, verified PRs that stay on goal.

## Current phase

**Phase 1 — MVP foundation (in progress).** Make a bar usable end-to-end by guests, staff, and
the host: auth, menu, ordering, order queue, multi-bar isolation, deployed and tested. Money
is tracked in data but not charged.

## Goals

### G1 — Party-ready guest ordering
A guest opens `/b/{slug}` (QR/link), no login, sees the menu grouped by category (including
sold-out and free items), builds a cart, submits an order, and tracks its status on the same
device.
- **Success signals:** guest can complete menu → cart → order → status in Playwright e2e;
  prices/totals are computed server-side; other guests' orders are not visible.
- **Tracked by:** #2 (in review, PR #14), #3, #4, #8. **Status:** in progress.

### G2 — Staff operations
A bartender or server signs in with a shift code, works the live order queue (accept → prepare
→ ready → served / cancel), takes orders for walk-up guests, and updates drinks, categories,
and availability.
- **Success signals:** shift-code sessions are bar-scoped and revocable; invalid transitions
  are rejected; menu edits are reflected on the guest menu.
- **Tracked by:** #5, #6, #7, #9. **Status:** in progress.

### G3 — Host control
A host signs up and owns one bar: bar settings, staff shift codes (create/show-once/revoke),
and order history.
- **Success signals:** admin sessions are secure by default; an admin only sees their own
  bar; plaintext shift codes are shown once and never stored or listed.
- **Tracked by:** #1, #9, #10. **Status:** in progress.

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
- **Tracked by:** #12 (now), future Stripe spec (Phase 3). **Status:** in progress.

### G6 — Trustworthy agent workflow
Work flows idea → groomed spec → human-approved → agent-built PR with proof: failing test on
`main` first, `make check`, Playwright user validation with screenshots, and a goal-alignment
check against this file and the knowledge graph. Misaligned or goal-ambiguous PRs stop for
human confirmation.
- **Success signals:** every agent PR has repro-gate proof, e2e validation, screenshots, and
  an alignment verdict; `needs-goal-confirmation` is resolved by a human before merge.
- **Tracked by:** the workflow itself (`.github/workflows/`, `docs/kb/workflow/`).
  **Status:** current (auto-merge not yet enabled).

### G7 — Quality, docs, operability
Green CI (api, web, e2e), one-command deploy to the `pages.dev` origin, an accurate knowledge
base, and a runbook a human can follow.
- **Success signals:** `make check` and CI pass on main; KB/goals/graph match reality;
  runbook works from a clean machine.
- **Tracked by:** #11, #13, docs/KB upkeep. **Status:** in progress.

## Phases / roadmap

1. **Phase 1 — MVP foundation (current):** G1–G4 end-to-end for a single bar and friends'
   bars, plus G6/G7 workflow and docs.
2. **Phase 2 — Hardening + payments readiness:** finish G5 display (#12), frontend tests
   (#11), runbook (#13), accessibility/polish, then prepare payment specs.
3. **Phase 3 — Guest payments:** Stripe/tap-to-pay behind `payments_enabled` (G5), order
   payment states, webhooks, staff comp/void flows.

## Non-goals (MVP)

- Real payment processing, tabs, tips, refunds (Phase 3 at the earliest)
- Inventory counting/depletion, recipes/ingredients, drink modifiers (notes only), photo uploads
- Push notifications/websockets (polling is fine)
- Guest accounts, social features, analytics beyond order history
- Native apps, printing, offline mode, i18n
- Charges for hosts or guests of any kind in the MVP

## How goals change (human intervention)

- A PR that introduces a new direction, contradicts a non-goal, or works on something no goal
  covers gets the `needs-goal-confirmation` label and a comment with one clear question.
- A human resolves it by: confirming the existing goal (comment + re-run **Alignment check**),
  declining the PR, or editing `docs/GOALS.md` and `docs/kb/graph.json` in a human-approved PR
  and re-running the alignment check.
- Agents must never silently invent or rewrite goals; they record proposals under
  "Suggested graph updates" / "Open questions".
