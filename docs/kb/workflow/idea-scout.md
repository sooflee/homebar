# Idea Scout (the "ideas" agent)

**Status:** Current

The Idea Scout is a read-only agent that periodically looks for a few high-value,
evidence-backed ideas and opens them as `idea` issues for human triage. It never writes code,
never opens PRs, and never approves anything — it feeds the top of the funnel.

## How it runs

- Workflow: `.github/workflows/idea-scout.yml`
  - Scheduled **daily 13:00 UTC** + manual `workflow_dispatch` with optional `max_ideas`
    (default 4).
  - Copies the agent runtime (Claude Code CLI; `AGENT=deepseek` now, swap with repo variables
    like the other agents) and runs `.github/scripts/idea-scout.sh`.
- Prompt: `.github/agent/idea-prompt.md` — tells the Scout what to read and the bar an idea
  must clear.
- Script: `.github/scripts/idea-scout.sh` — runs the agent **read-only** (`AGENT_MODE=read`:
  Read/Grep/Glob + `gh issue/pr/label list/view`), validates the JSON (one repair retry on
  invalid JSON), drops invalid ideas, dedupes against every open/closed issue and within the
  run (title-token Jaccard), then creates issues. `DRY_RUN=1` / `--dry-run` prints without
  creating.

## What the Scout reads

1. `docs/GOALS.md` (G1–G9, current phase, Phase 2 definition of done, non-goals)
2. `docs/kb/graph.json` + KB index
3. `docs/PRD.md`, `ARCHITECTURE.md`
4. `docs/inbox/` — human notes/sketches dropped for it (one Markdown file each)
5. Open + closed issues (dedupe), recent merged PRs
6. The shipped app and its checks: `frontend/src/`, `frontend/e2e/`, `frontend/personas/`,
   `scripts/seed_demo.py`, `tests/`, `src/`, `functions/`
7. **Systematic signals** appended to the prompt by `scripts/idea_signals.py`:
   - **goal/capability gap audit** — graph capabilities in `backlog`/`in_progress` with no
     open `tracked_by` issue;
   - **out-of-scope harvest** — deferred bullets from recently closed issue specs and
     merged PR bodies (deduped, capped);
   - **TODO/FIXME/HACK ledger** — `path:line` markers in source/scripts;
   - **recent failed workflow runs** — telemetry hints from `gh run list` (the Scout still
     dedupes against open live-smoke/flake/security/error-monitor issues).

## The bar (anti-busywork)

- Must serve a goal id from `GOALS.md` and focus on the current phase's core flows
  (guest ordering, staff ops, host control, bar isolation, restaurant table QR ordering
  and guest payments).
- Must cite **concrete evidence** (file path/line, missing PRD step, e2e gap, TODO, inbox
  note, bug in code). Vague wishes and "improve UX" are dropped by the script.
- Small (one PR, < ~300 lines), user-visible or unblocking.
- Not a duplicate/variation of any open/closed issue or graph capability.
- Never: doc-only chores, refactors without a visible/blocking reason, generic test fills,
  new dependencies, real payments/Stripe/tips/inventory/guest accounts (MVP non-goals).
- **Zero ideas is a valid, good result.** The agent is told to return `ideas: []` rather than
  pad the backlog.
- Signal collection is read-only and deterministic (`scripts/idea_signals.py`; run locally with
  `uv run python scripts/idea_signals.py --no-github`). `idea-scout.yml` grants
  `pull-requests: read` and `actions: read` so the out-of-scope harvest and failed-run signals
  work with `GITHUB_TOKEN`.

## Output

Each accepted idea becomes a GitHub issue:

- Labels: `idea`, `lane:<feature|bug|test|refactor>`, **`source:scout`**
- Body: problem, **Why now / evidence** bullets, proposed outcome, if we do nothing,
  goal ids, priority hint (p0–p2), rough size, confidence, dedupe check, and the note that
  nothing is built without human approval.
- Optional `goal_questions` (new directions/conflicts with non-goals) are printed to the
  workflow summary for a human instead of being opened as issues.

## Triage → build (human in the loop)

1. Scout issues appear in the **Backlog — do we need it?** panel of Agent Ops
   (`http://127.0.0.1:4310`), which asks **"Do we need this feature?"** for each item
   (specs ready for review and raw ideas), with Yes / Approve / Regenerate / Not now buttons
   (and in the Work pipeline → Ideas & triage column).
2. New raw ideas are **auto-groomed** by the Scheduler into `spec:ready-for-review` while the
   review buffer (3) has room (respecting `depends_on` order) — you can also answer
   "Yes — draft spec" (`groom`) or "Not now" (decline) from the dashboard.
3. Review the spec, then click **✓ Approve spec & build** (adds `spec:approved`) — the
   Scheduler builds it within WIP/conflict limits. Auto-groom never inherits a pre-spec
   approval: specs always come back to you as `spec:ready-for-review` first.

Close or leave the rest. The Scout dedupes future runs against all open/closed issues.

## Tuning

- Cadence: edit the cron in `idea-scout.yml`.
- Volume cap: `max_ideas` dispatch input / `MAX_IDEAS_PER_RUN` env (default 4).
- Focus: add a note in `docs/inbox/` (e.g. "this week: focus on host onboarding friction") —
  the Scout reads every file there.
- Dedupe threshold: token-Jaccard `>= 0.68` in `idea-scout.sh` (plus exact normalized match).

Ideas require goal ids, evidence, and a dedupe check; filing stops at the shared backlog cap (`backlog_max_pending`, default 15).
