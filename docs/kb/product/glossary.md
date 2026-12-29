# Glossary

| Term | Meaning |
|---|---|
| **Bar** | Restaurant-first tenant venue; owns a menu, orders, tables, staff shift codes, and one admin. Identified publicly by `slug`. Internal schema/API/env names still use `bars`/`bar_id`, `/b/{slug}`, and `HOMEBAR_LOCAL_DB` for compatibility. |
| **Restaurant-first** | Product direction: Opentap opens the door to a restaurant with table QR ordering while retaining existing bar/walk-up ordering and payment capability. |
| **Slug** | URL-safe unique venue identifier used in `/b/{slug}` (e.g. `demo-bar`). Reserved words blocked. |
| **Table** | A venue's dining table (`tables` row, unique label per venue, `session_epoch` visit counter). Orders may be table-scoped (`orders.table_id`) or legacy/walk-up (`NULL`); staff close/clear advances `session_epoch` with `table_session_events`. |
| **Table QR token** | Opaque per-table `qr_token` resolving `/t/{qr_token}` to that venue's menu and table-scoped ordering; rotatable/deactivatable, never exposes admin/guest secrets. |
| **Guest token** | Client-generated UUID kept in the guest's `localStorage`, sent with order requests to prove ownership of an order. |
| **Admin / host** | The bar owner; logs in with email + password, manages bar settings, staff codes, menu, history. |
| **Shift code** | Short code created by an admin for a bartender/server shift; stored hashed, shown once, revocable/expirable. Entering it creates a staff session. |
| **Staff session** | Signed cookie carrying `bar_id`, `role`, `shift_code_id`; grants queue + menu access for that bar. |
| **Order statuses** | `pending`, `accepted`, `preparing`, `ready`, `served`, `cancelled` (first two to five are forward-only; cancel only before `served`). |
| **Payment status** | `not_required` (current, payments off), `unpaid`, `paid`, `comped`, `void`. |
| **Order event** | Audit row in `order_events` for each status transition. |
| **`payment_status`** | See Payment status. Money is always integer cents (`price_cents`, `total_cents`). |
| **Idea issue** | Rough GitHub issue labeled `idea` — the entry point of the spec pipeline. |
| **Groom** | Label / workflow (`groom.yml`) that runs the spec agent to draft a spec comment. |
| **Spec** | Agent-drafted, human-reviewed implementation contract posted as an issue comment (`<!-- homebar-agent:spec -->`); the issue is the source of truth. |
| **`spec:ready-for-review` / `spec:approved`** | Labels: draft awaiting human review; approved and eligible for the build workflow. |
| **Lane** | Work category label: `lane:bug`, `lane:test`, `lane:docs`, `lane:deps`, `lane:feature`, `lane:refactor`. |
| **Risk tier** | `risk:low`, `risk:med`, `risk:high` — set from the spec header; drives merge-gate auto-merge eligibility (`low` always, `med` only when ≤300 lines and no protected paths, `high` human-only). |
| **Repro gate** | Harness step proving the PR's primary tests fail on `origin/main` (with only test files overlaid) and pass on the branch. |
| **Demo bar** | Seeded local bar (`demo-bar`, "The Home Bar") from `scripts/seed_demo.py` used by Playwright tests and screenshots. |
| **`SHOT_DIR`** | Env var pointing to where Playwright's `screenshot()` helper writes PNGs during the build workflow (`/tmp/ui-shots`). |
| **`pr-assets` branch** | Orphan branch holding PR screenshots under `issue-<N>/<file>.png` (uploaded by the build harness, never merged to main). |
| **Agent runner** | `.github/scripts/agent-run.sh` — interchangeable adapter for `deepseek` (default), `claude`, `opencode`, and `codex`, with per-role repo variables/overrides (decision 0013). |
| **Build workflow** | `.github/workflows/build.yml` — implements an approved spec and opens a PR. |
| **KB** | This knowledge base under `docs/kb/`. |
| **Goal** | A numbered objective `G1`–`G9` in `docs/GOALS.md` (human-owned), with success signals and tracked issues. |
| **Knowledge graph** | `docs/kb/graph.json` — typed nodes (`goal:*`, `cap:*`, `issue:*`, `comp:*`, `decision:*`, `constraint:*`) and edges linking goals to capabilities/issues/components/decisions. Validated by `scripts/check_graph.py`. |
| **Goal alignment check** | Agent review of every PR against `docs/GOALS.md` + the graph; outputs `aligned`/`needs_goal_confirmation`/`off_goal`, sets labels and a PR comment. |
| **`goal:aligned`** | Label added when the alignment check judges the PR on goal. |
| **`needs-goal-confirmation`** | Label + failing check meaning a human must answer the goal question before merge. |
| **Human question** | The single precise question written by the alignment agent asking a human to confirm/define the goal. |
| **Scheduler** | `.github/scripts/scheduler.py` + `Scheduler` workflow — the only dispatcher of builds; enforces WIP limit, conflict locks, hot paths, priority. |
| **WIP limit** | Max concurrent builds (`agent:running` + `agent:queued`), currently 8 (`docs/kb/concurrency.json`; raised from 3 → 5 → 8 for throughput). |
| **Hot / serialized path** | File in `serialize_paths` (`src/main.py`, `App.tsx`, `pyproject.toml`, `.github/`, …). A build conflicts only with an open PR or in-flight/planned build touching the same hot path or a coupled file in `hot_path_groups`; unrelated hot paths can run in parallel. |
| **`blocked:conflict`** | Scheduler label: this spec is waiting because its predicted paths overlap an open PR or another build. |
| **`agent:queued`** | Scheduler dispatched the build; runner has not started it yet. |
| **`priority:p0` / `priority:p1`** | Optional scheduling priority labels (p0 before p1 before default, then issue number). |
| **Router slot** | Domain router module (`src/routes_auth.py`, `routes_public.py`, `routes_staff.py`, `routes_admin.py`) registered once in `src/main.py`; features add endpoints there. |
| **Page module** | `frontend/src/pages/<Name>Page.tsx` exporting `path` + default component; auto-registered by `import.meta.glob` in `routes.tsx`. |
| **Fresh reviewer** | Read-only agent with no builder chat history that reviews a PR for bugs, security, missing tests, unnecessary code, and spec fidelity; outputs strict JSON + inline PR review comments. |
| **`agent:reviewed`** | Label: fresh reviewer verdict `clean` (no must_fix findings). |
| **`needs-revision`** | Label: reviewer found `must_fix` issues; the build workflow runs a revision round, or a human must act if rounds are exhausted. |
| **Revision round** | Write-mode agent pass that fixes/answers reviewer findings, re-runs checks/repro gate/e2e, and updates the PR before re-review (max 2 rounds). |
| **Reuse-first ladder** | Ponytail rule before writing code: need it? → already in codebase? → stdlib? → native platform? → installed dependency? → one line? → minimum + small test. Never cut validation/security/a11y. |
| **must_fix / should_fix / nit** | Reviewer finding severities: only `must_fix` blocks the PR. |
| **Idea Scout** | Scheduled read-only agent (`idea-scout.yml`) that reads goals/graph/backlog/inbox/code and opens a few evidence-backed ideas for human triage; never writes code. |
| **`source:scout`** | Label on idea issues opened by the Idea Scout. |
| **`docs/inbox/`** | Folder of human notes the Idea Scout reads on each run. |
| **Auto-groom** | Scheduler behavior: a `spec:approved` issue without a spec comment auto-dispatches Groom spec (bounded by `groom_wip_limit`), then gets built once the spec posts; raw ideas are pre-groomed into `spec:ready-for-review` while the review buffer is low. |
| **`agent:grooming`** | Label: Groom spec has been dispatched and the spec comment is being drafted (removed on completion or failure). |
| **`needs-spec`** | Label: approved issue waiting for a free auto-groom slot (no spec comment yet). |
| **`blocked:dependency`** | Label: scheduler holds an issue until its `depends_on` issues in the graph are closed. |
| **UX simulation** | Persona journeys in `frontend/personas/` run in headless Chromium, recorded to `UX_ARTIFACT_DIR`, reviewed by the read-only UX critic into `idea`+`source:ux-sim` findings. |
| **`source:ux-sim`** | Label on issues opened by the UX simulation critic. |
| **`idea:declined`** | Label added when a backlog idea is declined ("Not now") via Agent Ops; issue is closed as not planned. |
| **Agent Ops** | The local operations dashboard at http://127.0.0.1:4310 (`make dashboard`, `tools/dashboard/`) — agents now, pipeline, PRs/gates, Backlog yes/no decisions, build steps, goals. |
| **Fixer agent** | Write-mode agent (`fix-prompt.md`) that repairs failing checks only: build-phase (`verify-with-fix.sh`, ≤2 attempts) and open-PR CI/Review failures (`fix-checks.sh` via `fix.yml`, ≤2 attempts/PR). Never weakens tests or touches goals; labels `agent:needs-human` when it gives up. |
| **Auto-fix attempt** | Marker comment `<!-- homebar-agent:fix -->` posted by the PR fixer with summary + result; two attempts per PR cap before the fixer stops and flags `agent:needs-human`. |
