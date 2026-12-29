# Phase 3 payments — production readiness and exit review

**Status:** ADR 0025 accepted (#280 closed) / live mode blocked by #283 guest checkout API
and remaining ADR follow-up slices (issue #288, serves G5 + G7); coding for
#281/#282/#284/#285/#286/#287 and ADR follow-ups #330/#331/#332/#333/#335/#336/#338 has
merged (for the #281–#287 tracking nodes, graph issue nodes remain open while their
capability nodes are done; ADR follow-up graph nodes vary).

## Status

Phase 3 guest payments are **not live**. ADR 0025 (#280) is owner-accepted and #283
(guest checkout payment API) remains open; merged work covers #281
ledger/state machine, #282 stub provider seam/admin toggle, #284 payment-status display, #285 webhook
verification core, #286 comp/void actions, and #287 e2e/flag-off work (their graph issue
nodes stay `open` per the tracking convention while capability nodes are `done`). ADR 0025
follow-ups also shipped: #330 Phase 3 schema migration + local migration tracking/triggers,
#331 Stripe adapter/kill switch/reconcile+expire helpers, #332 order snapshots/acceptance
gating/legacy fixups, #333 staff walk-up checkout-session endpoint + shared helper, #335
admin payment-review API, #336 frontend exponent-aware money mode, and #338 admin
price-reentry endpoint/currency guards, and #334 public webhook route + atomic state writes.
Remaining slices: #283 guest checkout, #337 comp/void extensions, and #339 admin payment
settings/price-reentry/review UI + ops digest. Real
payments remain an
MVP non-goal until the human owner explicitly approves Phase 3 and live mode. The production
defaults stay:

- `payments_enabled = 0`
- `payment_status = 'not_required'`

**No real money moves until a human approves live mode.** Agents never flip live mode or
process real charges. This runbook is the single human-followable checklist for turning
#288's done-when gates into evidence, rolling back via the kill switch, and recording the
Phase 3 exit review.

## Admin payments ops digest

The admin Payments screen (`/admin/payments`, linked from the `/admin` dashboard) is the
owner-facing surface for payment operations; it renders only bounded, server-whitelisted
fields and never shows guest details, guest tokens, or provider secrets.

- **Payment settings:** shows `payments_enabled`, whether the provider is configured
  (`payments_configured`), the current `currency`, persisted `price_exponent_mode`, and
  `price_reentry_pending`. Warnings flag unsupported currencies, zero-decimal legacy
  menus, pending price re-entry, and an unconfigured provider. Enable/disable calls
  `PATCH /api/admin/bar` with `{payments_enabled}` only (never a bare mode flag) and
  surfaces server 409/422 `detail` messages inline.
- **Price re-entry:** when required (pending flag or zero-decimal bar still on
  `legacy_100`) or requested via **Re-enter menu prices** (labelled **Re-enter menu prices
  (optional)** with an explanatory note when re-entry is not required), the form lists
  every menu item with explicit minor-unit inputs parsed by the shared `{mode}` money
  helper. A **Cancel** button next to **Save menu prices** closes the form and clears
  inputs/messages without changing the bar (disabled while a save is in flight). Submitting
  sends the full manifest with the current `base_menu_version` and `base_menu_digest` to
  `POST /api/admin/bar/price-reentry`. A stale version/digest conflict reloads the bar and
  menu and requires the admin to review and confirm again; the mode only flips to
  `minor_units` when the server accepts the full manifest.
- **Payment reviews:** the queue lists `GET /api/admin/payment-reviews` filtered by
  `open` / `resolved` / `ignored` (or all), showing source, reason, order/session ids, and
  bounded detail. Open rows can be **Resolve**d or **Ignore**d via
  `PATCH /api/admin/payment-reviews/{id}`; a cross-bar/404 response shows an inline error
  and reloads the queue. Empty states explain when no reviews match. Open reviews are the
  admin/ops digest for captured-money and stuck-session alerts so those outcomes are never
  log-only; check `GET /api/admin/payment-reviews?status=open` during operations checks.
- **Staff queue payment fields:** staff queue cards render each order's snapshotted
  `currency`, `price_exponent_mode`, `payment_status`, `payment_state`, and table label,
  and unpaid walk-up orders can create/reuse a hosted Checkout link
  (`POST /api/staff/orders/{id}/checkout-session`) shown with a QR code; admin order history
  renders the same payment state and checkout link when present.
- **Validation:** component/unit tests in `frontend/src/test/AdminPaymentsPage.test.tsx`
  (mode parsing and 409/422/404 error states) and mobile Playwright coverage with
  screenshots in `frontend/e2e/admin-payments.spec.ts`.

## Dependency gate

Every dependency must be closed (merged and verified) before go-live gates can be signed:

- #280 — Phase 3 payments design ADR — **accepted/closed**: accepted by owner on
  2026-12-28 (`docs/kb/decisions/0025-phase-3-payments-design.md`)
- #281 — payments table + state machine — **merged** (`cap:payments-persistence` done)
- #282 — provider config seam + admin toggle — **merged** (`cap:payments-config` done;
  extended by ADR follow-up)
- #283 — guest checkout API — **open** (remaining implementation slice)
- #284 — guest payment-status display — **merged** (`cap:payment-display` done)
- #285 — verified webhook — **merged** (verification core; atomic route/state writes
  shipped in #334)
- #286 — staff comp/void actions — **merged** (`cap:payment-actions` done; extensions per
  ADR 0025)
- #287 — payment e2e + flag-off regression — **merged**

ADR 0025 follow-up slices:

- #330 — Phase 3 payment schema migration + migration tracking/triggers — **merged**
- #331 — Stripe adapter, kill switch, reconcile/expire helpers — **merged**
- #332 — order snapshots, acceptance gating, legacy zero-total/cancelled fixups — **merged**
- #333 — staff walk-up checkout-session endpoint + shared helper — **merged**
- #335 — admin payment-review API — **merged**
- #336 — frontend exponent-aware money-mode migration — **merged**
- #338 — admin price-reentry endpoint + currency-exponent guards — **merged**
- #283 — guest checkout API — **open**
- #334 — public webhook route + atomic state writes — **merged**
- #337 — staff comp/void extensions — **open**
- #339 — admin payment settings/price-reentry/review UI + ops digest — **open**

## Go-live gates

- [ ] **Dependency gate:** #280–#287 and the ADR 0025 follow-ups (#330–#339) are closed
  and the Phase 3 design ADR is recorded under `docs/kb/decisions/` and marked Accepted.
- [ ] **Database + provider config:** payments migration applied to production D1 with
  `make db-migrate-remote` and verified with read-only evidence. Provider secrets/bindings
  are configured outside the repo (Cloudflare dashboard/secrets, **test mode first**) and
  are never committed, printed, or pasted into issues.
- [ ] **Webhook verification:** the public webhook endpoint (#334, using the #285 signature
  verification core) is verified against test-mode events. Record sanitized evidence in an
  issue comment covering **signature** verification and **replay/idempotency** outcome, with
  no secrets or PII.
- [ ] **Kill-switch rehearsal:** rehearse both levers: (a) admin `payments_enabled = 0`
  hides pay UI and stops provider calls, keeping `not_required` orders and both
  `frontend/e2e/golden-path.spec.ts` + #287 flag-off regression green; (b) set
  `PAYMENTS_KILL_SWITCH=1` and confirm new checkout sessions and payments-enabled order
  creation return 503 while webhooks still reconcile existing payments. Record both results.
- [ ] **Automated + security gates:** `make check`, the e2e suite including #287's payment
  e2e and `frontend/e2e/accessibility.spec.ts`, and the security scans
  (`.github/workflows/security.yml`: Bandit + npm audit) pass. Confirm no secrets/PII in
  logs, issues, or artifacts.
- [ ] **Human live-mode approval gate:** the human owner posts an explicit comment approving
  live-mode rollout, naming the target release SHA and the test-mode evidence. Agents never
  flip live mode or process real charges.
- [ ] **Exit review:** record the Phase 3 **exit review** ADR in `docs/kb/decisions/` using
  the next free number (currently after 0025; do not pre-allocate it now). The human updates
  `docs/GOALS.md` and `docs/kb/graph.json` (`cap:stripe-payments` and G5 status/scope), run
  `make graph-check` (must print `Graph check OK`), and close #288 with linked evidence/PRs.

## Evidence comment template

Paste this checklist into the #288 rollout comment and fill every field (never include
secrets or PII):

```markdown
- Date (UTC):
- Human approver:
- Target release SHA:
- Dependency PRs: #280, #281, #282, #283, #284, #285, #286, #287, #330, #331, #332, #333, #334, #335, #336, #337, #338, #339
- Design ADR path (`docs/kb/decisions/…`, status Accepted):
- Migration verification (read-only evidence from production D1):
- Provider config in test mode (yes/no; no secret values):
- Webhook test-mode event:
  - signature verification result:
  - replay/idempotency result:
- Kill-switch rehearsal:
  - admin toggle (`payments_enabled = 0`; pay UI hidden, no provider calls,
    `payment_status = 'not_required'`, golden path + #287 flag-off regression):
  - env kill switch (`PAYMENTS_KILL_SWITCH=1`; checkout/order creation 503, webhooks still
    accepted for reconciliation):
- `make check` summary:
- E2E / accessibility (`frontend/e2e/accessibility.spec.ts`) results:
- Security scan results (`.github/workflows/security.yml`):
- Secrets/PII check (logs, issues, artifacts):
- Live-mode approval statement (human comment + target SHA):
- Exit-review ADR link:
```

## Rollback / kill switch

There are two kill-switch levers: turning `payments_enabled = 0` with the #282 admin toggle
hides the guest pay UI and stops provider calls while the free-today path and the golden
path stay green; setting `PAYMENTS_KILL_SWITCH=1` (ADR 0025) additionally fails closed
new checkout sessions and queued/guest order creation for payments-enabled bars (503) while
webhooks remain accepted for reconciliation. Rehearse both. Never delete payment rows or
edit applied migrations. If provider configuration is wrong or verification fails, fail
closed to payments off (`payments_enabled = 0` and/or `PAYMENTS_KILL_SWITCH=1`), post the
sanitized evidence in #288, and do not proceed to live-mode approval.

## Out of scope / never

This runbook is documentation and tracking only. Never include here: provider code, SDKs, or
keys; real charges; migrations or backend/frontend changes; agent edits to `docs/GOALS.md`
or goal nodes/edges in `docs/kb/graph.json`; or Phase 3 implementation work (#280–#287, #330–#339).
Never commit secrets, print env values, or paste real provider payloads/PII into issues.
