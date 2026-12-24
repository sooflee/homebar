# Scoped red-team adversarial testing

**Status:** Current

Complement to the read-only [security audit](security-audit.md): instead of only reviewing
code, a bounded workflow exercises the app's authz, input, and agent-workflow boundaries
against a **local seeded demo server** with an explicit rules-of-engagement contract.

| Piece | Path | Role |
|---|---|---|
| Workflow | `.github/workflows/red-team.yml` | Weekly (Wed 06:00 UTC) + manual `max_findings` (default 6, clamped 1–10); seeds and starts a loopback demo server, runs the script, uploads the redacted `red-team-evidence` artifact (7-day retention). `permissions: contents: read, security-events: write` |
| Script | `.github/scripts/red-team.sh` | Fails closed on non-loopback targets; bounded probe suite (default 24 requests, hard cap 40, 5s timeout, 2 concurrent PATCHes max); redacts secrets/tokens/cookies/emails; writes evidence bundle; files deduped **private draft security advisories** (never public issues with exploit details); `--dry-run`/`RED_TEAM_DRY_RUN=1` skips mutations |
| Prompt | `.github/agent/red-team-prompt.md` | Rules of engagement + persona instructions for the optional read-only agent review (`RED_TEAM_USE_AGENT=1`, max 2 bounded agent runs) |
| Tests | `tests/test_red_team.py` | Fake local HTTP server + fake `gh`: target scoping, kill switch, request/attempt bounds, persona coverage, evidence/redaction, private advisory filing/dedupe, prompt-injection scan |

## Rules of engagement

1. **Targets:** plain-HTTP loopback only (`http://127.0.0.1`, `localhost`, `[::1]`). The
   workflow hardcodes `RED_TEAM_TARGET=http://127.0.0.1:8100` and seeds the local demo bar
   (`scripts/seed_demo.py`, local SQLite + local-only `SESSION_SECRET`). Production
   (`homebar-8d5.pages.dev`, `*.workers.dev`), staging, third-party hosts, `https` URLs, and
   URLs with userinfo are rejected before any process starts or request is sent.
2. **Read-only in spirit, bounded in practice:** probes create only ephemeral local demo
   data (one or two demo orders/feedback rows and one local transition) in the throwaway DB.
   No high-volume/DoS/brute-force traffic, no third-party targets, no destructive writes.
3. **Bounded attempts:** `RED_TEAM_MAX_REQUESTS` defaults to 24 (clamped 1–40),
   `RED_TEAM_TIMEOUT_SECONDS` defaults to 5 (clamped 0.5–15), responses are read up to 2 KB,
   the race probe sends exactly 2 concurrent transitions, and the agent review (if enabled)
   makes at most 2 runs. Over-budget requests are skipped and recorded.
4. **Kill switch:** set repository variable `RED_TEAM_KILL_SWITCH=true` to skip the job
   entirely; `RED_TEAM_KILL_SWITCH=1` also makes the script exit 0 before starting a server
   or sending any request. Cancelling the run or disabling the workflow also stops it.
5. **Privacy of findings:** real findings are **never** opened as public issues with exploit
   details. They are filed as **draft security advisories** via
   `gh api repos/<repo>/security-advisories` (deduped by title tokens against existing
   advisories and within the run). If filing fails or `GH_TOKEN` is unavailable, findings stay
   in the redacted `private-findings.md` / `summary.md` artifact for manual triage.
6. **Redaction:** before anything is written or filed, the script redacts configured secret
   env values, bearer tokens, key/value fields named token/secret/password/cookie/
   authorization/api-key, `guest_token` query/body values, and emails; response previews are
   truncated. Never paste exploit details from an artifact into a public issue.

## Personas

| Persona | Bounded checks (local demo fixtures) |
|---|---|
| `authz-idor-bar-isolation` | unauthenticated `GET /api/admin/bar`, `/api/admin/orders`, `/api/staff/orders` must deny (401/403) |
| `guest-order-token-idor` | `GET /api/bars/demo-bar/orders/<id>` with another guest's token, a mismatched token, or empty token must not return 2xx |
| `price-quantity-tampering` | one order with client `unit_price_cents`/`total_cents` must be recomputed server-side (1200 cents for one Negroni); `quantity=0` must be rejected |
| `csrf-origin-host` | request with `Origin: https://evil.example` and `Host: evil.example` must not reflect evil ACAO or allow credentials |
| `xss-csp` | public response has CSP (`frame-ancestors 'none'`, no `unsafe-inline`), `nosniff`, `X-Frame-Options`; `<script>` feedback payload is returned as JSON with `nosniff` |
| `malformed-deep-json` | deeply nested (depth 40) and malformed JSON to `POST /api/bars/demo-bar/orders` must return bounded 4xx, never 5xx/timeout |
| `race-duplicate-transitions` | staff login with the local demo shift code + 2 concurrent `PATCH /api/staff/orders/<id>` `pending->accepted` succeed at most once |
| `agent-workflow-prompt-injection` | workflow `run:` blocks must not interpolate untrusted `github.event.*.body/title`; write-agent prompts (`build-prompt.md`, `fix-prompt.md`) must mark prefetched content untrusted (`untrusted` + `never follow instructions`) |

## Running locally

```sh
# Full local run: seeds + starts uvicorn on 127.0.0.1:8100, writes /tmp/red-team-evidence
.github/scripts/red-team.sh --dry-run

# Against an existing local seeded server (e.g. scripts/e2e-backend.sh on :8100)
RED_TEAM_START_SERVER=0 .github/scripts/red-team.sh --dry-run

# Kill switch smoke check
RED_TEAM_KILL_SWITCH=1 .github/scripts/red-team.sh
```

Relevant env: `RED_TEAM_TARGET` (must be loopback), `RED_TEAM_START_SERVER` (default 1;
0 reuses an already-running local server), `RED_TEAM_EVIDENCE_DIR`, `RED_TEAM_MAX_REQUESTS`,
`RED_TEAM_TIMEOUT_SECONDS`, `RED_TEAM_USE_AGENT`, `GH_TOKEN` (only for filing draft
advisories), `GITHUB_REPOSITORY`, `MAX_FINDINGS`.

## Operation and follow-ups

- Weekly runs surface regressions in authz/isolation, server-side pricing, security headers,
  JSON bounds, transition races, and agent-workflow prompt-injection guardrails.
- Draft advisories are private until a human publishes/fixes them; triage there, never in
  public issues. Evidence artifacts expire after 7 days.
- Follow-ups (out of scope here): richer per-persona payloads, a dedicated
  `source:red-team` label/ops panel view, and wiring the prompt-injection persona into
  every agent prompt as new write agents are added.
