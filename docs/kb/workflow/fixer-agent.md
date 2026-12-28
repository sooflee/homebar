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

It **skips** forks, closed PRs, draft PRs (unless manually forced), anything without an open
PR, and **stale triggers** where the PR branch head (`headRefOid`) no longer matches
`FAILED_SHA` from the failed run (another workflow already pushed a new commit); it **never**
acts on Goal alignment failures (those need a human goal decision).

The workflow is split into four jobs so the prompt-injected PR content and write-mode agent
never run with a GitHub token (same boundary as #161):

1. **`prepare` (token-bearing, `fix-checks.sh prepare`):** resolves the PR (by `HEAD_BRANCH`
   or `pr_number`), its branch, and linked issue (`Closes #N` or `agent/issue-N`); enforces the
   attempt cap by counting prior fix comments (`<!-- homebar-agent:fix -->`). If
   `>= MAX_FIX_ATTEMPTS` (default **2** per PR), it posts the one-time
   `<!-- homebar-agent:fix-exhausted -->` comment + **`agent:needs-human`** label and stops.
   Otherwise it pre-fetches the PR metadata/diff/linked issues (`pr-context.sh`), issue/spec
   context (`issue-context.sh`), failed job log tail (`gh run view --log-failed`), and
   reviewer inline comments/summary into an untrusted context artifact, and packages the
   trusted harness from the dispatched run commit (`$GITHUB_SHA`). It never runs the agent or
   checks.
2. **`agent` (tokenless, `contents: read`, model credentials only; `fix-checks.sh agent`):**
   installs the agent CLI from the trusted main harness before checking out the PR head
   read-only, applies the untrusted context artifact, and runs the write-mode fixer
   (`.github/agent/fix-prompt.md`, phase "pull request repair") with
   `GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN` unset. The prompt treats all pre-fetched context as
   untrusted data and tells the agent it has no `gh` access. Packages `fixed-workspace` +
   `agent-runtime` (summary/rc/stderr).
3. **`verify` (tokenless, `contents: read`; `fix-checks.sh verify`):** applies the validated
   `fixed-workspace` artifact over a read-only checkout of the PR head and runs `make check` +
   `npm --prefix frontend run test:e2e`. If the branch moved meanwhile it rebases the local
   changes (no push) and re-runs the gates; a rebase conflict or failing checks produces a
   failure runtime artifact, never a push. Only all-green runs upload `verified-workspace`.
4. **`publish` (token-bearing, `fix-checks.sh publish`):** validates/extracts the
   `agent-runtime` and `verify-runtime` artifacts and validates/applies the
   `verified-workspace` artifact (strips `.git`/symlinks via `validate_artifact_tar.py`),
   refuses to push if the branch moved after verification (fails closed when the verified
   base SHA or staging workspace is missing), commits
   (`Auto-fix failing checks for PR #N (attempt N)`) and pushes to the PR branch with the
   writer PAT → CI + Review re-run automatically. Posts `### Auto-fix attempt N` with the
   fixer's summary + pushed SHA. If the agent errored or verification failed it posts the
   bounded failure/agent-error comment (with check tail), adds **`agent:needs-human`**, and
   pushes nothing. It never runs the agent or untrusted build/test commands.

Manual retry / override after a human looks:

```sh
gh workflow run fix.yml -R sooflee/opentap -f pr_number=22 -f force=true
```

## Labels & signals

- PR `agent:needs-human` — auto-fix gave up or attempts exhausted; human should read the
  `Auto-fix attempt` / `Auto-fix stopped` comments and the failing run logs.
- Issue `agent:needs-human` — build-phase fixer failed after 2 attempts (or any other build
  step failed); see `HUMAN.md` §4E.
- `needs-revision` — fresh reviewer's must-fix findings; the PR fixer picks the PR up from the
  failed Review run, fixes/answers them, verifies, pushes, and Review re-runs.

## Guardrails

- The build-phase fixer and PR fixer write agents run in tokenless, read-only-permission jobs
  with GitHub tokens absent and consume only harness-prefetched untrusted context (network
  egress is not sandboxed). Review/alignment harnesses keep their own token in `publish`/
  `update_review`/`alignment` jobs and also strip it from the read-only agent process. The PR
  fixer's token-bearing `prepare` job does the `gh` reads and attempt-cap comment; its
  token-bearing `publish` job only applies the verified workspace, pushes, and comments. The
  review-loop revision agent runs in its own tokenless `revision` job with fresh PR/issue
  context and findings supplied as artifacts from the preceding token-bearing job.
- Max **2** auto-fix attempts per PR (fix comments) and 2 per build verification; manual
  `force=true` is the only way past it and is human-triggered.
- Only pushes when `make check` + Playwright e2e pass locally in the tokenless `verify` job;
  failed attempts discard the working tree. If the branch moves after verification and
  before publish, nothing is pushed and the PR is flagged `agent:needs-human`.
- Requires `AGENT_PUSH_TOKEN` (writer PAT) so pushes re-trigger CI/Review; without it
  `publish` fails when it tries to push (after any agent/verify run), and no failure comment
  or label can be posted because the writer token is absent.
- Agent and verify jobs avoid shared npm/Playwright caches because they check out untrusted
  PR content; their dependency setup is tolerant so the fixer can still run when a PR's
  lockfiles are out of sync or a registry call fails.
- Goal alignment failures are never auto-fixed.
- Concurrency group `fix-<branch|pr>` serializes fixers per PR.

## Cost / limits

- Each failed check trigger costs up to 2 fixer calls + setup (~2–4 min). It's bounded, so a
  red PR settles at one exhausted comment + `agent:needs-human` instead of looping.
- A human can always take over: fix locally and push, or re-run with `force=true`.
