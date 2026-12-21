# Homebar

Online drink ordering for home bars.

Guests scan a QR code (or open a link), browse the bar's menu, build a cart and submit an
order — no account needed. Bartenders and servers work a live order queue with a shift code
and keep drinks/menu up to date. Hosts (admins) manage their bar, menu, staff shift codes
and settings. A few friends can each run their own bar from the same deployment.

Free to use today. Prices and payment status are modeled in the data from day one so guests
can pay for drinks (Stripe / tap-to-pay) in a later milestone.

- **Live:** https://homebar-8d5.pages.dev (Cloudflare Pages project `homebar`; its `/api/*`
  proxy Function forwards to the FastAPI Worker at https://homebar.priceguess.workers.dev)
- **Stack:** FastAPI (Cloudflare Python Worker) + D1 (SQLite) + React/Vite (TypeScript) served
  from Cloudflare Pages with a Pages Function for SPA fallback and API proxying
- **Repo:** `sooflee/homebar` (private)

## Quick start

```sh
make install        # uv sync + npm install in frontend/
make api-dev        # FastAPI on :8000, SQLite file homebar.db (migrations auto-applied)
make web-dev        # Vite on :5173, proxies /api -> :8000
make check          # ruff + pytest + tsc/vite build + oxlint (what CI runs)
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

GitHub Actions can deploy too: set repo secrets `CLOUDFLARE_API_TOKEN` and
`CLOUDFLARE_ACCOUNT_ID` (token needs Workers Scripts + Pages edit), add the Worker secret
`SESSION_SECRET` (`npx wrangler secret put SESSION_SECRET`), then set repo variable
`DEPLOY_ENABLED=true`. Until then the deploy job is skipped.

## Agentic workflow (spec intake first)

Work enters through GitHub Issues and is groomed into agent-ready specs by an interchangeable
agent runner.

1. Open a **Rough idea** or **Bug report** issue (templates in `.github/ISSUE_TEMPLATE/`).
   New ideas start with the `idea` label.
2. Add the `groom` label (or run the **Groom spec** workflow manually with an issue number).
   `.github/workflows/groom.yml` runs `.github/scripts/agent-run.sh` with
   `.github/agent/groom-prompt.md`, which drafts a spec following
   `.github/agent/SPEC_TEMPLATE.md`.
3. The workflow posts the spec as a comment (updating the previous draft on re-runs) and
   swaps the label to `spec:ready-for-review`. You edit/skim, then add `spec:approved`.
4. (Next milestone of the workflow) `spec:approved` triggers an agent build job that opens a
   PR with a fail-before/pass-after test; low-risk PRs with green checks auto-merge.

**Switching agents** — no workflow edits needed:

| Repo variable | Runner | Secret |
|---|---|---|
| `AGENT=deepseek` (default) | Claude Code CLI pointed at DeepSeek's Anthropic-compatible endpoint | `DEEPSEEK_API_KEY` |
| `AGENT=claude` | Claude Code CLI | `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` |
| `AGENT=opencode` | OpenCode CLI (`opencode run`) | whatever your OpenCode model needs |

Optional: `AGENT_MODEL` (e.g. `deepseek-chat` or a Claude model name).

Set the secret before using the pipeline:

```sh
gh secret set DEEPSEEK_API_KEY -R sooflee/homebar
```

Labels: `idea`, `groom`, `spec:ready-for-review`, `spec:approved`, `lane:*`, `risk:*`,
`automerge`, `agent:running`, `agent:needs-human`.
