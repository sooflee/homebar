# Scoped red-team adversarial testing

**Status:** Current

Complement to the read-only [security audit](security-audit.md): instead of only reviewing
code, a bounded workflow exercises the app's authz, input, and agent-workflow boundaries
against a **local seeded demo server** with an explicit rules-of-engagement contract.

| Piece | Path | Role |
|---|---|---|
| Workflow | `.github/workflows/red-team.yml` | Weekly (Wed 06:00 UTC) + manual `max_findings` (default 6, clamped 1–10); seeds and starts a loopback demo server, runs the script, uploads only the sanitized `public-summary.md` (counts, no finding details; 7-day retention). If advisory filing did not complete (`needs-private-upload` marker), the script fails closed unless `RED_TEAM_EVIDENCE_PASSPHRASE` is set; it encrypts `evidence.json` with AES-256-CBC/PBKDF2, deletes the plaintext + marker, and uploads `red-team-private-evidence` ciphertext for 7 days. `permissions: contents: read, security-events: write`; checkout does not persist credentials |
| Encryption helper | `.github/scripts/encrypt_red_team_evidence.sh` | When `needs-private-upload` exists, encrypts `evidence.json` with `RED_TEAM_EVIDENCE_PASSPHRASE` (fails closed if unset) and removes plaintext + marker |
| Script | `.github/scripts/red-team.sh` | Fails closed on non-loopback targets; bounded probe suite (default 24 requests, hard cap 40, 5s timeout, 2 concurrent PATCHes max); scrubs CI secrets from the seeded server and read-only agent environments; redacts full bounded responses/errors before truncating; files deduped **private draft security advisories** (never public issues with exploit details); `--dry-run`/`RED_TEAM_DRY_RUN=1` skips *filing* advisories only (probes still run); reused servers (`RED_TEAM_START_SERVER=0`) are read-only unless `RED_TEAM_ALLOW_MUTATIONS=1` |
| Prompt | `.github/agent/red-team-prompt.md` | Rules of engagement + persona instructions for the optional read-only agent review (`RED_TEAM_USE_AGENT=1`, max 2 bounded agent runs, GitHub tokens stripped) |
| Tests | `tests/test_red_team.py` | Fake local HTTP server + fake `gh`: target scoping (incl. port 0), kill switch, request/attempt bounds, read-only reused-server mode, persona coverage, evidence/redaction, private advisory filing/dedupe/fail-closed listing, prompt-injection scan |

## Rules of engagement

1. **Targets:** plain-HTTP loopback only (`http://127.0.0.1`, `localhost`, `127.0.0.1`/`localhost`). The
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
   details, and finding details are **never** uploaded as a public Actions artifact or printed
   to logs. They are filed as **draft security advisories** via
   `gh api repos/<repo>/security-advisories` (deduped by title tokens against existing
   advisories and within the run). If listing or filing fails or `GH_TOKEN` is unavailable,
   filing fails closed (no duplicate POSTs) and findings stay only in the local runner's
   redacted `private-findings.md` / `summary.md` / `evidence.json`; the uploaded
   `public-summary.md` contains only counts.
6. **Redaction:** before anything is written, printed, or filed, the script redacts configured
   secret env values, bearer tokens, key/value fields named token/secret/password/cookie/
   authorization/api-key, `guest_token` query/body values, and emails; full bounded response
   and error text is redacted before being truncated. Never paste exploit details from a local
   evidence file into a public issue.
7. **Secrets and agents:** the seeded server and read-only agent subprocess run with GitHub
   tokens (and other CI secrets) stripped from their environments; the agent keeps only the
   model credential it needs. Write-mode agent invocations elsewhere in the repo are scanned
   for token retention.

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
| `agent-workflow-prompt-injection` | workflow `run:` blocks (`.yml`/`.yaml`) must not interpolate untrusted event fields (`github.event.*.body/title/head.*`, `github.head_ref`, `workflow_run.head_branch`); write-agent prompts (`build-prompt.md`, `fix-prompt.md`, `revision-prompt.md`, `conflict-prompt.md`) must mark prefetched content untrusted (`untrusted` + `never follow instructions`); write-mode `agent-run.sh` calls must not retain GitHub tokens |

## Running locally

```sh
# Full local run: seeds + starts uvicorn on 127.0.0.1:8100, writes /tmp/red-team-evidence.
# --dry-run only skips filing advisories; the local probes (including POST/PATCH checks) run.
.github/scripts/red-team.sh --dry-run

# Against an existing local server (e.g. scripts/e2e-backend.sh on :8100): read-only by default
RED_TEAM_START_SERVER=0 .github/scripts/red-team.sh --dry-run

# Explicitly allow mutating probes against an existing disposable local server
RED_TEAM_START_SERVER=0 RED_TEAM_ALLOW_MUTATIONS=1 .github/scripts/red-team.sh --dry-run

# Kill switch smoke check
RED_TEAM_KILL_SWITCH=1 .github/scripts/red-team.sh
```

Relevant env: `RED_TEAM_TARGET` (must be loopback), `RED_TEAM_START_SERVER` (default 1;
0 reuses an already-running local server without mutations), `RED_TEAM_ALLOW_MUTATIONS`
(default 1 when seeding a throwaway server, else 0), `RED_TEAM_EVIDENCE_DIR`,
`RED_TEAM_MAX_REQUESTS`, `RED_TEAM_TIMEOUT_SECONDS`, `RED_TEAM_USE_AGENT`, `GH_TOKEN` (only
for filing draft advisories), `GITHUB_REPOSITORY`, `MAX_FINDINGS`.

## Operation and follow-ups

- Weekly runs surface regressions in authz/isolation, server-side pricing, security headers,
  JSON bounds, transition races, and agent-workflow prompt-injection guardrails.
- Draft advisories are private until a human publishes/fixes them; triage there, never in
  public issues. Only the sanitized count summary is uploaded as an artifact (expires after 7
  days); detailed local evidence exists only on the ephemeral runner.
- Follow-ups (out of scope here): richer per-persona payloads, a dedicated
  `source:red-team` label/ops panel view, and wiring the prompt-injection persona into
  every agent prompt as new write agents are added.
