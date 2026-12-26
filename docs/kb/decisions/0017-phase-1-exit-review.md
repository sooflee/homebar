# 0017 — Phase 1 exit review: G1/G3 shipped, G2/G5 carry-over, full party-rehearsal golden path

**Status:** Accepted (2026-12-21); amended 2026-12-26 — Phase 1 closed: #7 menu management
and #12 payment-ready display shipped, follow-ups #40/#41 completed, and the golden path now
covers a single new bar through menu → order → serve → admin history. G2/G5 are marked done
in GOALS.md/graph.json; remaining work is Phase 2 operational confirmation.

## Context

Phase 1 (MVP foundation: G1–G5) was "wrapping up". This review records what is actually
shipped on `main`/production, what remains before Phase 1 is formally closed, and what moves
to Phase 2 (G8). It is paired with extending the golden-path e2e from a guest-only order to
the full party rehearsal.

## Exit criteria by goal

| Goal | Status | Evidence | Remaining |
|---|---|---|---|
| **G1 — Party-ready guest ordering** | **Shipped** (done) | Guest landing bar-code entry (#18), menu/cart/order (#2/#3), My orders status polling (#4), case-insensitive bar slugs/not-found recovery (#19), QR + share link (#8); full party-rehearsal e2e covers landing → menu → cart → order → My orders → Served; live smoke green on production. | Follow-up polish only: order-confirmation card static Pending without direct status link (#40). |
| **G2 — Staff operations** | **Shipped (done; updated 2026-12-26)** | Shift-code auth (#5), live order queue + status transitions (#6), walk-up order form (#38), sign-out (#39); admin shift-code UI (#9). | None — #7 menu management shipped. |
| **G3 — Host control** | **Shipped** (done) | Signup/login + landing entry (#1/#20), bar settings API + page (#21/#37), shift codes create/show-once/revoke (#9), order history page (#10/#36). | None blocking; later polish via ideas. |
| **G4 — Multi-bar isolation** | **Ongoing invariant** | Every bar-scoped query filters by `bar_id`; auth checks ownership; tests cover cross-bar reads/writes; admin bar settings only edits own bar. | Continuous rule for every new endpoint. |
| **G5 — Payments-ready, free today** | **Shipped (done; updated 2026-12-26)** | `payments_enabled = 0`, `payment_status = 'not_required'` modeled from day one; prices/totals server-side; guest order snapshot includes payment status; `payment_status` modeled in API. | None — #12 payment-ready display shipped. Phase 3 = Stripe. |

## Golden path: full party rehearsal

`frontend/e2e/golden-path.spec.ts` now runs the real-party chain across separate browser
contexts (host, guest, staff):

1. Host signs up (`/signup`) → admin dashboard shows guest link/QR → opens the new bar's guest
   menu → creates a shift code on `/admin/shift-codes` (shown once).
2. Host switches to the seeded demo bar admin; guest lands on `/`, enters `demo-bar`, builds
   cart, places order, verifies the server snapshot (`pending`, `not_required`, totals/items),
   and sees Pending on **My orders**.
3. Staff signs in at `/staff` with a shift code, works `/staff/queue` Accept → Start preparing
   → Mark ready → Mark served.
4. Guest's My orders polls to **Served** with the status history.
5. Admin `/admin/orders` (filtered to served) shows the order with its items and total.

Because menu management (#7) is not merged yet, a newly signed-up bar has no drinks; the
order runs against the seeded demo bar while the signup/shift-code slice proves host setup.
When #7 lands, fold the signup bar's menu into the same single-bar rehearsal.

## Decision / Phase status

- Phase 1 exit review recorded and **updated 2026-12-26: Phase 1 is complete** — G1, G2, G3
  and G5's payment-ready foundation are shipped/done in `docs/GOALS.md` and
  `docs/kb/graph.json`; #7/#12 and follow-ups #40/#41 are closed.
- Phase 2 (G8) is the active phase. All G8 features are shipped; remaining confirmation is
  the 7-day live-smoke window, a live-party debrief, and the Phase 2 exit review.
- Non-goals remain unchanged (no real payments, inventory, guest accounts, push, invasive
  tracking).

## Consequences

- Product truth is explicit: two Phase-1 goals are shipped, two are blocked on specific open
  PRs (#35 for #7; #12 behind the same `GuestMenu.tsx` hotspot).
- The next Phase-1 closure move is human: resolve PR #35's conflict (rebase/re-run build),
  merge it, then let #12/#40/#41 unblock; merge #42 (PR #51) when green.
- Any new idea must serve an active goal (Phase 2/G8 or an unblocked flow) and be verified by
  the extended golden path or a targeted test.
