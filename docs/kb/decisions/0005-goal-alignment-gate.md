# 0005 — Goal alignment gate: every PR is checked against goals + knowledge graph

**Status:** Accepted (2026-12-21)

## Context

Agents can produce plenty of green PRs that still drift from what the project is trying to
achieve. The owner wants every PR checked against the project's goals and knowledge graph so
the pipeline keeps moving toward the goal — and when a PR does not (or the goal is unclear or
missing), a human must confirm what the goal is before it proceeds.

## Decision

- **`docs/GOALS.md`** is the human-owned source of truth: north star, current phase, numbered
  goals `G1…G7` with success signals and tracked issues, non-goals, and the goal-change
  process.
- **`docs/kb/graph.json`** is the machine-readable knowledge graph: typed nodes
  (`goal:*`, `cap:*`, `issue:*`, `comp:*`, `decision:*`, `constraint:*`) and edges
  (`requires`, `tracked_by`, `implemented_in`, `serves`, `constrains`, `affects`, `supports`).
  `scripts/check_graph.py` validates it offline (node ids, types, docs, goal headings, edges);
  it runs in pytest, `make check`, and CI.
- **Alignment gate:** `.github/workflows/alignment.yml` runs on every `pull_request`
  (opened/synchronize/reopened/ready_for_review/edited) and on `workflow_dispatch`.
  `.github/scripts/alignment-check.sh` runs `.github/agent/alignment-prompt.md` in read-only
  mode with the PR diff, `docs/GOALS.md`, `docs/kb/graph.json`, docs, linked issue + spec. The
  agent must output strict JSON: `aligned`, `verdict` (`aligned` /
  `needs_goal_confirmation` / `off_goal`), `goal_ids`, `graph_nodes`, `summary`, `concerns`,
  `missing_from_graph`, `human_question`, `suggested_graph_updates`.
- **Outcomes:**
  - `aligned` → label `goal:aligned`, upsert a PR comment with verdict/goals/graph nodes, exit 0.
  - anything else → label `needs-goal-confirmation` (removing `goal:aligned`), upsert a PR
    comment with the concern and **one precise human question**, exit 1 (check fails until a
    human resolves it).
  - Any PR that edits goals, goal graph nodes, or introduces a new direction is always
    `needs_goal_confirmation` — only humans change goals.
- **Agent-built PRs** are checked by a "Goal alignment check" step appended to `build.yml`
  after the PR is opened (because `GITHUB_TOKEN`-created PRs do not trigger separate
  `pull_request` workflows). Misalignment fails the build job and adds `agent:needs-human` to
  the issue.
- Specs now carry a `Goals:` header line (groomed from GOALS.md) and agents read
  `docs/GOALS.md` + `docs/kb/graph.json` before building.

## Alternatives considered

- Only a prose GOALS.md and human review — no structured context for agents, no consistent
  gate across all PRs.
- Hard-coded allowlists of files/paths — too brittle; cannot judge intent/new directions.
- Blocking PR creation on alignment — harder to ask the human a specific question on the PR
  itself; current flow opens the PR and immediately flags it for confirmation.

## Consequences

- Every PR carries an explicit, reviewable alignment verdict linked to goal ids and graph
  nodes; drift becomes visible and labelled instead of silent.
- Costs one extra small agent call per PR (~30–60s, read-only).
- The graph must be maintained (rule 12 in `AGENTS.md`); `check_graph.py` catches stale docs,
  dangling edges, and orphan goal nodes, but humans still update statuses/labels over time.
- Alignment workflow runs on PRs from `workflow_dispatch` / `pull_request`; when auto-merge
  and branch protection are enabled, "Goal alignment" (plus CI checks via PAT/App token for
  agent PRs) should become required checks.
