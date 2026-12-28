# Opentap

Restaurant table ordering and guest payments.

Guests scan a table QR code (or open a link), browse the restaurant's food and drink menu,
build a cart and submit an order — no account needed. Staff work a live table and order
queue with a shift code and keep the menu current. Restaurants (admins) manage tables, QR
codes, menus, staff shift codes and settings. Existing bar-ordering flows remain supported
while table ordering grows.

Free to use today. Prices, tables, and payment status are modeled from day one so restaurants
can take orders now and enable guest payments (Stripe / tap-to-pay) later.

- **Live:** https://homebar-8d5.pages.dev (Cloudflare Pages project `homebar`; its `/api/*`
  proxy Function forwards to the FastAPI Worker at https://homebar.priceguess.workers.dev)
- **Stack:** FastAPI (Cloudflare Python Worker) + D1 (SQLite) + React/Vite (TypeScript) served
  from Cloudflare Pages with a Pages Function for SPA fallback and API proxying
- **Repo:** `sooflee/opentap` (public)
- **Runbook:** [docs/RUNBOOK.md](docs/RUNBOOK.md) — local dev, checks, deployment,
  troubleshooting, and the agent workflow

## Quick start

```sh
make install        # uv sync + npm install in frontend/
make api-dev        # FastAPI on :8100, SQLite file homebar.db (migrations auto-applied)
make web-dev        # Vite on :5173, proxies /api -> :8100
make check          # ruff + pytest + tsc/vite build + Vitest + oxlint (what CI runs)
npm --prefix frontend run test:e2e   # Playwright e2e against seeded demo bar (auto-starts servers)
make dashboard      # Agent Ops dashboard → http://127.0.0.1:4310 (agents now, pipeline, backlog yes/no)
npm --prefix frontend run personas  # UX persona journeys → /tmp/ux-artifacts (for the UX sim workflow)
```

To run the real Cloudflare runtime locally (D1 + static assets):

```sh
make db-migrate-local
make worker-dev     # pywrangler dev on :8787
```

## Layout

```text
src/                  FastAPI backend (flat modules — see ARCHITECTURE.md)
  db.py               Database protocol + D1 adapter
  local_db.py         SQLite adapter for local dev/tests
  main.py             FastAPI app, get_db dependency, static-asset catch-all
  worker.py           Cloudflare Python Worker entrypoint (workers.asgi)
tests/                pytest tests (run against LocalDatabase in memory)
migrations/           Append-only SQL migrations (also applied to D1)
frontend/             React + Vite + TypeScript SPA
functions/            Pages Functions: /api/* proxy to the Worker + SPA fallback
.github/              CI, deploy, agent spec-grooming pipeline, issue forms
docs/PRD.md           Product requirements: roles, flows, data model, backlog
ARCHITECTURE.md       How the system fits together + conventions
AGENTS.md             Rules for coding agents working in this repo
```

## Deployment

Two Cloudflare pieces behind one public origin:

- **Pages project `homebar`** → https://homebar-8d5.pages.dev — serves the React SPA build
  (`frontend/dist`). `functions/api/[[path]].js` proxies `/api/*` to the FastAPI Worker, and
  `functions/[[path]].js` falls back to `index.html` for client-side routes (so cookies and
  API calls stay same-origin).
- **Worker `homebar`** → https://homebar.priceguess.workers.dev — FastAPI + the D1 database
  `homebar-db` (id in `wrangler.jsonc`; schema applied with `make db-migrate-remote`).

```sh
make deploy          # build frontend, deploy Worker, deploy Pages (needs local wrangler login)
make deploy-worker   # FastAPI Worker only
make deploy-pages    # Pages SPA + Functions only
```

GitHub Actions uses **batched, human-approved CD**: `deploy-candidate.yml` opens/updates a
`deploy:ready` approval issue after ~10 merged changes (forced at 15), listing the exact
target SHA. Adding the **`deploy:approved`** label deploys that SHA (migrations, Worker,
Pages); manual `workflow_dispatch` of `Deploy` deploys current `main`. Nothing deploys
automatically. Actions deploys need repo secrets `CLOUDFLARE_API_TOKEN` (Workers Scripts,
Pages, D1 edit) and `CLOUDFLARE_ACCOUNT_ID`; encrypted D1 backups need
`D1_BACKUP_PASSPHRASE` and fail closed without it. Set the Worker secret `SESSION_SECRET`
with `npx wrangler secret put SESSION_SECRET`. Live smoke compares production against the
last successful `Deploy` workflow's `deploy-release` artifact; `DEPLOYED_SHA` is only the
fallback before the first Actions deploy (or trigger `Deploy` manually to record a new
baseline). See [docs/RUNBOOK.md](docs/RUNBOOK.md#cloudflare-deployment).

## Agentic workflow

Work enters through GitHub Issues, gets groomed into a spec, and an approved spec is built by
an agent into a PR with verification and UI screenshots. The organized knowledge base is at
[`docs/kb/README.md`](docs/kb/README.md).

**Your role as the human ops manager is documented in [`HUMAN.md`](HUMAN.md)** — the daily
10–15 minute routine, human-only gates (goals, spec approval, backlog yes/no, goal questions,
merging), playbooks, and command cheat sheet.

1. Open a **Rough idea** or **Bug report** issue (templates in `.github/ISSUE_TEMPLATE/`).
   New ideas start with the `idea` label.
2. Add the `groom` label (or run the **Groom spec** workflow manually with an issue number).
   `.github/workflows/groom.yml` runs `.github/scripts/agent-run.sh` with
   `.github/agent/groom-prompt.md`, which drafts a spec following
   `.github/agent/SPEC_TEMPLATE.md`.
3. The workflow posts the spec as a comment (updating the previous draft on re-runs) and
   swaps the label to `spec:ready-for-review`. You edit/skim, then add `spec:approved`.
4. `spec:approved` queues the spec. The **Scheduler** workflow
   (`.github/scripts/scheduler.py`, config `docs/kb/concurrency.json`) dispatches
   `.github/workflows/build.yml` within a WIP limit (8, configurable in `docs/kb/concurrency.json`), locking predicted files
   (`Touches:` + `In scope` + graph paths) against open PRs and other builds, serializing hot
   paths, and honoring `priority:p0`/`priority:p1`; blocked specs get `blocked:conflict`.
   The agent implements the spec, the harness runs `make check`, the **repro gate** (the new
   tests must fail on `main` and pass on the branch), and **Playwright user validation**
   (headless Chromium, mobile viewport, seeded demo bar). It then opens a PR (`Closes #N`)
   with the repro log, validation notes, and screenshots published to the `pr-assets` branch
   and embedded in the PR body. Every PR gets a fresh review loop + goal-alignment check; the
   **Merge gate** auto-merges small, non-protected `risk:low` and `risk:med` PRs (≤300 changed
   lines, no protected paths) that are `agent:reviewed` + `goal:aligned` with all checks green;
   `risk:high`, oversized, protected-path, or blocking-label PRs still need a human
   (see `docs/kb/decisions/0015` and `scripts/merge_policy.py`).
   Parallel-safe structure: backend endpoints go in domain routers
   (`src/routes_*.py`), frontend pages are new files in `frontend/src/pages/` (auto-routed),
   and new migrations use timestamped names.
   The **Idea Scout** (`.github/workflows/idea-scout.yml`, daily 13:00 UTC + manual) is a
   read-only agent that reads goals/graph/backlog/`docs/inbox/`/code plus deterministic
   signals from `scripts/idea_signals.py` (capability gaps, out-of-scope harvest, TODO
   ledger, failed runs) and opens a few evidence-backed `idea` issues labeled `source:scout`
   for human triage. **UX simulation** runs 9 personas (Chromium + WebKit) daily; **live
   smoke** (which also fails on stale production releases), **error monitor** (deduped
   `source:error-monitor` issues from `client_errors`/`server_errors`) and **security scan**
   failures open issues; the weekly **security audit** agent files `security` +
   `source:security-audit` findings. G8 gap issues are tracked with `source:goal-gap`.
   New raw ideas are **auto-groomed**
   into specs while fewer than 5 await review. If you add `spec:approved` to an issue that
   has no spec yet, the Scheduler auto-dispatches Groom spec first (up to 3 at a time,
   `agent:grooming`) and then builds it once the spec exists — no build ever runs without a
   spec. To review a spec before any build, add `groom` first and only then `spec:approved`.
   Every PR is also checked against [`docs/GOALS.md`](docs/GOALS.md) and the knowledge graph
   [`docs/kb/graph.json`](docs/kb/graph.json): aligned PRs get `goal:aligned`; unclear or
   off-goal PRs get `needs-goal-confirmation`, a comment with one question for a human, and a
   failing check until the goal is confirmed.
5. Frontend changes must add/update a Playwright test under `frontend/e2e/` and capture
   screenshots via the `screenshot()` helper (`SHOT_DIR`). Run them locally with
   `npm --prefix frontend run test:e2e`. `frontend/e2e/golden-path.spec.ts` is the full
   party rehearsal (host setup → guest order → staff serves → guest status → admin history).
   After a real party, fill `docs/debriefs/TEMPLATE.md` and turn friction into inbox notes or
   goal-linked issues.

**Switching agents** — no workflow edits needed:

| Repo variable | Runner | Secret |
|---|---|---|
| `AGENT=deepseek` (default) | Claude Code CLI pointed at DeepSeek's Anthropic-compatible endpoint | `DEEPSEEK_API_KEY` |
| `AGENT=claude` | Claude Code CLI | `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` |
| `AGENT=opencode` | OpenCode CLI (`opencode run`, default model `deepseek/deepseek-flash`) | whatever your OpenCode model needs |
| `AGENT=codex` | OpenAI Codex CLI (`codex exec`, DeepSeek OpenAI-compatible endpoint) | `DEEPSEEK_API_KEY` |

Optional: `AGENT_MODEL` (e.g. `deepseek-chat` or a Claude model name). Read-only mode enforces
tool restrictions per harness (Claude `--allowedTools`/`--disallowedTools`, OpenCode V2
permission denies with no `--auto`, Codex `-s read-only`). The runner uses
read-only tools for grooming (`AGENT_MODE=read`) and full edit/shell access on the ephemeral
CI runner for building (`AGENT_MODE=write`).

Set the secret before using the pipeline:

```sh
gh secret set DEEPSEEK_API_KEY -R sooflee/opentap
```

Labels: `idea`, `groom`, `spec:ready-for-review`, `spec:approved`, `lane:*`, `risk:*`,
`automerge`, `agent:running`, `agent:needs-human`.
