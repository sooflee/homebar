# Opentap knowledge base

Start here when you need to understand how Opentap is built, operated, or shipped — whether
you are a human or a coding agent. This folder is the organized map; the canonical documents
it points to stay where they are.

## Map

| Area | Entry | What it covers |
|---|---|---|
| Goals | [`docs/GOALS.md`](../GOALS.md) + [goals-and-graph.md](goals-and-graph.md) | Human-owned goals (G1–G9), phases, Phase 2 definition of done, non-goals; how the knowledge graph connects them |
| Goals | [graph.json](graph.json) | Machine-readable knowledge graph (nodes/edges) validated by `scripts/check_graph.py` |
| Product | [product/overview.md](product/overview.md) | What Opentap is, roles, core flows, current Phase 3 payment status |
| Product | [product/glossary.md](product/glossary.md) | Shared terms (bar, slug, guest token, shift code, spec, lane, repro gate, …) |
| Architecture | [architecture/system-overview.md](architecture/system-overview.md) | Pages → Functions → Worker → D1 topology, repo layout |
| Architecture | [architecture/data-model.md](architecture/data-model.md) | Tables, conventions, migrations |
| Architecture | [architecture/auth-model.md](architecture/auth-model.md) | Auth model: admin + staff sessions and guest tokens implemented; payment provider seam |
| Workflow | [workflow/spec-pipeline.md](workflow/spec-pipeline.md) | Idea → groom → spec review → `spec:approved` |
| Workflow | [workflow/build-pipeline.md](workflow/build-pipeline.md) | Build workflow: agent → checks → repro gate → PR |
| Workflow | [workflow/parallel-development.md](workflow/parallel-development.md) | Parallel-safe structure, scheduler, WIP limit, conflict locks, hot paths, priorities |
| Workflow | [workflow/ui-validation.md](workflow/ui-validation.md) | Playwright user validation, demo seed, screenshot publishing |
| Workflow | [workflow/goal-alignment.md](workflow/goal-alignment.md) | Goal alignment gate: every PR vs goals + graph; human confirmation when off-goal |
| Workflow | [workflow/review-loop.md](workflow/review-loop.md) | Fresh reviewer (inline PR review) + up to 2 revision rounds; reuse-first ladder; labels |
| Workflow | [workflow/idea-scout.md](workflow/idea-scout.md) | Idea Scout agent: scheduled read-only idea generation + systematic signals (`scripts/idea_signals.py`) → `idea` + `source:scout` issues for triage (`docs/inbox/`) |
| Workflow | [workflow/party-debrief.md](workflow/party-debrief.md) | Post-party debrief template + `scripts/debrief_to_inbox.py` converter → dated `docs/inbox/` note for Idea Scout; privacy rules, dedupe marker, HUMAN ritual |
| Workflow | [workflow/auto-groom.md](workflow/auto-groom.md) | Auto-groom: `spec:approved` without spec → Groom spec auto-dispatched; approval cleared so spec returns for human review; `depends_on` dependency gate |
| Workflow | [workflow/ux-sim.md](workflow/ux-sim.md) | UX persona simulation: 9 personas act as users in Chromium + WebKit → read-only critic → `idea`+`source:ux-sim` findings → Agent Ops Backlog yes/no; plus the read-only production persona audit (`frontend/production/`, `source:prod-audit`, `prod-audit-artifacts`) |
| Workflow | [workflow/user-sim.md](workflow/user-sim.md) | Task-based user simulation: read-only planner proposes 3-5 host/guest/staff/admin tasks → Playwright runner against the local seeded demo bar → read-only critic → deduped `idea`+`source:user-sim` issues with repro steps/evidence; non-local targets are read-only guarded |
| Workflow | [workflow/fixer-agent.md](workflow/fixer-agent.md) | Fixer agent: bounded auto-repair of build-phase and PR check failures (CI/Review), max 2 attempts → `agent:needs-human` |
| Workflow | [workflow/conflict-repair.md](workflow/conflict-repair.md) | Conflict repair: auto-merge `main` into conflicting PR branches + agent resolves conflict markers, verifies, pushes; capped, flags `agent:needs-human` |
| Workflow | [workflow/ops-metrics.md](workflow/ops-metrics.md) | Daily control-plane telemetry: 24h/7d failure rate + month-to-date Actions minutes, deduped `[ops] Workflow health digest` issue, stale `agent:needs-human` alerts, and the `ops:freeze` budget guard that pauses the Scheduler |
| Workflow | [workflow/agent-recovery.md](workflow/agent-recovery.md) | Agent recovery: auto-clear stale `agent:needs-human` labels when a PR is green, reviewed and aligned; deduped recovery comment; blocked states keep the label |
| Workflow | [workflow/error-monitor.md](workflow/error-monitor.md) | Error capture → retention-pruned D1 tables → bearer-protected digest → deduped `source:error-monitor` issues; release metadata + stale-deploy live-smoke check |
| Workflow | [workflow/security-audit.md](workflow/security-audit.md) | Security audit agent: weekly read-only code/CI/security review → private draft advisories for exploitable findings, public `security` + `source:security-audit` hardening issues; deterministic Bandit/npm-audit scans |
| Workflow | [workflow/red-team.md](workflow/red-team.md) | Scoped red-team adversarial testing: bounded local-loopback probes across 8 personas, rules of engagement + kill switch, sanitized count-only summary artifact, deduped private draft security advisories (never public exploit details) |
| Workflow | [decisions/0013-multi-harness-per-role-agents.md](decisions/0013-multi-harness-per-role-agents.md) | Agent harnesses (Claude Code/DeepSeek, Claude, OpenCode, Codex) + per-role repo variables (`AGENT_BUILD`, `AGENT_REVIEW`, …) |
| Workflow | [decisions/0014-observability-and-quality-automation.md](decisions/0014-observability-and-quality-automation.md) | Live smoke on production + demo bar in D1, 6 personas × Chromium/WebKit + axe, Dependabot/CodeQL/coverage/flake, G8 goals |
| Workflow | [decisions/0015-merge-gate-pm-metrics.md](decisions/0015-merge-gate-pm-metrics.md) | Merge gate low-risk auto-merge (Free-plan workaround), golden-path e2e, PM plan + metrics panels |
| Workflow | [decisions/0016-throughput-levers.md](decisions/0016-throughput-levers.md) | Throughput: WIP 8 / groom 3 / buffer 5, per-hot-path+group conflicts, Playwright cache, lighter review/alignment models, daily Scout/UX |
| Workflow | [decisions/0017-phase-1-exit-review.md](decisions/0017-phase-1-exit-review.md) | Phase 1 exit review (G1/G3 shipped; G2/G5 carry-over #7/#12) + full party-rehearsal golden path; superseded by decision 0023 |
| Workflow | [decisions/0023-phase-1-closure.md](decisions/0023-phase-1-closure.md) | Phase 1 closure and G8 feature completion (all G8 features shipped; operational confirmation remains) |
| Workflow | [decisions/0024-phase-2-exit-review.md](decisions/0024-phase-2-exit-review.md) | Phase 2 exit review (G8 DoD verified, Phase 2 complete; Phase 3 guest payments next) |
| Decisions | [decisions/0025-phase-3-payments-design.md](decisions/0025-phase-3-payments-design.md) | Accepted Phase 3 guest payments design: hosted Stripe Checkout, additive `payment_sessions`/`payment_webhook_events`/`payment_review_events`/`price_reentry_events` on the shipped #281 `payments`/`payment_events` ledger, webhooks, comp/void, stub provider seam, human rollout gate (issue #280) |
| Decisions | [decisions/0026-phase-3-restaurant-table-ordering-exit-review.md](decisions/0026-phase-3-restaurant-table-ordering-exit-review.md) | Phase 3 restaurant table QR ordering exit review: G9 complete; slices #348–#356 and launch extras #405–#407 shipped; guest payments remain gated off |
| Workflow | [decisions/0018-systematic-idea-generation.md](decisions/0018-systematic-idea-generation.md) | G8 gap issues #52–#56, deterministic Scout signals, security failure issues, 3 dogfood personas, triage discipline |
| Workflow | [decisions/0019-auto-conflict-repair.md](decisions/0019-auto-conflict-repair.md) | Conflict repair workflow: auto-merge main + agent conflict resolution on open PR branches, bounded, verifies before push |
| Workflow | [decisions/0020-error-monitor-security-audit-release.md](decisions/0020-error-monitor-security-audit-release.md) | Error monitor + retention, release stamping/stale-deploy detection, Security audit agent, production deploy |
| Workflow | [decisions/0021-pinned-actions-cli-installers-and-wrangler.md](decisions/0021-pinned-actions-cli-installers-and-wrangler.md) | SHA-pinned workflow actions, exact pinned agent CLI installs (OpenCode release artifact + checksum), local pinned wrangler, step-scoped privileged tokens |
| Workflow | [decisions/0022-backlog-quality-and-private-advisories.md](decisions/0022-backlog-quality-and-private-advisories.md) | Shared backlog capacity/quality guard and private draft advisory routing for exploitable security findings |
| Operations | [`HUMAN.md`](../../HUMAN.md) | The human ops manager role: gates you own, daily playbooks, cadence, commands, do/don't |
| Operations | [operations/environments.md](operations/environments.md) | URLs, Cloudflare resources, GitHub secrets/variables, workflows |
| Operations | [operations/performance-budgets.md](operations/performance-budgets.md) | Performance budgets gated in CI: gzip JS/CSS bundle size (250 KB) and LCP (≤2500ms) on landing + guest menu |
| Operations | [operations/funnel-analytics.md](operations/funnel-analytics.md) | Privacy-friendly aggregate guest funnel: event names, `POST /api/bars/funnel-events` contract, privacy guarantees, `scripts/funnel_report.py` |
| Operations | [operations/accessibility.md](operations/accessibility.md) | Accessibility gate: Playwright axe spec failing on critical/serious violations across shipped pages, QR accessible-name pattern, local commands |
| Operations | [operations/phase3-payments-readiness.md](operations/phase3-payments-readiness.md) | Phase 3 guest-payments go-live gates, kill-switch rehearsal, human live-mode approval, and exit-review runbook (#288; G5/G7) |
| Operations | [operations/agent-dashboard.md](operations/agent-dashboard.md) | Local ops dashboard (`make dashboard`, http://127.0.0.1:4310): agents now, pipeline, PRs, gates, tests, goals |
| Operations | [`docs/debriefs/TEMPLATE.md`](../debriefs/TEMPLATE.md) | Post-party debrief template → inbox note via `scripts/debrief_to_inbox.py` ([workflow/party-debrief.md](workflow/party-debrief.md), G8 feedback loop) |
| Decisions | [decisions/](decisions/) | Short decision records (ADR-style) |

Canonical documents (not duplicated here):

- [`HUMAN.md`](../../HUMAN.md) — **the human ops manager role**: human-only gates, daily
  playbooks, goal questions, merges, secrets/budget, cheat sheet, do/don't
- [`docs/GOALS.md`](../GOALS.md) — human-owned goals, phases, non-goals, goal-change process
- [`docs/kb/graph.json`](graph.json) — knowledge graph tying goals ↔ capabilities ↔ issues ↔
  components ↔ decisions ↔ constraints (`make graph-check`)
- [`docs/PRD.md`](../PRD.md) — product requirements, roles, data model, API sketch, backlog
- [`ARCHITECTURE.md`](../../ARCHITECTURE.md) — system design and conventions
- [`AGENTS.md`](../../AGENTS.md) — hard rules for coding agents
- [`docs/RUNBOOK.md`](../RUNBOOK.md) — step-by-step local dev + deployment runbook (issue #13)

## Conventions

- **Status on every entry:** `Current` (matches main), `Planned` (designed, not built),
  `Draft`, or `Superseded`. Check the status before trusting details.
- **One idea per file**, short and linkable. Link to code paths, specs (GitHub issues), and
  canonical docs instead of copying them.
- **Update the KB in the same PR** when behavior, architecture, workflow, or operations change
  (rule 12 in `AGENTS.md`). Prefer editing an existing entry over creating a near-duplicate.
- **Agent prompts** (`.github/agent/*.md`) tell agents to read this index and the relevant
  entries before planning or building.
- **Decision records** live in `decisions/NNNN-kebab-title.md` with Context → Decision →
  Consequences and are never rewritten (add a new one that supersedes an old one).

## Current status snapshot

- Product: live on Cloudflare (Pages + Worker + D1). G1 guest ordering, G2 staff operations
  (including menu management via `/api/staff/menu/*` + `/staff/menu`, issue #7), G3 host
  control, and G5 payment-ready display (#12) are shipped; Phase 1 is complete (decision
  0023). The golden path is the full single-bar party rehearsal on a newly created bar (host
  signup → shift code → staff menu management → guest order → staff serves → guest status →
  admin history) on Chromium and WebKit.
- Phase 3 (in progress): guest payments slices shipped for ledger (#281), stub/provider seam
  (#282/#331), guest checkout (#283), guest payment-status display (#284), webhook helpers
  (#285), staff comp/void actions/extensions (#286/#337), payment e2e + flag-off regression
  (#287), schema (#330), snapshots/acceptance (#332), staff checkout-session (#333), public
  webhook (#334), admin payment reviews API (#335), money mode (#336), price reentry (#338),
  and admin payments UI (#339). Restaurant table QR ordering (G9, #347–#356) and its launch
  extras (#405–#407) are complete (exit review decision 0026). Payments stay off
  (`payments_enabled = 0`, provider env unset) until owner approval.
- Spec pipeline: working with DeepSeek (groom workflow verified on issue #2; specs now carry
  a `Goals:` header from `docs/GOALS.md`).
- Build pipeline: implemented (scheduler → agent → `make check` → repro gate → Playwright
  validation → PR with screenshots → review loop → goal alignment → Merge gate auto-merges
  `risk:low` and small non-protected `risk:med` PRs with `agent:reviewed` + `goal:aligned` +
  all checks green; high/oversized/protected stay human).
- Parallel development: domain router slots (`src/routes_*.py`), auto-routed pages
  (`frontend/src/pages/`), timestamped migrations, and a WIP/conflict/hot-path
  **Scheduler** (`docs/kb/concurrency.json`). Specs run when the scheduler dispatches them.
- UI validation: Playwright e2e + seeded demo bar + `pr-assets` screenshot branch.
- Frontend unit tests: Vitest + Testing Library (`frontend/src/test/`, `npm test` / `make
  web-test`) wired into `make check` and CI's `web` job.
- Goal alignment: every PR checked against `docs/GOALS.md` + `docs/kb/graph.json`;
  `goal:aligned` or `needs-goal-confirmation` (+ human question). See
  [workflow/goal-alignment.md](workflow/goal-alignment.md).
- Review loop: fresh reviewer posts inline PR review + verdict; up to 2 revision rounds in
  the build workflow; `agent:reviewed` or `needs-revision`. Reuse-first ladder (ponytail) in
  `AGENTS.md`. See [workflow/review-loop.md](workflow/review-loop.md).
- Idea Scout: scheduled read-only agent (daily 13:00 UTC + manual) proposes up to 4
  evidence-backed, goal-linked ideas as `idea`+`source:scout` issues; reads `docs/inbox/`;
  never writes code. See [workflow/idea-scout.md](workflow/idea-scout.md).
- Auto-groom: `spec:approved` without a spec auto-dispatches Groom spec (up to 3 at a time,
  `agent:grooming`) and **clears the inherited approval** so the finished spec returns as
  `spec:ready-for-review` for human confirmation; raw `idea` issues are pre-groomed to
  `spec:ready-for-review` while fewer than 5 await review. Dependency gate via
  `depends_on` edges in the graph (`blocked:dependency`). No build ever runs without a spec
  and a human `spec:approved`. See [workflow/auto-groom.md](workflow/auto-groom.md).
- UX simulation: 9 personas run in Chromium + WebKit (`frontend/personas/`), including host
  setup, bartender rush, and guest group order; a read-only critic files up to 4
  evidence-backed findings as `idea`+`source:ux-sim` issues; Agent Ops **Backlog — do we
  need it?** asks "Do we need this feature?" with Yes/Approve/Regenerate/Not now buttons
  (`POST /api/action`). See [workflow/ux-sim.md](workflow/ux-sim.md).
- Task-based user simulation: daily/manual `user-sim.yml` has a read-only planner propose
  3-5 host/guest/staff/admin tasks, runs them via Playwright against the local seeded demo
  bar (DOM/console/network errors + screenshots), and a read-only critic files deduped
  `idea`+`source:user-sim` issues with reproduction steps; non-local targets are guarded
  read-only. See [workflow/user-sim.md](workflow/user-sim.md).
- Production persona audit: read-only guest/staff/signed-out journeys run against
  production in Chromium + WebKit with a request guard that blocks mutations and stubs
  analytics/error beacons (`frontend/production/`, `.github/workflows/prod-audit.yml`,
  `.github/agent/prod-critic-prompt.md`); weekly, post-Deploy and manual runs open up to 4
  deduped `idea`+`source:prod-audit` issues and upload `prod-audit-artifacts`. See
  [workflow/ux-sim.md](workflow/ux-sim.md#read-only-production-persona-audit).
- G8 party-proof reliability: all G8 features are shipped — live smoke, full golden path on
  Chromium + WebKit, WebKit/axe personas, frontend error capture (#43), performance budgets
  (#42, PR #51), privacy-friendly funnel analytics (#52), Worker error logging (#53),
  error→issue pipeline (#54), accessibility closure (#55), post-party debrief loop (#56) and
  feedback link (#41). **Phase 2 is complete** (exit review decision 0024); live-party
  debriefs continue as the post-party ritual (`HUMAN.md` §4H).
- Systematic idea signals: `scripts/idea_signals.py` audits graph capability gaps,
  out-of-scope bullets from closed specs/PRs, TODO/FIXME markers and recent failed runs, and
  is appended to the Idea Scout prompt; security scan failures outside PRs open deduped
  `source:security` issues; `docs/debriefs/TEMPLATE.md` captures real-party feedback.
- Fixer agent: build-phase verification auto-fixes `make check`/repro/e2e failures up to 2
  times; the **Fix checks** workflow repairs red CI or `needs-revision` Review runs on open
  PRs (max 2 attempts per PR, pushes only when local checks pass, then `agent:needs-human`).
  Goal-alignment failures stay human. See [workflow/fixer-agent.md](workflow/fixer-agent.md).
- Error monitor & release safety: `client_errors` / `server_errors` carry the build/Worker
  `release` and are pruned (30d / newest 1000/table); `GET /api/internal/error-digest` feeds
  `error-monitor.yml` → deduped `source:error-monitor` issues; `/api/health.release` + SPA
  `<meta name="homebar-release">` are checked by live smoke against the latest successful Deploy
  `deploy-release` artifact (or `DEPLOYED_SHA` fallback before the first Actions deploy), so
  batched CD can legitimately run behind `main` while drift is still caught.
- Security audit: weekly read-only agent audits auth/isolation/headers/secrets/CI and files
  up to 4 findings: private draft advisories for exploitable/sensitive issues, public `idea` issues labeled `security` + `source:security-audit` for hardening (zero ok, deduped).
- Scoped red team: weekly bounded adversarial workflow (`.github/workflows/red-team.yml`,
  `.github/scripts/red-team.sh`) probes a local seeded demo server only (loopback enforced,
  request/timeout/kill-switch limits, read-only reused servers), covers 8 personas including
  agent-workflow prompt injection, uploads only a sanitized count summary, and files deduped
  **private draft security advisories** instead of public issue details. See
  [workflow/red-team.md](workflow/red-team.md).
- Conflict repair: the **Conflict repair** workflow runs on main pushes, every 4h and
  manually; when an open PR branch conflicts with main, a write-mode agent merges main into
  the branch and resolves conflict markers (keeping both sides), verifies `make check` +
  e2e, and pushes the merge commit; bounded to 2 attempts/PR then `agent:needs-human`. See
  [workflow/conflict-repair.md](workflow/conflict-repair.md).
- Agent recovery: the **Recover stale labels** workflow runs on CI/Review/Alignment/
  Conflict-repair/Fix-checks completion, hourly, and manually; it clears a stale
  `agent:needs-human` label from open PRs that are `MERGEABLE`, `agent:reviewed` +
  `goal:aligned`, and green on all required checks for the current head SHA (plus the
  linked open issue), posting one deduped recovery comment; blocked states keep the label.
  See [workflow/agent-recovery.md](workflow/agent-recovery.md).
