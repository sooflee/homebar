# Spec: <short title>

- Issue: #<number>
- Goals: <goal ids from docs/GOALS.md this spec serves, e.g. G1, G6>
- Lane: bug | test | docs | deps | feature | refactor
- Risk: low | med | high
- Size budget: S (<150 LOC) | M (<300 LOC) | L (must be split before building)
- Touches: <paths / modules likely to change>

## Problem

<What is wrong or missing, and why it matters. Two to five sentences.>

## Current behavior & reproduction

<For bugs: exact command(s) / test that FAIL on main today, and the observed result.
For non-bug lanes: "n/a — <why>" and describe the check that demonstrates the change.>

## Desired behavior

<Observable behavior after the change: endpoints, status codes, payload fields, UI states,
edge cases and error cases. Be concrete enough that two people would build the same thing.>

## Acceptance criteria

- [ ] <Observable criterion tied to a command or test>
- [ ] <...>

## Test plan (fail-before / pass-after)

- New or changed tests: <files and test names>
- Command: `<e.g. uv run pytest tests/test_x.py -q>` / `<frontend command>`
- Fails before because: <reason>
- Passes after because: <reason>
- Other checks: `make check`

## UI validation (frontend changes only)

<If this spec touches frontend/: the Playwright e2e spec file(s) to add/update under
frontend/e2e/, the user-level flow they exercise (navigate, click, assert by role/text), and
the screenshot file names to capture with `screenshot(page, "<name>.png")` (saved when
SHOT_DIR is set and published to the PR). Demo data comes from scripts/seed_demo.py, e.g.
`/b/demo-bar`. Otherwise write "n/a — no frontend changes".>

## Scope

In scope:
- <...>

Out of scope:
- <... explicit non-goals, follow-up issues to open later>

## Open questions / assumptions

- <Defaults chosen where the idea was ambiguous.>
- <If the idea serves no goal in docs/GOALS.md, conflicts with a non-goal, or needs a new
  goal: say so here and recommend human confirmation. Never invent a goal.>
