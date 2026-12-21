# 0007 — Fresh reviewer loop with revision rounds (ponytail-informed)

**Status:** Accepted (2026-12-21)

## Context

Build agents can produce green PRs that still have bugs, missing tests, security holes, or
unnecessary code. The owner asked for "actual work, not busywork" referencing
[DietrichGebert/ponytail](https://github.com/dietrichgebert/ponytail) and for an organized
agent roster. Alignment already gates direction; CI and the repro gate/Playwright check
mechanics. What was missing is a craft review before a human looks at the PR.

## Decision

1. **Reuse-first ladder** (from ponytail) is now a section in `AGENTS.md` and referenced by
   build/groom/review prompts: does it need to exist? → already in codebase? → stdlib? →
   native platform? → installed dependency? → one line? → only then the minimum + a small
   test for risky logic. Never cut validation, error handling, security, accessibility.
2. **Fresh reviewer** (`.github/agent/review-prompt.md`, `.github/scripts/review-check.sh`):
   read-only agent with no chat history reviews the PR diff + surrounding code + linked
   spec + `AGENTS.md`; outputs strict JSON (`verdict`: clean / needs_revision / blocked,
   `findings[]` with severity/category/title/file/line/body). The harness validates the JSON
   (one repair retry), maps findings to valid new-file diff lines for **inline PR review
   comments** via the reviews API (fallback: PR comment), upserts nothing (each round is a
   new review), and sets labels: `agent:reviewed` (clean, exit 0) or `needs-revision`
   (must_fix, exit 1); `blocked` → `agent:needs-human`, exit 2.
3. **Review loop in `build.yml`** (`.github/scripts/review-loop.sh`): after PR creation, run
   review round 1; if `needs_revision`, a write-mode **revision agent**
   (`.github/agent/revision-prompt.md`) fixes/answers findings, updates the result JSON and
   screenshots, the harness re-runs `make check`, repro gate, and e2e, then `open-pr.sh`
   updates the PR; review round 2; still failing → build job fails (issue gets
   `agent:needs-human`, PR keeps `needs-revision`). Goal alignment runs after the review loop
   on the final PR state.
4. **Standalone `Review` workflow** (`.github/workflows/review.yml`) runs the same
   `review-check.sh` on every PR event (opened/synchronize/reopened/ready_for_review) or
   manual dispatch. It copies the harness from `main` before checking out the PR head so old
   PR branches still get the current reviewer.
5. **Division of labour:** Alignment = direction/goals; Reviewer = bugs/security/tests/
   reuse/minimalism/spec fidelity; CI/repro gate/Playwright = mechanical verification; humans
   = merge (until low-risk auto-merge is enabled).

## Alternatives considered

- Human-only review — doesn't scale toward 20 PRs/day and misses mechanical issues.
- Let the builder self-review in the same context — weak; the decision is to use a fresh
  context without builder history.
- Block the PR on every `should_fix`/nit — too noisy; only `must_fix` blocks, the rest is
  listed for author/human.
- Posting only a single PR comment — inline comments on diff lines are much easier to act on;
  implemented with diff-line validation and a comment fallback.

## Consequences

- Each agent PR costs 1 extra read-only reviewer call minimum, up to 2 reviews + 1 revision
  when findings arise.
- A fresh reviewer can produce false positives; the revision agent is instructed to fix or
  explain (not blindly comply), and humans remain the final gate.
- `needs-revision` is a blocking label; when branch protection is enabled, the `Review`
  workflow run should be a required check (for PAT/App-pushed PRs).
- Prompt/schema changes must keep `review-prompt.md` and `review-check.sh` parser in sync.
