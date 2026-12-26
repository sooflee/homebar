# 0012 — Bounded Fixer agent for failing GitHub checks

**Status:** Accepted (2026-12-21)

## Context

The owner asked what happens when GitHub checks fail and whether an agent fixes them. Before
this change: only the review loop inside `build.yml` auto-revised; red standalone CI or
`needs-revision` Review runs on open PRs sat until a human acted; build-phase `make check` /
repro / e2e failures went straight to `agent:needs-human`; CI red on main had no fixer.

## Decision

1. **Build-phase verification with bounded auto-fix** — `.github/scripts/verify-with-fix.sh`
   (used by `build.yml`) runs `make check` → repro gate → Playwright e2e; on failure a
   write-mode fixer agent (`.github/agent/fix-prompt.md`) gets the failure tail, repairs the
   root cause, updates `$AGENT_RESULT_FILE` when needed, and gates are re-run; max
   `FIX_MAX_ATTEMPTS` 2 attempts, then the build fails → `agent:needs-human` on the issue.
2. **PR fixer workflow** — `.github/workflows/fix.yml` on `workflow_run` failure of CI or
   Review (pull_request events) and manual `workflow_dispatch` (+`force`). It:
   - skips forks/closed PRs; never touches Goal alignment failures (human goal decisions);
   - caps at **2 attempts per PR** using marker comments `<!-- homebar-agent:fix -->`, then
     posts a one-time `fix-exhausted` comment and labels the PR `agent:needs-human`;
   - runs the staged pipeline in `.github/scripts/fix-checks.sh`: token-bearing `prepare`
     pre-fetches untrusted context and packages the trusted harness; tokenless `agent`
     (`contents: read`, model credentials only) runs the write-mode fixer; tokenless
     `verify` runs `make check` + `npm --prefix frontend run test:e2e` (and rebases/re-verifies
     if the branch moved); token-bearing `publish` validates artifacts, refuses to push if the
     branch moved after verification, and pushes with `PUSH_TOKEN` / secret `AGENT_PUSH_TOKEN`
     (since 3778ccc) so CI + Review re-run automatically;
   - if checks still fail or nothing changed, resets the tree (no broken push), comments, and
     labels `agent:needs-human`.
3. **Prompt guardrails** (`.github/agent/fix-prompt.md`): fix only failing checks / `must_fix`
   findings within the PR's scope; reuse ladder; no new features/deps; never weaken or skip
   tests/checks; no goal edits; don't touch hot files unless the failure is about an edit the
   PR already made; if unfixable, revert and explain so a human takes over.
4. **Docs**: KB `workflow/fixer-agent.md`, `HUMAN.md` §4E, operations table, glossary, graph.

## Alternatives considered

- Reusing the build workflow to rebuild on every red check — expensive, force-pushes over the
  PR, loses history; fixer makes targeted commits instead.
- Unbounded auto-fix loops — rejected: bot pushes retrigger CI, so a cap per PR is essential.
- Auto-fixing Goal alignment failures — rejected: alignment needs a human goal decision.

## Consequences

- Red test/lint/e2e/review failures on agent PRs usually self-heal within 1–2 fixer commits.
- Each failure trigger costs up to 2 fixer calls + runner setup, bounded; a stuck PR ends
  with `agent:needs-human` and one exhausted/stuck comment instead of looping.
- Requires `AGENT_PUSH_TOKEN`; without it `publish` fails when it tries to push (and
  GITHUB_TOKEN PRs still sit in `action_required` for standalone checks).
- CI failures on `main` and Goal alignment remain human territory.
- **Update (2026-12-26, issue #241):** the PR fixer is split across `prepare` (token-bearing
  reads/attempt-cap), `agent` + `verify` (tokenless, `contents: read`, prefetched context
  artifact), and `publish` (token-bearing commit/push/comments), so prompt-injected PR
  content never reaches a process with `AGENT_PUSH_TOKEN`.
