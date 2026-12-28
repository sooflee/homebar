# Goals and the knowledge graph

**Status:** Current (goal alignment gate live on PRs; see
[workflow/goal-alignment.md](workflow/goal-alignment.md))

Two files define **where Opentap is going** — everything else in the KB describes how it is
built today.

## 1. `docs/GOALS.md` — human-owned goals (the "what and why")

- **Owner:** Benson (human). Only humans edit the Goals section or goal nodes.
- Contains: north star, current phase, numbered goals **G1–G9** with success signals and
  tracked issues, the Phase 2 definition of done, the phase roadmap, explicit **non-goals**
  for the MVP, and the goal-change process.
- Current goals in one line each:
  - **G1** Party-ready guest ordering (`/b/{slug}` → menu → cart → order → status)
  - **G2** Staff operations (shift code → queue → status transitions → menu/availability)
  - **G3** Host control (signup/login, bar, shift codes, order history)
  - **G4** Multi-bar isolation (friends' bars; every query bar-scoped)
  - **G5** Payments-ready, free today (prices/totals/status modeled; no live payments)
  - **G6** Trustworthy agent workflow (specs, repro gate, Playwright + screenshots, alignment)
  - **G7** Quality, docs, operability (CI, deploy, KB, runbook)
  - **G8** Party-proof reliability & observability (Phase 2: live smoke, full golden path,
    error monitoring, analytics/funnel, feedback loop, accessibility closure, perf budgets)
  - **G9** Restaurant table QR ordering (Phase 3: tables, per-table QR tokens/print cards,
    `/t/{qr_token}` table-scoped ordering, staff table view/close, admin QR UI, isolation)

## 2. `docs/kb/graph.json` — the knowledge graph (the "how it connects")

Machine-readable JSON snapshot that agents (and the alignment checker) traverse:

- **Node types** (id prefix): `goal:*` (G1–G9), `cap:*` capabilities (features/workflow
  abilities), `issue:*` GitHub issues (open/closed slices), `comp:*` code components/paths,
  `decision:*` decision records, `constraint:*` hard rules (no live payments, bar isolation,
  Worker safety, small PRs, human-owned goals).
- **Edge relations:** `requires` (goal → capability), `tracked_by` (capability → issue),
  `serves` (issue → goal), `implemented_in` (capability → component), `constrains`
  (constraint/decision → node), `affects` (decision → component), `supports`, `limits`.
- Every node has `label`, `status`; goals carry `goal_id` + `doc`, issues `url`, decisions
  `doc`, components/capabilities `paths`.
- **Maintenance:** update node `status` / paths / edges in the same PR that changes them
  (rule 12 in `AGENTS.md`). Keep issue/pr links accurate (issue #2 → PR #14).
- **Validation:** `uv run python scripts/check_graph.py` (also `make graph-check`, `make
  check`, pytest `tests/test_graph.py`, and the CI `api` job). It checks unique ids of the
  right prefix/type, required fields per type, that `doc` paths exist, that goal nodes match
  `### G<n>` headings in `docs/GOALS.md`, and that every edge endpoint/relation is valid.

## Relationship

```text
docs/GOALS.md (human intent) ─┐
                              ├─► goal-alignment agent ◄── PR diff + linked issue/spec
docs/kb/graph.json (structure)┘          │
                                         ├─ aligned → label goal:aligned, comment, check ✅
                                         └─ unclear/off-goal → needs-goal-confirmation,
                                            human question, check ❌ (blocked for humans)
```

## Changing goals

1. Human edits `docs/GOALS.md` (goals, phases, non-goals) and the matching `goal:*` node in
   `docs/kb/graph.json` (+ edges to capabilities/issues) in one PR.
2. Run `make graph-check`.
3. Re-run the **Goal alignment** workflow on open PRs that were waiting on the question.

Agents never change goals on their own; they flag conflicts or missing goals instead.
