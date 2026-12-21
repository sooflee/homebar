# 0011 — UX persona simulation agents (act as users → evidence → backlog ideas)

**Status:** Accepted (2026-12-21)

## Context

The owner wants agents that visit the frontend as different users, look for issues and
recommendations, and feed new ideas/PRs; and wants Scout/UX items to show in the local
frontend ("Agent Ops") as backlog items asking the user whether the feature is needed.
Idea Scout alone reads code/docs; it cannot see real first-use friction.

## Decision

1. **Persona journeys in Playwright** (`frontend/playwright.personas.config.ts`,
   `frontend/personas/journeys.spec.ts`, `helpers.ts`): three personas (first-time guest
   mobile, regular guest desktop + keyboard tab walk, confused guest with typos/dead ends)
   drive the seeded app, write transcripts (`persona-*.json`: steps, observations, DOM
   digests, console/page errors, timings) and screenshots to `UX_ARTIFACT_DIR`. Journeys
   record, they do not assert/fail on findings. `npm run personas` in `frontend/`.
2. **Read-only UX critic** (`.github/agent/ux-critic-prompt.md` → `.github/scripts/ux-sim.sh`):
   reads every artifact + `GOALS.md` + graph + open/closed issues; outputs strict JSON
   (`summary`, `personas[].impression`, `findings[]` with lane/severity/persona/goal_ids/
   problem/evidence/recommendation/dedupe). Only shipped-UI friction/bugs — already-tracked
   features (cart/ordering/auth/staff/…) are out of scope. Max `MAX_FINDINGS` (3); zero is
   fine. Script validates (repair retry), filters, dedupes (title tokens), opens issues
   labeled `idea`, `lane:*`, **`source:ux-sim`**.
3. **Workflow** `ux-sim.yml`: Tue/Thu/Sat 15:00 UTC + manual `max_findings`; installs
   Playwright Chromium, runs persona suite + critic, uploads `ux-sim-artifacts`.
4. **Agent Ops Backlog triage panel** (dashboard `tools/dashboard/`): new "Backlog — do we
   need it?" card lists `spec:ready-for-review` (not approved) issues and raw `idea` issues
   (Scout/UX-sim/human) with the question **"Do we need this feature?"**, spec problem excerpt
   + goal chips + source badge + age, and validated actions via `POST /api/action`:
   - spec stage: ✓ Approve spec & build (`spec:approved`), ↻ Regenerate (`groom`), ✕ Not now
     (`idea:declined` + comment + close as not planned);
   - idea stage: ✓ Yes — draft spec (`groom`), ✕ Not now.
   Mutations are limited to those label/close operations on open issues (issue number +
   action allowlist, `gh` argv arrays, no shell).
5. **Rename**: the dashboard is branded **Agent Ops** (title, header, logs, KB heading).

## Alternatives considered

- Letting persona agents open code PRs directly — rejected: bypasses goals/groom/approval and
  invites busywork.
- Testing against the live Pages deployment — deferred: the seeded local app equals the
  deployed build and needs no production data; once more features ship and D1 has a demo bar,
  a live-mode base URL can be added.
- Vision-based screenshot critique now — text DOM transcripts + console/step evidence work
  with DeepSeek; screenshots are collected for Claude vision later.

## Consequences

- New backlog items arrive from two read-only sources (Idea Scout, UX sim) and are decided in
  Agent Ops with one click; decisions flow through the same gates (groom → `spec:ready-for-
  review` → human `spec:approved` → build → review → alignment → merge).
- Persona suite adds ~6s locally / under a minute in CI; the critic is one LLM call per run.
- Journeys cover currently shipped surfaces; new pages need new personas to stay useful.
- Dashboard is no longer strictly read-only: three validated action types exist; still binds
  127.0.0.1.
