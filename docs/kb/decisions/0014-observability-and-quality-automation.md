# 0014 — Party-proof quality: live smoke, production demo bar, WebKit+axe personas, CodeQL/Dependabot/coverage/flake, G8 goals

**Status:** Accepted (2026-12-21)

## Context

The owner asked how else to improve the workflow and whether agents test the website. Before
this: agents tested the seeded local app only (e2e + 3 text-critic personas); nothing hit
production, accessibility/browser coverage was thin, and there were no dependency/security/
coverage/flake gates. Goals were also out of date (Phase 1 mostly shipped) and needed
revisiting to generate new work.

## Decision

1. **Production demo bar + live smoke.** `scripts/seed_demo.py` can emit idempotent SQL
   (`--emit-sql`); `scripts/seed_demo_d1.sh` seeds `demo-bar` (menu, orders, demo shift code
   `DEMO-2345-6789`) into remote D1. `Worker SESSION_SECRET` was set so auth works live.
   `.github/workflows/live-smoke.yml` runs read-only Playwright checks
   (`frontend/live/smoke.spec.ts`, config `playwright.live.config.ts`, `npm run test:live`)
   against `https://homebar-8d5.pages.dev` every 2h, after Deploy success, or manually; on
   failure it opens/comments a deduped bug issue labeled `source:live-smoke`.
2. **Personas v2.** `frontend/personas/` now runs **6 personas × Chromium + WebKit**:
   first-time-guest, regular-guest-desktop, confused-guest, guest-ordering (cart → place
   order → My orders), staff-shift-login (wrong code error + real demo shift code), host-admin
   (deep link `/admin/shift-codes` without session). Artifacts are
   `persona-<name>-<project>.json` + screenshots; steps include **axe**
   (`@axe-core/playwright`) summaries of critical/serious/moderate violations plus DOM
   digests/console errors. `ux-sim.yml` installs Chromium + WebKit; critic prompt updated.
3. **Quality automation.** `.github/dependabot.yml` (actions/pip/npm weekly, grouped,
   lane:deps/risk:low); backend CI runs `pytest --cov=src --cov-fail-under=85` (measured 92%
   at adoption); `.github/workflows/flake-check.yml` runs the e2e suite twice nightly with
   `--retries=0` and opens a deduped `source:flake-check` bug issue on failure.
   **CodeQL note:** a CodeQL workflow was added and run, but its SARIF upload fails with
   "Code scanning is not enabled for this repository" — GitHub Code Security (Advanced
   Security) is not available on this private repo under GitHub Free, and the API cannot
   enable it. It was replaced by `.github/workflows/security.yml`: Bandit high-severity gate
   for `src/` + `npm audit --omit=dev --audit-level=high` for the frontend (both free).
4. **Goals revisited (`docs/GOALS.md`, `docs/kb/graph.json`).** Phase 1 marked wrapping up
   (shipped: G1 core, G2 staff auth/queue/admin codes, G3 host control incl. bar settings,
   G1 landing entry, G6 workflow, G7 tests/docs); added **G8 — Party-proof reliability &
   observability** with new capability nodes for error monitoring, analytics/funnel,
   in-app feedback channel, performance budgets (plus live smoke/golden path done). These
   new goal gaps are what Idea Scout / UX sim now generate issues from.

## Consequences

- Production regressions are caught within 2h (or after deploys) and become deduped bug
  issues; live smoke is read-only and safe.
- UX simulations cover guest ordering, staff login, and admin deep links on Safari-like
  WebKit, with automated a11y evidence.
- Coverage gate may need a small bump when new large modules land; raise gradually.
- CodeQL needs the repo's Code Security feature; Dependabot PRs will arrive weekly and go
  through normal gates (deps lane).
- New G8 capabilities have no issues yet by design — backlog generation is agent/human
  driven from the updated goals.
