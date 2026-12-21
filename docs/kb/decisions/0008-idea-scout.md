# 0008 — Idea Scout agent (read-only idea generation with human triage)

**Status:** Accepted (2026-12-21)

## Context

The owner wants an agent that generates new ideas for further PRs, while avoiding busywork
and keeping every PR on goal. Idea generation must not bypass the existing gates (groom →
human `spec:approved` → build → review → alignment). There were also two related findings:
humans can add `spec:approved` to issues that were never groomed (the builder then has no
spec contract and fails), and the knowledge graph's backlog only came from manually seeded
issues.

## Decision

1. **Idea Scout agent** (`idea-scout.yml` → `idea-scout.sh` → `idea-prompt.md`): a scheduled
   (Mon/Wed/Fri + manual) **read-only** agent that reads `docs/GOALS.md`,
   `docs/kb/graph.json`, `docs/PRD.md`, `ARCHITECTURE.md`, `docs/inbox/`, open/closed issues,
   merged PRs, and the shipped code/tests/e2e. It returns strict JSON with 0–3 ideas, each
   requiring goal ids, concrete evidence, problem, proposed outcome, "if we do nothing",
   rough size, confidence, and a dedupe check.
2. **Script validation & dedupe**: `idea-scout.sh` validates the JSON (one repair retry),
   drops ideas without goal ids/evidence/problem/outcome or with unknown lanes, caps the
   count (`MAX_IDEAS_PER_RUN`, default 3), dedupes against all open/closed issues
   (normalized-title tokens, Jaccard ≥ 0.68) and within the run, and opens accepted ideas as
   issues labeled `idea`, `lane:<lane>`, and **`source:scout`**. `goal_questions` go to the
   workflow summary, not issues. Zero ideas is explicitly allowed and encouraged over
   busywork.
3. **Human triage stays**: nothing is built until a human adds `groom` (spec draft) and later
   `spec:approved`. The Scout never edits code, opens PRs, or applies workflow labels other
   than the idea labels on its own issues.
4. **Spec guard**: the Scheduler now skips any `spec:approved` issue that has no groomed spec
   comment, labels it **`needs-spec`**, and prints the fix ("add `groom`, review, then
   `spec:approved`"). `build.yml` also refuses to run without a spec comment. This came from
   a real incident: all 11 open ideas were labeled `spec:approved` directly; #1 was dispatched
   and failed at "Open pull request" with no spec, and a duplicate queued run had to be
   cancelled.
5. **Inbox**: `docs/inbox/` is a folder where the human can drop rough notes for the Scout to
   read each run.
6. **Observability**: Scout issues appear in the dashboard's "Work pipeline → Ideas &
   triage"; `needs-spec` shows as a chip on approved-but-un specced issues.

## Alternatives considered

- Letting the Scout groom/approve its own ideas — rejected: removes the human gate and
  invites busywork/slop PRs.
- A chatty agent that comments on everything — rejected: noise; structured issues are
  triageable and dedupeable.
- No volume cap — rejected: conservative cap + zero-is-fine keeps the backlog meaningful.

## Consequences

- Adds one scheduled read-only agent call three times a week (cheap; no code writes).
- Human must still triage and groom; the Scout only fills the top of the funnel with
  evidence-backed candidates.
- Dedupe is title-token based (simple, offline); the prompt also instructs semantic dedupe,
  and the script double-checks. Similar-sounding but genuinely distinct ideas can be skipped
  conservatively (acceptable).
- A future PM/queue planner can consume `source:scout` ideas and order grooming using
  `depends_on` edges in the graph.
