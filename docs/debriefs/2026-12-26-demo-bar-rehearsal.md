# Party debrief — 2026-12-26 — demo-bar-rehearsal

> Scripted party rehearsal (golden-path e2e + production read-only audit + UI audit), not a
> live guest party. Saved to exercise the debrief → inbox loop before the next real party.

## What worked

- Full party chain succeeded end-to-end: host signup → admin dashboard/QR → shift code creation → staff sign-in → menu create/edit → guest orders from the new bar → staff serves → guest sees Served → admin history shows the order/items.
- Mobile guest flow is clear: menu categories, sold-out states, cart notes/quantities, and order status cards read well at 390px and 320px; the sticky cart action no longer hides the last menu item.
- Staff queue actions are distinct and easy to scan on phone/tablet; admin order history, shift codes, and settings forms fit narrow screens without horizontal overflow.
- Production health, release meta, and post-deploy live smoke matched the deployed `main` release; server/API error capture and feedback/funnel hooks stayed healthy.

## What broke or slowed us down

- Manual deployment needed a final migration check plus `make deploy` (Worker upload took ~100s); with Actions deploy disabled there is no `deploy-release` artifact, so setting `DEPLOYED_SHA` and re-running live smoke is an easy-to-miss manual step (if Actions deploy is re-enabled later, its artifact takes precedence over `DEPLOYED_SHA`).
- The combined full Playwright e2e suite hit an ordering flake in `staff-walkup-order` under parallel workers (a concurrently created order appeared after the new card); the test passed when rerun alone.
- Manual review of the desktop layout showed most screens were capped to a phone-width column at 1440px; menu manager required very long single-column scrolling.
- Before the latest fixes, the admin dashboard/login text links and menu-manager availability checkbox were below 44px touch targets, and the 320px cart dialog hid "Place order" below the fold.
- The earlier WebKit production audit logged axe-core's CSP-blocked stylesheet as a page console error, adding noise to production failure issues.

## Guest & staff observations

- Guest menu at 1440px still reads comfortably, but the wider two-column layout is a clear improvement over the old centered strip.
- On a 320×568 phone, keeping the cart footer pinned makes the primary action reachable without guessing that the dialog scrolls.
- Staff can move from queue → menu manager without a dead end; host/admin links from login back to the guest menu were added during this cycle.
- A live staff member would still benefit from a short cue that the confirmation banner clears when another device serves/cancels the order.

## Follow-up ideas

- Keep the manual-deploy checklist visible: confirm migrations, capture release SHA, verify `/api/health` + Pages meta, refresh the `DEPLOYED_SHA` fallback (deploy workflows are currently disabled; a future Actions `deploy-release` artifact would take precedence), and run live smoke.
- Track the parallel-suite walk-up ordering flake and make the walk-up test match by guest name rather than DOM-last position.
- Exercise the real-party debrief after the next live event; collect at least one observation from a guest and one from a bartender.
- Consider a lightweight production runbook card for hosts (QR link, creating a shift code, opening the guest menu).

## Private notes (never exported)

- No guest names, order notes, tokens, or personal data were recorded in this rehearsal.
