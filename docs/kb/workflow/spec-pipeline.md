# Spec pipeline (idea → approved spec)

**Status:** Current (verified with DeepSeek on issue #2)

Work enters as GitHub Issues; an agent turns rough ideas into implementable specs.

## Steps

1. **Capture an idea** — open a **Rough idea** or **Bug report** issue (templates in
   `.github/ISSUE_TEMPLATE/`). Ideas start with `idea`; choose the lane label from the form.
2. **Request a spec** — add the `groom` label, or run the **Groom spec** workflow manually
   (`.github/workflows/groom.yml`, input `issue_number`).
3. **Groom** — a token-bearing `Write issue context` step pre-fetches the issue, labels, and
   comments (including prior specs) with `.github/scripts/issue-context.sh` and appends that
   section to the groom prompt; the agent treats it as untrusted data. `agent-run.sh`
   (read-only mode, no `gh` or GitHub tokens in its environment; checkout credentials are
   not persisted) runs `.github/agent/groom-prompt.md`
   with `.github/agent/SPEC_TEMPLATE.md` + issue context + repo docs through the configured
   agent (`AGENT` variable, default `deepseek`).
4. **Post** — `.github/scripts/post-spec.sh` validates the output starts with `# Spec:`,
   posts it as an issue comment marked `<!-- homebar-agent:spec -->` (editing the previous
   draft on re-runs), adds `spec:ready-for-review`, removes `groom`.
5. **Human review** — edit the comment/spec if needed; re-apply `groom` to regenerate. When
   happy, add `spec:approved`. That label triggers the build workflow
   ([build-pipeline.md](build-pipeline.md)).

## What a good spec contains

`Problem`, `Current behavior & reproduction` (exact failing command or `n/a — why`),
`Desired behavior`, `Acceptance criteria` (each observable), `Test plan (fail-before /
pass-after)`, `UI validation (frontend changes only)` (Playwright spec, flow, screenshot
names), `Scope` (In/Out), `Open questions / assumptions`, plus header: Goals (ids from
`docs/GOALS.md`), Lane, Risk, Size budget, Touches.

Grooming reads `docs/GOALS.md` and `docs/kb/graph.json`; a spec must name the goals it
serves. If an idea serves no goal, conflicts with a non-goal, or needs a new goal, the spec
says so under assumptions and recommends human confirmation instead of inventing a goal.

## Ground rules baked into the groom prompt

- One small PR (target < 300 lines); split broad ideas via Out of scope.
- Worker constraints from `ARCHITECTURE.md` / `AGENTS.md` (flat `src/`, no sqlite3 on Worker,
  append-only idempotent migrations, integer cents, UUID4 hex, UTC ISO-8601 `Z`, bar scoping).
- Ambiguity → pick a default and record it under assumptions.
- Frontend specs must specify Playwright user validation and screenshot names.

## Labels

`idea` → `groom` → `spec:ready-for-review` → `spec:approved`; lanes `lane:*` come from the
issue; `risk:*` is set in the spec header and carried onto the PR; the build workflow adds
`agent:running` while working and `agent:needs-human` on failure.

## Adding more work to the queue

Good automated idea sources: docs gaps, coverage debt, TODO/FIXME sweeps, lint/type warnings,
dependency bumps, bug reports from using the live site, and follow-ups listed under "Out of
scope" in merged specs.
