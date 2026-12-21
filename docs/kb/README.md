# Homebar knowledge base

Start here when you need to understand how Homebar is built, operated, or shipped — whether
you are a human or a coding agent. This folder is the organized map; the canonical documents
it points to stay where they are.

## Map

| Area | Entry | What it covers |
|---|---|---|
| Product | [product/overview.md](product/overview.md) | What Homebar is, roles, core flows, payments-later status |
| Product | [product/glossary.md](product/glossary.md) | Shared terms (bar, slug, guest token, shift code, spec, lane, repro gate, …) |
| Architecture | [architecture/system-overview.md](architecture/system-overview.md) | Pages → Functions → Worker → D1 topology, repo layout |
| Architecture | [architecture/data-model.md](architecture/data-model.md) | Tables, conventions, migrations |
| Architecture | [architecture/auth-model.md](architecture/auth-model.md) | Planned admin/staff/guest auth model (status: planned) |
| Workflow | [workflow/spec-pipeline.md](workflow/spec-pipeline.md) | Idea → groom → spec review → `spec:approved` |
| Workflow | [workflow/build-pipeline.md](workflow/build-pipeline.md) | Build workflow: agent → checks → repro gate → PR |
| Workflow | [workflow/ui-validation.md](workflow/ui-validation.md) | Playwright user validation, demo seed, screenshot publishing |
| Operations | [operations/environments.md](operations/environments.md) | URLs, Cloudflare resources, GitHub secrets/variables, workflows |
| Decisions | [decisions/](decisions/) | Short decision records (ADR-style) |

Canonical documents (not duplicated here):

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

- Product: walking skeleton live; feature backlog seeded as issues #1–#13; no auth yet.
- Spec pipeline: working with DeepSeek (groom workflow verified on issue #2).
- Build pipeline: implemented (agent → `make check` → repro gate → Playwright validation →
  PR with screenshots). Auto-merge is not enabled yet.
- UI validation: Playwright e2e + seeded demo bar + `pr-assets` screenshot branch.
