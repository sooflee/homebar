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

## Why personas don't open PRs directly

They produce evidence → backlog ideas → human says yes → auto-groom spec → human approves
spec → Builder → Reviewer → Alignment → PR. This keeps every code change goal-aligned and
prevents slop from plausible-sounding user feedback.
