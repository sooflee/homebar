# Environments and resources

**Status:** Current

## Public URLs

| What | URL |
|---|---|
| App (production, share this) | https://homebar-8d5.pages.dev |
| API Worker (upstream behind `/api` proxy) | https://homebar.priceguess.workers.dev |
| API health check | https://homebar-8d5.pages.dev/api/health |
| API docs (FastAPI Swagger) | local dev only: `/api/docs` + `/api/openapi.json` | enabled only when `HOMEBAR_LOCAL_DB` is set; 404 in production |
| Repo | https://github.com/sooflee/opentap (public) |

## Cloudflare resources

| Resource | Name / id | Notes |
|---|---|---|
| Pages project | `homebar` → `homebar-8d5.pages.dev` | static SPA + Functions (`functions/`), direct upload |
| Worker | `homebar` | Python Worker, FastAPI, serves API + its own copy of SPA assets |
| D1 database | `homebar-db` (`4bfdb132-9130-479a-b2e6-997a9e0d1ee2`) | bound as `DB` in `wrangler.jsonc`; migrations in `migrations/` |
| Account id | `55ff8f86d1b1250a0322e302d4e956aa` | `npx wrangler whoami` |

Deploy commands: `make deploy` (build + Worker + Pages), `make deploy-worker`,
`make deploy-pages`, `make db-migrate-remote`. `pywrangler deploy` and `wrangler pages deploy`
use the local wrangler login.

## GitHub Actions

Workflows in `.github/workflows/`:

| Workflow | Trigger | Purpose |
|---|---|---|
| `ci.yml` | non-draft PR (opened/synchronize/reopened/ready_for_review) + push to main | `api` (ruff + pytest), `web` (oxlint + build), `e2e` (Chromium Playwright e2e + performance budgets vs seeded demo), `e2e-webkit` (parallel WebKit golden-path/a11y gate); draft PRs are skipped |
| `groom.yml` | issue labeled `groom` or manual `issue_number` | drafts/updates the spec comment |
| `scheduler.yml` | issue label events, Build spec / Groom spec completion, PR close, 30-min cron, manual | single dispatcher: WIP limit + conflict locks + hot paths + priority → `build.yml`; auto-grooms `spec:approved` issues without a spec and raw ideas (bounded) via `groom.yml` |
| `build.yml` | `workflow_dispatch` by scheduler (or manual `issue_number`) | implements spec, repro gate, Playwright validation, opens a draft PR with screenshots, runs inline review/revision (using `AGENT_REVIEW` harness vars) and goal alignment (`AGENT_ALIGNMENT` vars), then marks the PR ready so standalone CI/Review/Alignment run once on the final head |
| `alignment.yml` | every PR (opened/synchronize/reopened/ready_for_review/edited) or manual `pr_number` | checks PR against `docs/GOALS.md` + `docs/kb/graph.json`; labels `goal:aligned` or `needs-goal-confirmation` with a human question |
| `review.yml` | every non-draft PR (opened/synchronize/reopened/ready_for_review) or manual `pr_number` | fresh reviewer → inline PR review + `agent:reviewed` (clean) or `needs-revision` (must-fix findings, check fails); harness copied from main |
| `idea-scout.yml` | daily 13:00 UTC cron or manual `max_ideas` (default 4) | read-only Idea Scout reads goals/graph/backlog/inbox/code + `scripts/idea_signals.py` signals (capability gaps, out-of-scope harvest, TODO ledger, failed runs) → opens up to N `idea` issues labeled `source:scout`; dedupes; zero ideas is fine |
| `ux-sim.yml` | daily 15:00 UTC cron or manual `max_findings` (default 4) | 9 persona Playwright journeys (Chromium + WebKit) → read-only UX critic → up to N `idea` issues labeled `lane:*` + `source:ux-sim`; uploads `ux-sim-artifacts` |
| `user-sim.yml` | daily 17:00 UTC cron or manual `max_scenarios` (default 4, max 5) / `max_findings` (default 4) | read-only planner proposes 3-5 host/guest/staff/admin tasks → Playwright runner against the local seeded demo bar (DOM/console/network errors + screenshots; non-local targets read-only guarded) → read-only critic → up to N deduped `idea` issues labeled `lane:*` + `source:user-sim` with reproduction steps/evidence; uploads `user-sim-artifacts`; never mutates production |
| `prod-audit.yml` | weekly Mon 16:00 UTC cron, successful Deploy `workflow_run`, or manual `max_findings` (default 4) | read-only production persona audit (`frontend/playwright.production.config.ts`, Chromium + WebKit, no local servers; route guard blocks mutations and stubs analytics/error beacons) → production critic → up to N deduped `idea` issues labeled `lane:*` + `source:prod-audit`; uploads `prod-audit-artifacts`; never writes to production |
| `fix.yml` | `workflow_run` failure of CI or Review (pull_request) or manual `pr_number` (+`force`) | bounded Fixer agent (max 2 attempts/PR): fixes red CI / review must-fix findings, verifies `make check` + e2e, pushes with `AGENT_PUSH_TOKEN`; skips draft PRs unless forced; else comments + labels PR `agent:needs-human`; never auto-fixes Goal alignment |
| `conflict-repair.yml` | push to main, PR events, 4-hourly cron, manual `pr_number` (+`force`, default true) | detects open PRs conflicting with main (`CONFLICTING`/`DIRTY`), merges main into the branch, write-mode agent resolves conflict markers (keeping both sides), verifies `make check` + Playwright e2e, pushes merge commit with PAT; automatic runs force (ignore failed-attempt cap / `agent:needs-human`), so it always retries; cheap detection short-circuits before checkout when no conflicts |
| `error-monitor.yml` | every 6h cron, manual `window_hours`/`threshold` | fetches `GET /api/internal/error-digest` with `ERROR_MONITOR_TOKEN`; opens/updates/reopens deduped `bug` + `lane:bug` + `source:error-monitor` issues per error fingerprint (assigned to `sooflee`, `priority:p1` for server errors/count ≥5), with fingerprint/stats markers |
| `security-audit.yml` | weekly Mon 05:00 UTC cron, manual `max_findings` | read-only Security audit agent reviews code, auth, isolation, headers, secrets and CI; exploitable/sensitive findings (`disclosure: private`) become private draft security advisories (details withheld), public hardening findings become up to N `idea` issues labeled `lane:*`, `security`, `source:security-audit` assigned to `sooflee`; dedupes; never probes production |
| `red-team.yml` | weekly Wed 06:00 UTC cron, manual `max_findings` (default 6) | bounded scoped red-team probes against a **local loopback seeded demo server only** (`http://127.0.0.1:8100`; never production/third-party, default 24 requests, 2-request race cap, kill switch); 8 personas (authz/IDOR, guest token, price/quantity, CSRF/Origin/Host, XSS/CSP, malformed/deep JSON, race/duplicate transitions, agent-workflow prompt injection); uploads only a sanitized count-only `red-team-evidence` summary (7d) and files deduped **private draft security advisories** (`security-events: write`), never public exploit details |
| `live-smoke.yml` | every 2h cron, successful Deploy `workflow_run`, manual | read-only Playwright smoke against https://homebar-8d5.pages.dev (landing, /b/demo-bar from production D1, /staff, signed-out /staff/queue and /staff/menu, /b/demo-bar/orders empty state, 404s, /api/health); shared read-only `/api/**` route guard (`frontend/live/readOnly.ts`, `frontend/live/fixtures.ts`) stubs `funnel-events`/`client-errors` beacons with local 204 and blocks mutations so production funnel counts never include smoke traffic; stdlib-only preflight drift guard (`scripts/check_release_drift.py`) asserts `/api/health.release` + SPA `<meta name="homebar-release">` match the last successful Deploy's recorded `deploy-release` artifact (fallback `DEPLOYED_SHA` variable) — batched CD lets main run ahead between approved deploys; opens/comments a deduped bug issue labeled `source:live-smoke` on failure; ensures labels before filing; supports manual `force_failure=true` dispatch |
| `merge-gate.yml` | CI/Review/Goal-alignment completion, PR label/sync events, manual `pr_number` | tiered auto-merge via `scripts/merge_policy.py`: `risk:low` or small `risk:med` (≤300 changed lines, no protected paths like auth/routes/error-store/menu/db/migrations/`.github`/edge Functions/public headers/deploy/lockfiles/goals) + `goal:aligned` + `agent:reviewed`, no blocking labels, all checks (api, web, e2e, e2e-webkit, review, alignment) green on the current SHA (draft-skipped duplicate check-runs ignored when a real run succeeded; all-skipped still blocks) → squash-merge with PAT; `risk:high`, large med, protected-path med stay human |
| `recover.yml` | CI/Review/Goal-alignment/Conflict-repair/Fix-checks completion, hourly cron (`17 * * * *`), manual | auto-recovers stale `agent:needs-human` labels: open non-draft `MERGEABLE` PRs with `agent:reviewed` + `goal:aligned`, no blocking labels, and green required checks on the current head SHA lose `agent:needs-human` on the PR and linked open issue + get one deduped recovery comment; blocked states keep the label; label mutations use `AGENT_PUSH_TOKEN` when set so unlabeled events trigger Merge gate/Scheduler; concurrency group `recover-stale` keeps one active run and coalesces queued runs (`cancel-in-progress: false`) |
| `flake-check.yml` | daily cron 07:00 UTC, manual `force_failure` | runs e2e suite twice with `--retries=0` and Vitest unit suite twice (`--repeats 2`); opens/comments a deduped bug issue labeled `source:flake-check` on failure; ensures the label with `gh label create source:flake-check --force` before filing and supports manual `force_failure=true` dispatch to verify the failure path |
| `security.yml` | push/PR main, weekly cron, manual | free security scans: Bandit (high severity) on `src/` + `npm audit` (high+, production deps); failures outside PRs open/comment a deduped bug issue labeled `source:security`, ensuring the `source:security` label exists (`gh label create ... --force`) before deduping/filing. CodeQL/Code scanning is unavailable on private Free repos |
| `auto-assign.yml` | trusted-author `issues: [opened, reopened]` | assigns each new/reopened trusted-author issue to `sooflee` (`ISSUE_ASSIGNEE` repo variable fallback); workflow-created issues also pass `--assignee` because `GITHUB_TOKEN` issue events do not trigger workflows. Issue forms also default `assignees: ["sooflee"]`; external issues are not assigned |
| `deploy-candidate.yml` | push to main, daily 07:00 UTC cron, manual | compares production `/api/health.release` with `main`; at a natural stopping point (no open PRs / active agents) after ~`DEPLOY_EVERY_N_PRS` (default 10) pending commits — or forced at `DEPLOY_MAX_PENDING` (default 15) — creates/updates one approval issue labeled `deploy:ready` listing pending commits + target SHA; never deploys |
| `deploy.yml` | `issues` labeled `deploy:approved`, or manual `workflow_dispatch` | verifies the trusted approval issue's recorded target SHA is on `main`, checks out that exact SHA, runs D1 migrations → frontend build (`VITE_RELEASE=target`) → Worker (`RELEASE:<short>`) → Pages, uploads `deploy-release` artifact, closes the issue with the run link; on failure comments and removes `deploy:approved` for retry |
| `ops-metrics.yml` | daily 06:45 UTC cron, manual | computes 24h/7d workflow failure rate + month-to-date Actions minutes via `.github/scripts/workflow_metrics.py`; upserts one deduped `[ops] Workflow health digest` issue (`source:ops-metrics`), flags stale `agent:needs-human` items, and opens/updates the `[ops] Actions budget guard — builds paused` issue (`ops:freeze` + `priority:p0`) at the freeze threshold so `scheduler.py` pauses dispatch; auto-unfreezes below threshold; `--dry-run` performs zero mutations |
| `d1-backup.yml` | daily 03:30 UTC cron, manual | fails fast via `Check backup prerequisites` (`scripts/check_d1_backup_env.py`, checks the three required repo secrets before install/export; logs to `/tmp/d1-backup.log`) → exports production `homebar-db` via `wrangler d1 export --remote` → dry-run restore check with `scripts/verify_d1_backup.py` → encrypts dump with AES-256-CBC/PBKDF2 (`D1_BACKUP_PASSPHRASE` secret, fails closed if unset; repo is public) and deletes plaintext → encrypted artifact `d1-backup-<run_id>` with 14-day retention; ensures `source:d1-backup` label and opens/comments a deduped failure issue; never commits or prints the dump |

Repo secrets / variables:

| Name | Kind | Status | Used by |
|---|---|---|---|
| `DEEPSEEK_API_KEY` | secret | set | agent runner (`AGENT=deepseek`) |
| `ANTHROPIC_API_KEY` / `CLAUDE_CODE_OAUTH_TOKEN` | secret | optional | switch to `AGENT=claude` |
| `CLOUDFLARE_API_TOKEN` | secret | needed for CI deploy and backups | `deploy.yml` (Workers Scripts + Pages + D1 edit); `d1-backup.yml` (D1 export read; fail-fast preflight checks presence before install/export) |
| `CLOUDFLARE_ACCOUNT_ID` | secret | needed for CI deploy and backups | `deploy.yml`; `d1-backup.yml` (fail-fast preflight checks presence before install/export) |
| `D1_BACKUP_PASSPHRASE` | secret | required | `d1-backup.yml` encrypts the backup artifact (public repo — plaintext never uploaded); fail-fast preflight checks presence before install/export |
| `ERROR_MONITOR_TOKEN` | secret | set on Worker + GitHub Actions | bearer auth for `GET /api/internal/error-digest`; used by `error-monitor.yml` (Worker returns 503 if unset, 401 for wrong token) |
| `RED_TEAM_EVIDENCE_PASSPHRASE` | secret | optional fallback | `red-team.yml` encrypts unfiled private findings before artifact upload |
| `AGENT_PUSH_TOKEN` | secret | optional, recommended (required for the draft-PR build lifecycle) | fine-grained PAT (Contents / Pull requests / Issues / **Workflows** R/W) used by `open-pr.sh` and `fix-checks.sh` to push/open PRs as a writer so pull_request workflows run without approval, by `build.yml` `mark_ready` to flip draft PRs ready so `ready_for_review` workflows trigger, and by `recover_stale.py` for label/comment mutations so unlabeled events trigger Merge gate/Scheduler; Workflows R/W is required when a branch touches `.github/workflows/*`. Without it GITHUB_TOKEN-created PRs' runs sit in `action_required` and agent PRs stay non-draft |

### "Workflows will not run until approved by a user with write permissions"

PRs opened by `github-actions[bot]` (GITHUB_TOKEN) have their `pull_request` runs (CI, Review,
Goal alignment) held with conclusion `action_required` until a writer approves them (PR
Checks tab → **Approve and run workflows**, or
`gh api --method POST repos/sooflee/opentap/actions/runs/<id>/approve`). The build workflow's
own gates (make check, repro gate, e2e, review loop, alignment) still ran before the PR was
opened. Permanent fix: set the `AGENT_PUSH_TOKEN` secret; `open-pr.sh` then pushes/opens PRs
as that token's identity and the runs start automatically.
| `SESSION_SECRET` | Worker secret | needed before auth specs ship | session signing |
| `PAYMENT_PROVIDER` | Worker var/env | unset by default | Provider name: `stub`, `stripe`, or `disabled`/unset. `stub` resolves only with `HOMEBAR_LOCAL_DB` set + non-empty `PAYMENT_PROVIDER_SECRET` (local dev/test/e2e, no outbound calls); `stripe` requires `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, and a valid canonical-origin `PUBLIC_BASE_URL`. Anything else/missing/invalid fails closed (`payments_configured: false`) |
| `PAYMENT_PROVIDER_SECRET` | Worker secret/env | unset by default | Shipped #282 credential for the local/test `stub` provider; read from Worker binding then process env; never committed, logged, returned, or shown in provider `repr`; never used for `stripe` |
| `STRIPE_SECRET_KEY` | Worker secret/env | unset by default | Stripe server-side REST API key required when `PAYMENT_PROVIDER=stripe`; read from Worker binding then process env; never committed, logged, returned, or shown in provider `repr` |
| `STRIPE_WEBHOOK_SECRET` | Worker secret/env | unset by default | Stripe webhook signing secret required when `PAYMENT_PROVIDER=stripe`; never logged or returned |
| `PAYMENTS_KILL_SWITCH` | Worker var/env | unset (off) | Set to `1` (or any non-falsy value; `0`/`false`/`off`/`no`/unset are off and unknown values fail closed active) to block new checkout sessions and guest, table QR, and staff walk-up order creation (503) for bars with `payments_enabled = 1` while `payments_enabled = 0` bars still accept orders; `payments_configured` is false, so enabling payments returns 409, while webhook/reconcile provider resolution still works |
| `PAYMENTS_RECONCILE_MINUTES` | Worker var/env | `15` | Positive integer (1–1440) reconciliation cutoff window: only `processing` sessions whose `updated_at` is at least this many minutes old are reconciled; invalid values fail closed (the scheduled pass is skipped). Does not change the fixed `wrangler.jsonc` `*/15 * * * *` Cron Trigger or the expire-retry cadence (governed by exponential backoff and the 24h/attempt cap via `expire_next_attempt_at`) |
| `PUBLIC_BASE_URL` | Worker var/env | `https://homebar-8d5.pages.dev` (`wrangler.jsonc` vars) | Canonical origin (`scheme://host[:port]`, no path/query/fragment/credentials) used for admin table QR payloads and Checkout `success_url`/`cancel_url` when `PAYMENT_PROVIDER=stripe`. Never derived from the `Host` header: missing/invalid fails table QR generation closed (500); only local dev/tests with `HOMEBAR_LOCAL_DB` set may fall back to the request origin |
| `AGENT` | variable | set: `deepseek` | default agent harness (`deepseek` \| `claude` \| `opencode` \| `codex`) |
| `AGENT_MODEL` | variable | unset | default model override |
| `AGENT_BUILD`, `AGENT_FIX`, `AGENT_CONFLICT`, `AGENT_REVIEW`, `AGENT_ALIGNMENT`, `AGENT_GROOM`, `AGENT_IDEAS`, `AGENT_UX`, `AGENT_PROD`, `AGENT_SECURITY`, `AGENT_USER_SIM` | variables | set: `AGENT_REVIEW=opencode` with `AGENT_MODEL_REVIEW=deepseek/deepseek-flash`; `AGENT_ALIGNMENT=opencode` with `AGENT_MODEL_ALIGNMENT=deepseek/deepseek-flash` | per-role harness overrides (fall back to `AGENT`); matching `AGENT_MODEL_<ROLE>` for models. `AGENT_CONFLICT` falls back to `AGENT_FIX` → `AGENT`; `AGENT_PROD` falls back to `AGENT_UX` → `AGENT`; `AGENT_USER_SIM` falls back to `AGENT_UX` → `AGENT`; `AGENT_SECURITY` falls back to `AGENT_IDEAS` → `AGENT`; e.g. `AGENT_BUILD=codex` (default model `deepseek-chat`). OpenCode read mode is enforced via a private `OPENCODE_CONFIG` V2 `permissions` deny list (shell/edit/webfetch/websearch/subagent/external_directory/question) with no `--auto`, and review/alignment work with pre-fetched PR/diff/issue context and no `GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN` (see decision 0013). |
| `DEPLOY_EVERY_N_PRS` | variable | `10` (default) | batched deploy threshold at a natural stopping point |
| `DEPLOY_MAX_PENDING` | variable | `15` (default) | force a deploy candidate even while the pipeline is active |
| `DEPLOYED_SHA` | variable | set after manual deploys | fallback expected release for live smoke before the first automated `deploy-release` artifact exists |
| `RED_TEAM_KILL_SWITCH` | variable | unset (false) | set to `true` to skip the `red-team.yml` job entirely; `RED_TEAM_KILL_SWITCH=1` also makes `.github/scripts/red-team.sh` exit 0 before any server/request |

## GitHub repository settings

- **Public repo on GitHub Free:** standard GitHub-hosted Actions minutes are free for this
  repo; branch protection, required status checks, merge queue, CodeQL code scanning and
  secret scanning are available on public repos. The custom **Merge gate** workflow remains
  until native protection is configured. `allow_auto_merge` and `allow_update_branch` are
  enabled. `security.yml` still runs Bandit + npm audit alongside any future CodeQL setup.
- **Trusted-author guard (public repo):** PR/issue-triggered agent and write-token workflows
  (`alignment`, `review`, `fix`, `merge-gate`, `conflict-repair`, `scheduler`, `groom`,
  `auto-assign`, `live-smoke`, `prod-audit`) only run for repo owner/member/collaborator
  authors or `github-actions[bot]`, and only for same-repository PR heads / `workflow_run`
  heads. External fork PRs and external issues never run agents or receive secrets.
  `scheduler.py` also fetches open issues via REST and ignores issues whose
  `author_association` is not OWNER/MEMBER/COLLABORATOR unless authored by
  `github-actions[bot]`; external PRs are excluded from conflict locks. Manual
  `workflow_dispatch` remains maintainer-only (GitHub requires write access).
- Dependabot (`dependabot.yml`, weekly grouped actions/pip/npm, labels lane:deps + risk:low),
  vulnerability alerts + automated security fixes enabled.
- Cloudflare Worker secret `SESSION_SECRET` is set (required by auth/staff APIs).
- Production D1 has the seeded demo bar (`demo-bar`, shift code `DEMO-2345-6789`) via
  `bash scripts/seed_demo_d1.sh`; live smoke reads it through the shared read-only guard
  (safe GETs pass through; `POST /api/bars/funnel-events` and `POST /api/bars/client-errors`
  are stubbed locally with 204 so smoke traffic never writes analytics/error rows; other
  mutations are blocked).
- Actions workflow permissions: default `read`; "Allow GitHub Actions to create and approve
  pull requests" is **enabled** (required by `build.yml` → `open-pr.sh` to open the PR).
- `pr-assets` branch holds PR screenshots under `issue-<N>/`; never merge it into main.
- Issue/branch naming: build branch `agent/issue-<N>`, PR title `Implement #<N>: <issue title>`.
- Issue ownership: every issue (past, present, and future) is assigned to `sooflee`
  via the auto-assign workflow + `--assignee` in every workflow issue creator
  (`source:scout`, `source:ux-sim`, `source:user-sim`, `source:prod-audit`, `source:live-smoke`,
  `source:flake-check`, `source:security`, `source:error-monitor`, `source:ops-metrics`).
- Goal alignment labels: `goal:aligned`, `needs-goal-confirmation`. Goal questions are
  answered by a human on the PR, then the alignment workflow is re-run.
- Review labels: `agent:reviewed` (fresh reviewer verdict clean), `needs-revision` (must_fix
  findings; blocks merge). Up to 2 review rounds run inside `build.yml` (fresh reviewer →
  revision agent → re-review); the standalone `Review` workflow runs review only.
- Idea Scout labels: `source:scout` (on Scout-opened ideas); `docs/inbox/` holds notes for
  the Scout; `scripts/idea_signals.py` appends deterministic signals to the prompt.
- Ops metrics labels: `source:ops-metrics` (deduped daily `[ops] Workflow health digest` issue),
  `ops:freeze` (open Actions budget guard; the Scheduler pauses all dispatch/groom
  mutations while an open issue carries it). Thresholds via env overrides:
  `ACTIONS_MONTHLY_CAP` (2000), `ACTIONS_WARN_PCT` (75), `ACTIONS_FREEZE_PCT` (90),
  `FAILURE_RATE_ALERT_PCT` (40), `MIN_RUNS` (5), `STALE_NEEDS_HUMAN_HOURS` (24);
  see [workflow/ops-metrics.md](../workflow/ops-metrics.md).
- Error monitor labels: `source:error-monitor` (deduped error groups; hidden fingerprint/stats markers).
- D1 backup labels: `source:d1-backup` (deduped scheduled/manual backup failures; created with `bug` + `lane:bug`).
- Security audit labels: `security`, `source:security-audit` (Security audit agent findings;
  distinct from `source:security` CI scan failures).
- Scoped red-team: `.github/scripts/red-team.sh` only accepts plain-HTTP loopback targets,
  writes local redacted evidence to `/tmp/red-team-evidence`, uploads only the sanitized
  count-only `public-summary.md` as `red-team-evidence` for 7 days, and files findings
  privately as **draft security advisories** via the GitHub API (deduped; fail-closed listing;
  local evidence fallback only, never a public issue or artifact with exploit details). Set
  repo variable `RED_TEAM_KILL_SWITCH=true` to disable; see
  [workflow/red-team.md](../workflow/red-team.md).
- G8 gap / telemetry labels: `source:goal-gap` (goal/capability gap issues, e.g. #52–#56),
  `source:security` (deduped security-scan failure issues); `docs/debriefs/TEMPLATE.md`
  captures post-party feedback.
- UX simulation labels: `source:ux-sim`; artifacts uploaded as `ux-sim-artifacts`.
- Task-based user simulation labels: `source:user-sim`; artifacts uploaded as
  `user-sim-artifacts`; workflow runs only against the local seeded demo bar (non-local
  targets are forced read-only by the runner guard).
- Production audit labels: `source:prod-audit`; artifacts uploaded as `prod-audit-artifacts`;
  read-only (no production writes; mutation attempts fail the journey).
- Backlog decision labels: `idea:declined` (declined via Agent Ops → comment + closed as not
  planned); `blocked:dependency` (scheduler waits for `depends_on` issues to close).
- Auto-groom labels: `agent:grooming` (scheduler dispatched Groom spec; removed when the spec
  posts or on failure → `agent:needs-human`), `needs-spec` (approved, waiting for a free
  groom slot). Config: `groom_wip_limit: 3`, `auto_groom_ideas: true`,
  `spec_review_buffer: 5` in `docs/kb/concurrency.json`.
- Scheduler labels: `priority:p0`, `priority:p1` (optional), `agent:queued`, `blocked:conflict`
  (scheduler-managed); config `docs/kb/concurrency.json` (`wip_limit` 8, `groom_wip_limit` 3,
  `spec_review_buffer` 5, `serialize_paths`, `hot_path_groups`, 
  `shared_overlap_paths`). Dry-run: `GITHUB_REPOSITORY=sooflee/opentap python3
  .github/scripts/scheduler.py --dry-run`.

## Local environment

- Python via `uv` (3.13+), Node 22+ (lockfile built with npm 11), Playwright Chromium
  (`cd frontend && npx playwright install chromium`).
- Dev ports: FastAPI **8100**, Vite **5173**, Playwright Vite **4173** (8000 may be taken by
  other local tools).
- Local DB: `homebar.db` (ignored) for `make api-dev`; `/tmp/homebar-e2e.db` for e2e.
- Payment provider seam (issue #282, extended by ADR 0025 #331): production/default has
  the provider env vars unset, so `GET /api/admin/bar` reports `payments_configured: false`
  and `PATCH {"payments_enabled": true}` returns 409. Only `PAYMENT_PROVIDER=stub` with a
  non-empty `PAYMENT_PROVIDER_SECRET` and `HOMEBAR_LOCAL_DB` set resolves the local/test
  stub; `PAYMENT_PROVIDER=stripe` resolves only when `STRIPE_SECRET_KEY`,
  `STRIPE_WEBHOOK_SECRET`, and a valid `PUBLIC_BASE_URL` are set. `PAYMENTS_KILL_SWITCH=1`
  forces `payments_configured: false` and blocks new checkout creation; clear it to
  restore. The `stub` provider makes no outbound provider calls and moves no real money;
  the `stripe` adapter uses stdlib HTTPS/REST with redirects rejected and tests inject a
  transport so CI never calls Stripe. `src/worker.py` exposes a Cloudflare Cron Trigger
  `scheduled` handler (`wrangler.jsonc` `triggers.crons` = `*/15 * * * *`, fixed every 15
  minutes) that runs bounded processing reconciliation and `provider_expire_pending`
  retries, failing closed when the provider or config is invalid. `PAYMENTS_RECONCILE_MINUTES`
  is only the reconciliation cutoff window; expire-retry pacing comes from the persisted
  exponential backoff/`expire_next_attempt_at` state and its 8-attempt/24-hour cap. Never
  commit or print provider secrets.
- Currency-exponent guards and price re-entry (issue #338, ADR 0025): supported currencies are
  zero-decimal `JPY`/`KRW` and two-decimal `USD`/`EUR`/`GBP`/`CAD`/`AUD`/`NZD`; all other
  codes are rejected 422. `PATCH /api/admin/bar` returns 409 for a cross-exponent currency
  change while `payments_enabled = 1`, and while disabled resets
  `price_exponent_mode = 'legacy_100'` plus `price_reentry_pending = 1` atomically. Enabling
  payments returns 409 while re-entry is pending or a zero-decimal bar is not yet
  `minor_units`. Admin-only `POST /api/admin/bar/price-reentry` replaces the complete menu
  price manifest (`currency`, `base_menu_version`, `base_menu_digest`, `prices`) in one
  atomic batch that bumps `menu_version` via triggers, sets `minor_units`/pending 0, and
  records `price_reentry_events`; stale version/digest or incomplete/foreign/duplicate
  manifests write nothing. Admin `GET/PATCH /api/admin/bar` expose `menu_version`,
  `menu_digest`, `price_reentry_pending`, and `price_reentry_at` (the reentry client inputs);
  the menu digest is SHA-256 of canonical compact JSON over `[{"drink_id","price_cents"}]`
  sorted by `drink_id`.
- Local ops dashboard **Agent Ops**: `make dashboard` → http://127.0.0.1:4310 (reads GitHub
  via `gh`; Backlog buttons mutate only groom/approve/decline via `POST /api/action`; see
  [agent-dashboard.md](agent-dashboard.md)).
- Cloudflare wrangler OAuth login on this Mac; agent detection causes
  `wrangler pages project create` to delegate to Workers — that is why the Pages project was
  created once with `--force`. Deploys are unaffected.


Backlog generator capacity: `BACKLOG_MAX_PENDING` (repo variable or `docs/kb/concurrency.json`
`backlog_max_pending`, default 15) caps pending `idea` + `spec:ready-for-review` issues;
Idea Scout, UX/user simulation, production audit, and security audit stop filing above the
cap, and the ops digest alerts at cap.
