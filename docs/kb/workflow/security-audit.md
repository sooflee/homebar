# Security audit agent + security telemetry

**Status:** Current

Two complementary security loops: deterministic scans and a scheduled read-only LLM security
auditor that files evidence-backed security findings into the backlog.

## 1. Scheduled security audit agent (read-only)

| Piece | Path | Role |
|---|---|---|
| Workflow | `.github/workflows/security-audit.yml` | Weekly (Mon 05:00 UTC) + manual `max_findings` (default 4); installs agent CLI; `permissions: contents: read, issues: write, security-events: write, pull-requests: read, actions: read` |
| Script | `.github/scripts/security-agent.sh` | Runs agent read-only (`AGENT_MODE=read`), validates strict JSON + evidence/quality (`confidence`, `disclosure`) with one repair retry, dedupes titles and advisories, files `disclosure: private` findings as **draft security advisories** (never public issues), and files `disclosure: public` hardening findings as issues assigned to `ISSUE_ASSIGNEE` with labels `idea`, `lane:<lane>`, `security`, `source:security-audit` (subject to the shared backlog cap); `DRY_RUN=1` prints without creating |
| Prompt | `.github/agent/security-prompt.md` | Threat model + review scope (auth/sessions, bar isolation/IDOR, input validation/SQLi/XSS/SSRF, abuse/rate limiting on public writes, CSP/security headers, secrets/redaction, GitHub Actions permissions & shell injection, supply chain); each finding cites evidence, attack scenario, recommendation, dedupe check; no exploitation/production probing; zero findings is valid |
| Role variables | `AGENT_SECURITY` / `AGENT_MODEL_SECURITY` | Fallback `AGENT_IDEAS` → `AGENT` / `AGENT_MODEL_*`; default DeepSeek via Claude Code |

Public hardening findings land in Agent Ops **Backlog — do we need it?** with the `security`
chip/source badge; exploitable or sensitive findings stay in private draft advisories
(Security → Advisories) and are not printed with details in logs/summaries. Human triage
decides `groom`/`spec:approved` or decline.

## 2. Deterministic security scans

- `.github/workflows/security.yml`: Bandit (high severity on `src/`) + `npm audit --omit=dev
  --audit-level=high` on PR/push/weekly; failures outside PRs open/comment a deduped bug issue
  labeled `source:security`.
- Dependabot weekly grouped updates + `security.yml` runs remain the dependency supply-chain
  gate (CodeQL/code scanning is unavailable on private GitHub Free).

## 3. Security telemetry recommendations / follow-ups

The current error pipeline captures operational failures, not full security-event
monitoring. Recommended next slices (not yet implemented):

- **CSP + security headers** — shipped by #82: `Content-Security-Policy` (including
  `frame-ancestors 'none'`, `script-src 'self'`, `object-src 'none'`, no `unsafe-inline`),
  `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, and
  `Strict-Transport-Security` are applied on every response by the FastAPI middleware
  (`src/security_headers.py`), the Pages Functions (`functions/_lib/security-headers.js`),
  and `frontend/public/_headers`; `/api/docs` and `/api/openapi.json` are local-dev only
  (`HOMEBAR_LOCAL_DB`). Follow-up: bounded `/api/security/csp-report` collector and
  aggregation (no per-report issue spam).
- **Rate limiting / abuse protection** on public write and auth endpoints
  (`/api/auth/login|signup`, `/api/staff/session`, `/api/bars/*/orders`,
  `/api/bars/client-errors`) via Cloudflare rules or a lightweight Worker limiter.
  **Bounded since #80:** `funnel_events` and `feedback` now have retention pruning and
  lightweight D1-backed write limits (`60` funnel events per `(bar, event)` per 60 s; `5`
  guest feedback per bar per 10 min, `429` on overflow). **Hardened since #243:** each
  throttle also has a per-client sub-budget keyed by a SHA-256 hash of the client IP from
  `cf-connecting-ip` (`10` funnel events per `(bar or null, event)` per 60 s; `2` guest
  feedback per bar per 10 min) checked before the bar cap, using the hashed-key
  `public_event_rate_limits` table (migration
  `202612260530_issue-243_public_event_rate_limits.sql`; expired buckets pruned; no raw IP,
  bar id, or PII stored). Retention pruning for these public tables is now bar-scoped
  (`90` days; newest `5,000` funnel events / `500` feedback per bar, with `NULL` unattributed
  funnel events as their own bucket) so one bar's spam cannot evict another bar's rows;
  `prune_error_table`'s global policies remain for `client_errors`/`server_errors`.
  **Bounded since #122:** `POST /api/bars/*/orders` has a hashed-key per-bar limiter
  (`10`/min per guest token, `120`/min per client IP, `429` + `Retry-After` before insert,
  bounded `order_rate_limits` table from migration
  `202612231200_issue-122_order_rate_limits.sql`).
  **Bounded since #131:** `/api/auth/login` and `/api/staff/session` are throttled per hashed
  client IP (`30`/min, `429` + `Retry-After` before PBKDF2/DB work) and `/api/auth/signup`
  (`30`/10 min) using the `auth_rate_limits` table from migration
  `202612231200_issue-131_auth_rate_limits.sql`.
  **Local e2e isolation:** the Playwright backend (`scripts/e2e-backend.sh`) exports
  `HOMEBAR_E2E_DISABLE_RATE_LIMITS=1` together with `HOMEBAR_LOCAL_DB`; only when both are
  set does `error_store.local_e2e_rate_limits_disabled()` short-circuit the auth, guest-order,
  client-error, funnel and feedback throttles (without writing rate-limit rows) so the
  double-repeat flake run on one shared client IP is deterministic. Production never sets
  either variable, so deployed limiters and their `429`/`Retry-After` behavior are unchanged.
- **Security events**: structured logs/D1 aggregates for failed auth/shift-code attempts,
  401/403/429 bursts and 5xx spikes (redacted, no raw IP/email/code); a scheduled
  `security-monitor` workflow opens deduped `source:security-monitor` issues only above
  thresholds, while high-risk findings stay human-triaged.
