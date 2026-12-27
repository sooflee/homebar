# Task-based user simulation (LLM personas pursuing concrete tasks)

**Status:** Current

Sibling of the fixed [UX persona simulation](ux-sim.md): instead of replaying scripted
journeys, a read-only LLM planner proposes 3-5 concrete user tasks (host sets up a party,
guest orders, staff serves, admin edits the menu), a Playwright runner executes the tasks
against the **local seeded demo bar**, and a read-only critic turns the evidence into deduped
backlog issues for human triage.

## Components

| Piece | Path | Role |
|---|---|---|
| Prompt | `.github/agent/user-sim-prompt.md` | Two marked phases (`phase:propose` / `phase:critic`): planner proposes bounded scenarios + allowed action DSL; critic turns artifacts into evidence-backed findings with reproduction steps |
| Simulation script | `.github/scripts/user-sim.sh` | Runs the planner via `agent-run.sh` `AGENT_MODE=read` (repair retry on invalid JSON), executes scenarios via Playwright against `scripts/e2e-backend.sh` + Vite on :4173, then runs the read-only critic, validates/dedupes findings and opens `idea` + `lane:*` + **`source:user-sim`** issues; `--dry-run` prints without creating |
| Workflow | `.github/workflows/user-sim.yml` | Daily 17:00 UTC cron + manual `max_scenarios` (default 4, max 5) / `max_findings` (default 4); installs deps + Chromium, ensures the `source:user-sim` label, uploads `user-sim-artifacts` |
| Tests | `tests/test_user_sim.py` | Prompt/workflow safety checks, scenario/findings JSON validation and bounds, embedded Playwright runner + read-only guard behavior (fake Playwright module), dedupe, and closed-loop issue filing with fake agent/runner/`gh` |

## Flow

1. **Propose** — the planner reads `docs/GOALS.md`, `docs/kb/graph.json`, `docs/PRD.md`,
   `scripts/seed_demo.py` and shipped pages, then returns strict JSON with 3-5 scenarios
   covering **host**, **guest**, **staff**, and **admin**, each with a goal, constraints, a
   viewport and 1-12 steps in a small allowlisted DSL (`goto`, `click`, `fill`, `press`,
   `expect_text`, `expect_role`, `wait`, `screenshot`). `goto` is restricted to single-slash
   relative paths (rejecting `//`, backslashes, and any whitespace/control characters so
   tab/newline URL stripping cannot redirect off-origin); scenario ids are sanitized to
   `[a-zA-Z0-9_-]` and capped at 48 chars for artifact filenames; scenarios are capped by
   `MAX_SCENARIOS` (5), and invalid personas/steps are dropped.
2. **Run** — a `node` Playwright runner (embedded in `user-sim.sh`, using the frontend's
   installed `playwright` package) starts Vite once and a freshly seeded backend
   (`scripts/e2e-backend.sh`) per scenario, runs each scenario in Chromium, and writes
   `scenario-<id>.json` artifacts to `USER_SIM_ARTIFACT_DIR` with per-step DOM digests
   (headings/buttons/links/text/overflow), console errors, page errors, failed network
   requests, any blocked mutation attempts, and screenshots. Browser-aborted requests
   (`net::ERR_ABORTED`, e.g. React StrictMode effect cleanup) are ignored, while HTTP
   `>= 400` responses and other failed requests are still recorded. Restarting the backend per
   scenario keeps mutating tasks (orders, shift codes, menu/settings edits) from leaking
   into later scenarios. Scenario steps record errors instead of aborting the run.
   `expect_text` matches only visible elements (ignoring hidden elements such as closed
   `<select>` options), while still requiring the text to become visible within 4s.
3. **Critic** — the read-only critic reads every artifact plus goals/graph/PRD and existing
   issues, and returns strict JSON with `summary`, per-scenario outcomes, and at most
   `MAX_FINDINGS` findings. Each finding needs `title` (lane prefix), `lane`
   (`bug|feature|test`), `severity` (`high|med|low`), `goal_ids`, `problem`,
   `reproduction_steps`, `evidence`, `recommendation`, and `dedupe_checked`. Zero findings is
   valid.
4. **File** — findings are validated, deduped against open/closed issues (title-token
   Jaccard ≥ 0.68) and within the run, and opened as `idea` issues labeled
   `lane:<lane>` + `source:user-sim`, assigned to `ISSUE_ASSIGNEE`, with reproduction steps,
   severity, goal ids, evidence, recommendation, persona/scenario, and artifact references.

## Read-only production guard

The workflow runs only against the local seeded demo bar (`USER_SIM_BASE_URL` defaults to
`http://127.0.0.1:4173`), so local mutations hit the throwaway `/tmp/homebar-e2e.db`. If the
runner is ever pointed at a non-local origin, it installs a `**/api/**` route guard: only
`GET`/`HEAD`/`OPTIONS` pass through and any mutating request is blocked with `403` and
recorded in `readOnlyViolations` (the scenario artifact). Both LLM phases run through
`agent-run.sh` with `AGENT_MODE=read`; neither can write code or open PRs. Findings feed the
same Agent Ops **Backlog — do we need it?** triage flow as UX-sim and Idea Scout ideas.

## Why not merge with UX-sim?

`ux-sim.yml` replays fixed journeys for broad surface coverage (Chromium + WebKit, axe).
`user-sim.yml` explores *task completion* — a planner chooses realistic goals and a runner
records where the task breaks, complementing scripted coverage without touching production.

Findings require confidence, reproduction steps, goal ids, evidence, and dedupe check; filing stops at the shared backlog cap (`backlog_max_pending`, default 15).
