# Review loop: fresh reviewer + revision rounds

**Status:** Current

Every PR gets a **fresh-context reviewer** focused on craft (bugs, security, missing tests,
reuse/minimalism, spec fidelity). Goal/direction alignment stays with
[goal-alignment.md](goal-alignment.md); mechanical checks stay with CI. The review loop adds
the "second pair of eyes" a senior dev gives before a PR reaches a human.

## Components

| Piece | Path | Role |
|---|---|---|
| Reviewer prompt | `.github/agent/review-prompt.md` | Fresh reviewer: reads PR diff + surrounding files + spec + rules; outputs strict JSON verdict + findings |
| Reviewer script | `.github/scripts/review-check.sh` | Runs the reviewer read-only, validates/retries JSON, posts a GitHub PR review (inline comments on diff lines + summary), saves result JSON, sets labels, exits 0/1/2 |
| Revision prompt | `.github/agent/revision-prompt.md` | Write-mode agent that fixes must_fix / addresses should_fix from the reviewer's findings |
| Review loop | `.github/scripts/review-loop.sh` | Used by `build.yml`: `review <round>` runs a fresh reviewer and (when needs_revision and rounds remain) writes revision prompt/context artifacts; `revise` runs the tokenless write-mode revision agent from those artifacts |
| Standalone workflow | `.github/workflows/review.yml` | Fresh review on every PR (`opened/synchronize/reopened/ready_for_review`) or `workflow_dispatch` with `pr_number`; runs harness from main against the PR head |

## What the reviewer checks

- **Bugs/correctness** — logic, unhandled errors, edge cases, broken callers outside the diff,
  HTTP status codes, data loss.
- **Security/trust boundaries** — authz holes, bar isolation (cross-bar reads/writes, other
  guests' orders), client-controlled prices/totals, SQL injection (`?` params), secret leaks,
  cookie flags.
- **Tests** — missing tests for risky logic (branch/loop/parser/money/security), tests that
  don't fail before the fix, weakened tests, spec test-plan gaps, missing Playwright e2e for
  frontend changes.
- **Reuse-first ladder (ponytail)** — unnecessary code/deps/abstractions/duplicated helpers;
  points to existing helpers/stdlib/platform features. *Lazy about the solution, never about
  safety.*
- **Rule compliance** — flat `src/`, domain routers, Worker-safe imports, auto-routed pages +
  own CSS, timestamped migrations, no edits to hot files unless the spec says so.
- **Not in scope:** style preferences, praise, feature requests, scope expansion, goal
  judgements (Alignment handles those).

## Verdicts, labels, and exit codes

| Verdict | Condition | Labels | `review-check.sh` exit |
|---|---|---|---|
| `clean` | no `must_fix` findings (optional `should_fix`/`nit` still listed) | +`agent:reviewed`, −`needs-revision` | 0 |
| `needs_revision` | ≥1 `must_fix` finding | +`needs-revision`, −`agent:reviewed` | 1 |
| `blocked` | diff empty/unreadable | +`agent:needs-human` | 2 |

A `must_fix` finding is a real bug/security issue, a broken caller, a violated hard rule,
missing tests for risky logic, an unmet spec acceptance criterion, or unrequested scope
creep/new dependency/dead code. `should_fix`/`nit` never block.

## How findings are posted

- `findings[]` entries: `severity`, `category`, `title`, `file`, `line`, `body` (what the code
  does / what goes wrong / how to fix / what happens if skipped).
- `review-check.sh` parses the PR's file patches to find new-file line numbers present in the
  diff; findings with a valid `file`+`line` become **inline review comments** in a
  `POST /pulls/{n}/reviews` review (event `COMMENT`, body = summary + findings overview). If
  the review API call fails, it falls back to a single PR comment with all details.
- Result JSON is saved to `$REVIEW_RESULT_FILE` (`/tmp/review-result.json`).

## Revision loop in `build.yml`

Order after PR creation: **review loop → goal alignment check → mark issue done**. Each stage
runs in its own job so no write agent shares a runner with GitHub tokens:

1. `publish` (token-bearing) opens the PR as a **draft** with `open-pr.sh` (so standalone
   CI/Review/Alignment/Fix checks wait for the final head) and runs `review-loop.sh review 1`
   (`review-check.sh` → fresh reviewer, using `AGENT_REVIEW` harness vars).
2. Clean → label `agent:reviewed` and continue to alignment.
3. If `needs_revision` and rounds remain: `publish` writes the revision prompt
   (`revision-prompt.md` + findings JSON) and fresh PR/issue context (`pr-context.sh` +
   `issue-context.sh`) as artifacts, plus `review-result`, and sets `needs_revision=true`.
4. `revision` (separate tokenless job, `contents: read`, fresh runner, no
   `GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN`) downloads the verified workspace + prompt/context
   artifacts, runs the write-mode revision agent (`review-loop.sh revise`), and uploads
   `revised-workspace` + `revised-runtime`.
5. `verify_revision` (separate tokenless job) downloads the revised workspace + harness +
   issue context and runs `verify-with-fix.sh` (`make check`, repro gate, Playwright e2e,
   bounded fixer), uploading `final-workspace` + `final-runtime`.
6. `update_review` (token-bearing) applies the final workspace, runs `open-pr.sh` to
   commit/push/update the PR body and screenshots, then runs `review-loop.sh review 2`.
   Clean → done. Still `needs_revision` after `MAX_REVIEW_ROUNDS` (2) → job fails, issue gets
   `agent:needs-human`, PR keeps `needs-revision` + review comments for a human.
7. Then `alignment` (token-bearing) runs the goal alignment check against the final PR state
   (main's goals + graph) and marks the issue done.
8. `mark_ready` flips the draft PR to ready (even after a failed review round, for humans).

The standalone `.github/workflows/review.yml` skips drafts (`pull_request.draft != true`) and
runs a fresh reviewer once on final PR events (`ready_for_review` / later synchronize).

## Changing the prompts

- Keep the reviewer prompt read-only/news-focused: it must never edit files, post comments
  itself, or ask for new features.
- The JSON schemas are enforced by `review-check.sh` (field/verdict validation + one retry
  with a repair prompt on invalid JSON). If you add fields, update the parser and the
  renderer in the same change.
- Budget: reviewer + revision rounds are extra LLM calls per PR (2–3 calls typical).

## Ponytail lineage

The reuse-first ladder, the fresh-reviewer-with-inline-comments loop, and the "never merge"
stance are adapted from [DietrichGebert/ponytail](https://github.com/dietrichgebert/ponytail)
(MIT) — see decision
[0007-review-loop.md](../decisions/0007-review-loop.md).
