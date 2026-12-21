# Glossary

| Term | Meaning |
|---|---|
| **Bar** | A host's home bar; owns a menu, orders, staff shift codes, and one admin. Identified publicly by `slug`. |
| **Slug** | URL-safe unique bar identifier used in `/b/{slug}` (e.g. `demo-bar`). Reserved words blocked. |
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
| **Risk tier** | `risk:low`, `risk:med`, `risk:high` — set from the spec header; future auto-merge eligibility input. |
| **Repro gate** | Harness step proving the PR's primary tests fail on `origin/main` (with only test files overlaid) and pass on the branch. |
| **Demo bar** | Seeded local bar (`demo-bar`, "The Home Bar") from `scripts/seed_demo.py` used by Playwright tests and screenshots. |
| **`SHOT_DIR`** | Env var pointing to where Playwright's `screenshot()` helper writes PNGs during the build workflow (`/tmp/ui-shots`). |
| **`pr-assets` branch** | Orphan branch holding PR screenshots under `issue-<N>/<file>.png` (uploaded by the build harness, never merged to main). |
| **Agent runner** | `.github/scripts/agent-run.sh` — interchangeable adapter (`AGENT=deepseek` now, `claude` later, `opencode` optional). |
| **Build workflow** | `.github/workflows/build.yml` — implements an approved spec and opens a PR. |
| **KB** | This knowledge base under `docs/kb/`. |
