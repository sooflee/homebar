# Fixer agent (bounded auto-repair of failing checks)

**Status:** Current

When a check fails, two bounded loops let a write-mode **fixer agent** repair it before a
human is pulled in. The fixer is deliberately narrow: fix the root cause of the failing
check(s) / `must_fix` review findings inside the PR's scope, verify locally, and only then
push. No features, no new dependencies, never weaken tests or skip checks, never touch goals.

## 1. Build-phase fixer (inside `build.yml`, before a PR exists)

`.github/scripts/verify-with-fix.sh` runs in the **tokenless** `verify` and `verify_revision`
jobs (fresh runners, `contents: read`, no `GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN` in any step
env; only model credentials):

1. Fails closed if the artifact-fetched issue/spec context is missing, validates
   `$AGENT_RESULT_FILE` JSON, then runs `make check` → repro gate (`repro-gate.sh`) →
   Playwright e2e (`e2e_command`).
2. If validation or any gate fails, a write-mode fixer agent (`.github/agent/fix-prompt.md`,
   phase "build verification, before the PR exists") gets the prefetched
   `/tmp/issue-context.md` appended before the failure-log tail in its prompt (including
   malformed-JSON parse errors), marked as untrusted data. The fixer subprocess runs with
   `GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN` unset (they are not present in the job at all;
   network egress is not sandboxed) and its prompt tells it to use the prefetched context and
   not rely on `gh`. It fixes the root cause, updates `$AGENT_RESULT_FILE` if
   tests/commands/screenshots changed, and leaves the working tree ready.
3. Gates re-run. Repeat up to `FIX_MAX_ATTEMPTS` (default **2**).
4. All green → the job uploads `verified-workspace` + `verified-runtime` (or
   `final-workspace` + `final-runtime` after a review revision) for the token-bearing
   `publish`/`update_review` job to apply and open/update the PR. Still failing after 2
   attempts → job fails → `notify_failure` adds `agent:needs-human` (human inspects the run
   log).

So simple lint/type/test/e2e/repro breakages self-heal during the build without a human
round-trip; the PR still goes through the fresh reviewer and alignment gates.

## 2. PR fixer (`Fix checks` workflow → `.github/scripts/fix-checks.sh`)

Triggers:
- `workflow_run` completed with `conclusion == failure` for **CI** or **Review** on a
  `pull_request` event; or
- manual `workflow_dispatch` with `pr_number` (+ optional `force=true` to ignore the cap).

It **skips** forks, closed PRs, anything without an open PR, and **stale triggers** where
the PR branch head (`headRefOid`) no longer matches `FAILED_SHA` from the failed run (another
workflow already pushed a new commit); it **never** acts on Goal alignment failures (those
need a human goal decision).

Flow:
1. Resolves the PR (by `HEAD_BRANCH` or `pr_number`), its branch, and linked issue (`Closes #N`
   or `agent/issue-N`).
2. **Attempt cap:** counts prior fix comments (`<!-- homebar-agent:fix -->`). If
   `>= MAX_FIX_ATTEMPTS` (default **2** per PR), it posts a one-time
   `<!-- homebar-agent:fix-exhausted -->` comment, adds **`agent:needs-human`** to the PR, and
   stops (no push → no new CI run → no loop).
3. Acts as the writer identity: `GH_TOKEN=$PUSH_TOKEN` (secret `AGENT_PUSH_TOKEN`), unsets
   checkout's bot auth header, checks out the PR branch, refreshes deps.
4. Builds a context file: for CI failures the tail of `gh run view <id> --log-failed`; for
   Review (or manual) also the PR's inline review comments + latest fresh-review summary.
5. Runs the write-mode fixer (`.github/agent/fix-prompt.md`, phase "pull request repair"),
   then verifies locally: `make check` + `npm --prefix frontend run test:e2e`.
6. If checks pass **and** there are changes: commits (`Auto-fix failing checks for PR #N
   (attempt N)`) and pushes to the PR branch with the PAT → CI + Review re-run automatically.
   Before each push it fetches the latest branch head, rebases the local commit if another
   workflow (conflict repair, review-loop revision, earlier fixer) moved the branch,
   re-runs \`make check\` + Playwright e2e on the combined tree, and retries up to 3 times. Posts `### Auto-fix attempt N` with the fixer's summary + pushed SHA.
7. If checks still fail, the fixer changed nothing, or the push was rejected after retries:
   resets the tree (nothing broken is pushed), posts the attempt comment (with local check
   tail), adds **`agent:needs-human`** to the PR, and exits 0.

Manual retry / override after a human looks:

```sh
gh workflow run fix.yml -R sooflee/homebar -f pr_number=22 -f force=true
```

## Labels & signals

- PR `agent:needs-human` — auto-fix gave up or attempts exhausted; human should read the
  `Auto-fix attempt` / `Auto-fix stopped` comments and the failing run logs.
- Issue `agent:needs-human` — build-phase fixer failed after 2 attempts (or any other build
  step failed); see `HUMAN.md` §4E.
- `needs-revision` — fresh reviewer's must-fix findings; the PR fixer picks the PR up from the
  failed Review run, fixes/answers them, verifies, pushes, and Review re-runs.

## Guardrails

- The build-phase fixer write agent runs in a tokenless, read-only-permission job with GitHub
  tokens absent and consumes only harness-prefetched untrusted context (network egress is not
  sandboxed). Review/alignment harnesses keep their own token in `publish`/`update_review`/
  `alignment` jobs and also strip it from the read-only agent process. The PR fixer
  (`fix-checks.sh`) keeps its token and uses `gh` for PR/issue context. The review-loop
  revision agent runs in its own tokenless `revision` job with fresh PR/issue context and
  findings supplied as artifacts from the preceding token-bearing job.
- Max **2** auto-fix attempts per PR (fix comments) and 2 per build verification; manual
  `force=true` is the only way past it and is human-triggered.
- Only pushes when `make check` + Playwright e2e pass locally; failed attempts discard the
  working tree.
- Requires `AGENT_PUSH_TOKEN` (writer PAT) so pushes re-trigger CI/Review; without it the
  workflow fails fast.
- Goal alignment failures are never auto-fixed.
- Concurrency group `fix-<branch|pr>` serializes fixers per PR.

## Cost / limits

- Each failed check trigger costs up to 2 fixer calls + setup (~2–4 min). It's bounded, so a
  red PR settles at one exhausted comment + `agent:needs-human` instead of looping.
- A human can always take over: fix locally and push, or re-run with `force=true`.
