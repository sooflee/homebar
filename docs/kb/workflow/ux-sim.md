# UX persona simulation (agents acting as users)

**Status:** Current

Agents act as different kinds of users in headless Chromium, record what they experience,
and turn the evidence into a few backlog items for human triage — feeding the same
"Do we need this feature?" Backlog panel as the Idea Scout.

## Components

| Piece | Path | Role |
|---|---|---|
| Persona config | `frontend/playwright.personas.config.ts` | Runs `frontend/personas/` with the usual seeded backend (`scripts/e2e-backend.sh`) + Vite on :4173; workers=1 |
| Persona journeys | `frontend/personas/journeys.spec.ts`, `frontend/personas/helpers.ts` | Nine personas act as users, recording steps/observations/DOM digests/console errors and screenshots into `UX_ARTIFACT_DIR` (`persona-<name>.json` + PNGs). Journeys never fail on findings. |
| UX critic prompt | `.github/agent/ux-critic-prompt.md` | Read-only LLM reads the persona transcripts + `GOALS.md` + graph + existing issues; must cite artifact evidence, avoid already-tracked feature wishes, and return strict JSON (`summary`, `personas[].impression`, `findings[]`) |
| Simulation script | `.github/scripts/ux-sim.sh` | Runs `npm run personas` with `UX_ARTIFACT_DIR`, runs the critic (one repair retry), validates/dedupes findings, opens issues labeled `idea`, `lane:<bug|feature|test>`, **`source:ux-sim`**; `DRY_RUN=1`/`--dry-run` prints without creating |
| Workflow | `.github/workflows/ux-sim.yml` | daily 15:00 UTC cron + manual `max_findings` (default 4); uploads the persona artifacts (`ux-sim-artifacts`) for inspection |

## Personas (9 × Chromium + WebKit)

Every persona runs in both **chromium** and **webkit** (iPhone-ish Safari engine); artifacts
are `persona-<name>-<project>.json` + `persona-<name>-<project>-*.png`. Steps include DOM
digests, console/page errors, screenshots and **axe** accessibility summaries
(`@axe-core/playwright`: critical/serious/moderate violations) via `axeSummary(page)`.
Observations are capped at 1,800 characters, but only the digest before the first `|| axe:`
marker is shortened: the full axe summary (including any later sections and multiple axe
verdicts) is always preserved so dense pages cannot truncate accessibility evidence.

The shared helper (`frontend/personas/helpers.ts` + `frontend/personas/consoleErrors.ts`)
wires console-error recording through an axe-aware recorder. Under production's `style-src
'self'` CSP, WebKit reports axe-core's temporary inline `<style>` as `Refused to apply a
stylesheet...style-src directive...`. Only that exact message is dropped while
`axeSummary(page)` is running (including one event-loop turn after `analyze()` resolves, and
across nested/errored scans); all other console errors — including expected guard 401/404
network entries — are still recorded normally, and the same message outside an axe scan is
still captured. Production CSP/security headers are unchanged.

1. **`first-time-guest`** (mobile 390×844) — landing page, enters `demo-bar` in the bar-code
   form to open the menu, adds a drink, opens the cart, then `/b/does-not-exist`.
2. **`regular-guest-desktop`** (1280×800) — deep-links to the menu, inspects headings/copy,
   tabs through the page with the keyboard (first 12 focus stops), checks overflow/title/lang.
3. **`confused-guest`** (mobile) — `/b/Demo-Bar` (case), `/b/demo-bar/` (trailing slash),
   not-found recovery links, `/tables` unknown route.
4. **`guest-ordering`** (mobile) — adds Negroni + Margarita, opens cart, enters name, places
   order, sees "Order placed", opens **My orders** and checks status/total.
5. **`staff-shift-login`** (tablet 768×1024) — `/staff`, wrong code error, then the seeded
   demo code `DEMO-2345-6789` to see where sign-in lands.
6. **`host-admin`** (desktop) — opens `/admin/shift-codes` without a session to see the
   redirect/guard experience.
7. **`host-party-setup`** (desktop) — demo host logs in, checks admin dashboard/QR, creates a
   fresh shift code, and skims bar settings + order history.
8. **`bartender-rush`** (tablet) — signs in with the demo shift code, submits a walk-up order
   from the queue page, and advances it pending → accepted → preparing → ready → served.
9. **`guest-group-order`** (mobile) — orders a three-drink round with a note from the guest
   menu, sees Order placed, and checks My orders.

Add a persona whenever a new shipped surface appears (menu manager, feedback link, etc.) —
journeys live in `frontend/personas/journeys.spec.ts`. The G8 accessibility closure issue
(#55) turns the serious/critical axe findings from these runs into a CI gate.

## Critic rules (anti-busywork)

- Only **shipped UI friction / bugs** the personas actually saw — no re-filing missing
  features already tracked in issues #1–#12 / graph capabilities (cart, ordering, auth, staff
  pages, …).
- Every finding: `title` with lane prefix, `lane`, `severity`, `persona`, `goal_ids`,
  `problem`, `evidence` (artifact file + step/observation), `recommendation`,
  `dedupe_checked`.
- Max `MAX_FINDINGS` (default 4); **zero is fine**. Script drops findings without goal ids or
  evidence and dedupes against open/closed issues (title-token Jaccard ≥ 0.68) and within the
  run.

## Output → triage

Findings become `idea` issues with `source:ux-sim`; they appear in Agent Ops **Backlog — do
we need it?** with the question **"Do we need this feature?"** and buttons:
- **✓ Yes — draft spec** (`groom`) → spec drafted → review → **✓ Approve spec & build**
  (`spec:approved`) → Scheduler builds;
- **✕ Not now** (`idea:declined`, closed as not planned).

Screenshots + transcripts are uploaded as the `ux-sim-artifacts` workflow artifact each run
(issue bodies cite the artifact files/steps). Text-only models review the JSON transcripts;
with Claude vision later the critic can also inspect the PNGs.

## Read-only production persona audit

A separate production-safe sweep reuses the same persona artifact → critic → dedupe →
issue-filing pipeline against the live deployment (no local servers, no production writes).

| Piece | Path | Role |
|---|---|---|
| Production config | `frontend/playwright.production.config.ts` | `testDir: ./production`, workers=1, **no `webServer`**, `baseURL` from `LIVE_BASE_URL` (default `https://homebar-8d5.pages.dev`), Chromium + WebKit |
| Production journeys | `frontend/production/audit.spec.ts` | Three read-only journeys × 2 browsers = 6 tests: `prod-guest-readonly` (landing → demo menu → cart dialog, then My orders via `demo-guest-token`), `prod-staff-readonly` (demo shift code → queue + menu manager views), `prod-signed-out-guards` (`/staff/queue`, `/staff/menu`, `/admin`, unknown bar, unknown route). Writes `persona-prod-*.json` + screenshots to `UX_ARTIFACT_DIR` with DOM digest, failed responses, console errors and axe summaries. |
| Read-only guard | `frontend/production/readOnly.ts` (`classifyRequest`) | Every `**/api/**` request is classified: `GET`/`HEAD`/`OPTIONS` → `allow`; `POST /api/staff/session` → `allow` (session cookie only); `POST /api/bars/funnel-events` + `POST /api/bars/client-errors` → `stub` (local `204`, no analytics/error rows); every other non-safe method/path → `block` (fulfils `403 {"detail":"read-only production audit"}`, records the violation, and fails the journey). |
| Production critic prompt | `.github/agent/prod-critic-prompt.md` | Production version of the UX critic: reads `persona-prod-*.json` + screenshot list, `GOALS.md`, graph, `PRD.md` and existing issues; must cite route/status, console/network error text, axe summary and screenshot/artifact filename. Knows production only seeds `demo-bar` (no local admin login/`history-bar`) and that signed-out guards/401s are expected unless copy/recovery is broken. |
| Shared runner | `.github/scripts/ux-sim.sh` | Parameterized with backwards-compatible defaults (`PLAYWRIGHT_CONFIG`, `UX_PROMPT_SRC`, `SOURCE_LABEL`, `ARTIFACT_NAME`, `EVIDENCE_TITLE`, `RUN_TITLE`, `FOOTER_NOTE`); prod audit invokes `npx playwright test --config "$PLAYWRIGHT_CONFIG"` and labels issues `idea` + `lane:*` + **`source:prod-audit`**. |
| Production workflow | `.github/workflows/prod-audit.yml` | Weekly Mon 16:00 UTC cron, `workflow_run` after a successful **Deploy**, and manual dispatch (`max_findings`, default 4); ensures the `source:prod-audit` label exists; opens at most `MAX_FINDINGS` deduped `idea` issues assigned to `ISSUE_ASSIGNEE`; uploads `prod-audit-artifacts`. |
| Classifier tests | `frontend/src/test/prodReadOnly.test.ts` | Vitest coverage of allow/stub/block branches (safe reads, staff session, beacons, and all mutating guest/staff/admin/auth/delete paths). |

Read-only guarantee: the audit never creates orders, edits menu items, creates/revokes shift
codes, or changes bar settings on production; analytics and error beacons are stubbed
locally, and the guard fails the test if any blocked mutation is attempted. Production finds
appear in Agent Ops **Backlog — do we need it?** like UX-sim findings.

## Why personas don't open PRs directly

They produce evidence → backlog ideas → human says yes → auto-groom spec → human approves
spec → Builder → Reviewer → Alignment → PR. This keeps every code change goal-aligned and
prevents slop from plausible-sounding user feedback.

Findings must include confidence, route, viewport, reproduction steps, goal ids, evidence, and dedupe check; generators stop filing at the shared backlog cap (`backlog_max_pending`, default 15).
