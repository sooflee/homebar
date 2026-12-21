# 0020 — Error monitor + retention, release stamping/stale-deploy detection, security audit agent

**Status:** Accepted (2026-12-21)

## Context

Production was discovered stale (`/staff/menu` 404 on an old bundle; Deploy skipped on every
push because `DEPLOY_ENABLED` was unset) and error capture existed (#43 `client_errors`, #53
`server_errors`) but was not wired into deduped GitHub issues (#54), grew without bound
(#68), and lacked release identity (#75). The owner prioritized security issues and frontend
errors over funnel analytics, and asked for a security agent to look for security issues.

## Decision

1. **Release stamping + stale-deploy detection (#75):**
   - Vite computes `VITE_RELEASE` (or `git rev-parse --short=7 HEAD`, fallback
     `GITHUB_SHA`/`dev`), injects `__APP_RELEASE__` into the bundle, and adds
     `<meta name="homebar-release">`.
   - Worker `RELEASE` comes from `wrangler.jsonc` vars / `pywrangler deploy --var
     RELEASE:<short-sha>`; `/api/health` returns `release` (normalized 7-char SHA).
   - `client_errors` and `server_errors` store a `release` column (migrations #43/#53 were not
     applied remotely yet, so they include the column directly; indexes on
     `(release, created_at)`).
   - `frontend/live/smoke.spec.ts` + `live-smoke.yml` compute expected `main` short SHA and
     fail (→ deduped `source:live-smoke` issue) when `/api/health.release` or the Pages meta
     tag differs.
2. **Retention (#68):** `src/error_store.py` best-effort prunes `client_errors` /
   `server_errors` after inserts: 30-day max age + newest 1000 rows per table; never breaks
   error capture.
3. **Error → issue pipeline (#54):**
   - `GET /api/internal/error-digest` (bearer `ERROR_MONITOR_TOKEN`) aggregates recent
     `client_errors` + `server_errors` by fingerprint `(source, release, route, error_name,
     error_message)` with count/first/last/sample; 503 unset, 401 wrong/missing bearer.
   - `.github/workflows/error-monitor.yml` (every 6h + manual) → `.github/scripts/error_monitor.py`
     creates/updates/reopens deduped issues labeled `bug`, `lane:bug`, `source:error-monitor`
     (+ `priority:p1` for server errors or count ≥ 5), assigned to `sooflee`, with hidden
     fingerprint/stats markers; unchanged groups skipped.
4. **Security audit agent:** `.github/workflows/security-audit.yml` (weekly Mon 05:00 UTC +
   manual) + `.github/scripts/security-agent.sh` + `.github/agent/security-prompt.md` runs a
   read-only security review (auth/sessions, bar isolation, input validation, abuse/rate
   limiting, headers/CSP, secrets/redaction, GitHub Actions permissions/shell injection,
   supply chain) and files up to `MAX_FINDINGS` (default 4) evidence-backed `idea` issues
   labeled `lane:*`, `security`, `source:security-audit`; zero findings allowed; dedupe
   against open/closed issues; never probes production or writes code.
5. **Deploy (#73):** applied pending D1 migrations + deployed latest `main` Worker/Pages
   with release stamps and set `ERROR_MONITOR_TOKEN` (Worker secret + GitHub secret);
   production validated with `/api/health.release`, `/staff/menu`, and live smoke.

## Consequences

- Stale production deploys fail live smoke instead of silently hiding shipped features.
- Recurring frontend/Worker errors auto-enter the backlog with release + route evidence;
  error tables stay bounded; no PII/tokens stored.
- Security review runs on a recurring cadence alongside Bandit/npm audit and feeds the same
  human-triage backlog; follow-up security hardening (CSP headers/CSP report collector, rate
  limiting, security-event monitor) remains backlog items to add.
- Funnel analytics (#52) is deprioritized per owner preference; it is not required for these
  security/error loops.
