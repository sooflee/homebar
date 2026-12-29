# 0026 — Phase 3 restaurant table QR ordering exit review: G9 complete

**Status:** Accepted (2026-12-29, owner-directed)

## Context

Phase 3 delivered restaurant table QR ordering (G9) alongside the gated guest-payments
work. The G9 slices (#348–#356) and the follow-on launch slices (#405–#407) are merged and
closed; this review verifies the G9 success signals in `docs/GOALS.md` and marks the goal
complete. Guest payments remain implemented but **off** (`payments_enabled = 0`); this
review does not approve live payments, which still require the readiness evidence and human
live-mode gate in `docs/kb/operations/phase3-payments-readiness.md`.

## Definition-of-done verification

| G9 success signal | Status | Evidence |
|---|---|---|
| `tables` schema and admin table CRUD are bar-scoped | **Verified** | #348 and #353 closed; `tests/test_tables.py`, `frontend/e2e/admin-tables.spec.ts`; table routes live in `src/routes_admin.py` and `src/routes_public.py`. |
| Every active table has an unguessable QR token resolving to `/t/{qr_token}` | **Verified** | #349 closed; opaque per-table tokens in `src/table_qr.py`, `tests/test_table_qr.py`, `tests/test_table_security.py`; rotated-away tokens return 404 and inactive tables return 410 (`Table is unavailable`). |
| Table-scoped guest ordering uses server-derived table metadata with isolation | **Verified** | #350 and #355 closed; `/t/{qr_token}` flow in `frontend/e2e/table-ordering.spec.ts`, isolation/access tests in `tests/test_table_security.py` and `tests/test_table_orders.py`. |
| Restaurant food/drink menu items and Opentap copy | **Verified** | #351 closed; food/drink kind, menu manager and guest menu copy covered by menu tests and e2e. |
| Staff queue shows table labels/filters and closes table sessions | **Verified** | #352 closed; `frontend/e2e/table-staff.spec.ts`, `frontend/src/test/StaffQueuePage.test.tsx`; table session close/clear and active-order guard tests in `tests/test_staff_queue.py`. |
| Admin UI manages tables, QR preview/download/print/rotation, and bulk QR sheets | **Verified** | #353, #349, and #407 closed; `/admin/tables` and `/admin/tables/qr` covered by `frontend/e2e/admin-tables.spec.ts`, `frontend/e2e/admin-table-qr.spec.ts`, and component tests. |
| Staff new-order alerting without disrupting walk-up/table flows | **Verified** | #406 closed; persistent `role="status"` live region, dismissible banner, title count, polling sequencing, and walk-up suppression covered in `frontend/src/test/StaffQueuePage.test.tsx`; `frontend/e2e/staff-queue.spec.ts` covers the mobile new-order alert and `frontend/e2e/staff-walkup-order.spec.ts` covers walk-up confirmation live-region clearing. |
| Accessibility, mobile e2e, and compatibility with existing flows | **Verified** | #354 and #356 closed; Playwright Chromium + WebKit and axe coverage in CI (`CI` api/web/e2e/e2e-webkit succeeded on `main` commit `08dcf6f`; `Security scan` Bandit/npm-audit also passed); #405 guest Pay now UI is merged behind `payments_enabled = 0`. |

## Status and follow-ons

- **G9 is complete.** `goal:restaurant-table-ordering`, `cap:table-qr-ordering`, epic #347,
  and issue nodes #348–#356 / #405–#407 are marked done in `docs/kb/graph.json`, and
  `docs/GOALS.md` records the exit review as decision 0026.
- **Adjacent launch extras shipped:** #407 bulk table creation/print-all QR sheet, #406
  staff new-order alert, and #405 guest Pay now UI (gated off while payments are disabled).
- **Guest payments remain off.** All Phase 3 payment slices are merged (#281–#287,
  #330–#339); their graph issue nodes remain open/in_progress tracking records per the
  payments readiness runbook convention. Production remains fail-closed with
  `payments_enabled = 0` and provider env unset until the owner records test-mode evidence,
  kill-switch rehearsal, and explicit live-mode approval per decision 0025 and the payments
  readiness runbook.

## Production note

At review time `/api/health` reported `ok` on production release `b87d297`; `main` was
`08dcf6f`. Deploying the latest `main` to production is a normal human-approved runbook step
(`deploy.yml`), not a G9 gap.

## Consequences

- Phase 3 restaurant table QR ordering is closed; no G9 gap issues remain open.
- #347 is closed by this bookkeeping change. Future restaurant-ordering polish should enter
  the backlog as new ideas/specs rather than reopening G9.
- Keep payments off until the separate human live-mode gate; follow the payments readiness
  runbook when the owner chooses to enable paid orders.
