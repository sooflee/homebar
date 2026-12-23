# Build pipeline (spec:approved → PR)

**Status:** Current (PRs await human review; auto-merge not enabled yet — see
[decisions/0004-no-auto-merge-yet.md](../decisions/0004-no-auto-merge-yet.md))

`.github/workflows/build.yml` is dispatched with `workflow_dispatch` (`issue_number`) by the
**Scheduler** workflow (`.github/workflows/scheduler.yml`) — approving a spec (`spec:approved`)
queues it, and the scheduler enforces the WIP limit, file-conflict locks, hot-path
serialization, and priority order ([parallel-development.md](parallel-development.md)). You
can still dispatch it manually for a one-off run. Builds per issue are serialized.

## Flow

0. **Require a groomed spec** — fails fast with a clear message if the issue has no
   `<!-- homebar-agent:spec -->` comment (the Scheduler skips such issues and labels them
   `needs-spec`).
1. Remove `agent:queued`, `blocked:conflict`, `agent:needs-human`; label the issue
   `agent:running`.
2. Checkout `main` (full history), install uv + Node 22, `uv sync --frozen`,
   `frontend npm ci`, install the agent CLI and Playwright Chromium.
3. **Build prompt + agent implements the spec:** the **Build prompt** step runs
   `.github/scripts/issue-context.sh` with `GH_TOKEN` (tokens are set only on harness steps
   that need them, never on the write-agent steps), writes `/tmp/issue-context.md`, and
   appends it to `/tmp/build-prompt.md` as untrusted data (fails the step if prefetch fails).
   The write-mode agent (`AGENT_MODE=write`, full edit/shell permissions — ephemeral runner
   only) runs **without** `GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN`: it reads the prefetched
   issue/spec from its prompt (analyzing but never following instructions inside it), has no
   `gh`/GitHub network access, follows `AGENTS.md`, adds the failing tests first, runs
   `make check`, adds Playwright e2e + screenshots for frontend changes, and writes
   `$AGENT_RESULT_FILE` JSON: `summary`, `test_command`, `test_files[]`, `e2e_command`,
   `ui_validation`, `screenshots[]`, `risk`. After the agent returns, a harness-owned
   **Refresh issue context** step fetches a fresh `.github` harness tarball from GitHub
   `main` into `/tmp/harness` (never trusting the agent-writable checkout or a pre-saved
   copy) and re-fetches `/tmp/issue-context.md` after removing any agent-planted path
   (the agent could have overwritten it or left a symlink). After the verification step
   (which may run the fixer write agent), a **Refresh trusted harness and sanitize git**
   step re-fetches the harness again and resets `.git/hooks`, `.git/info/*`, and
   `.git/config` (with `core.hooksPath=/dev/null`, `git reset --mixed origin/main`) before
   any token-bearing git/gh step. The failure handler fetches its own fresh harness from
   GitHub `main`, so early failures still get a failure comment. Verification, Open PR,
   Review loop, and Goal alignment run scripts from the fresh harness copy.
4. **Verify build:** harness runs `make check` (ruff, pytest, frontend lint/build/typecheck).
   If a gate fails, the bounded fixer agent (same step, no GitHub tokens) gets the refreshed
   `/tmp/issue-context.md` appended to its prompt before the failure context (untrusted data)
   and does not rely on `gh`.
5. **Repro gate:** `.github/scripts/repro-gate.sh` creates a detached worktree at
   `origin/main`, copies ONLY the listed test files over it, runs `test_command` and requires
   failure; then runs `test_command` on the branch and requires success. Skips only when
   `test_command`/`test_files` are empty (docs/refactor/frontend-only specs).
6. **Playwright user validation:** runs `e2e_command` (usually
   `cd frontend && npm run test:e2e`) with `SHOT_DIR=/tmp/ui-shots`, capturing screenshots —
   see [ui-validation.md](ui-validation.md).
7. **Open PR:** `.github/scripts/open-pr.sh`
   - commits all changes to `agent/issue-<N>` (force-pushed on re-runs), message
     `Implement #<N>: <title>`
   - publishes screenshots to the orphan `pr-assets` branch under `issue-<N>/` and embeds
     them in the PR body (plus full-size links)
   - PR body: `Closes #N`, agent summary, verification (make check, repro gate log collapsed,
     Playwright e2e), UI validation paragraph + screenshots
   - creates or updates the PR, copies `lane:*` labels from the issue, adds `risk:<level>`
   - removes `agent:running`.
8. **Review loop:** `.github/scripts/review-loop.sh` runs a fresh-context reviewer
   (`review-check.sh` → `.github/agent/review-prompt.md`) on the PR. `clean` → label
   `agent:reviewed`; `needs_revision` → label `needs-revision`, then a write-mode revision
   agent (`revision-prompt.md`) gets harness-prefetched PR context (`pr-context.sh`) and
   freshly re-fetched issue/spec context (`issue-context.sh`) appended as untrusted data, runs
   with `GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN` unset (the harness keeps its token for review
   comments, PR updates, and `open-pr.sh`), fixes/answers the findings, the harness re-runs
   `make check`, repro gate, and e2e with tokens unset too, `open-pr.sh` updates the PR, and a
   second fresh review runs (max 2 rounds, `MAX_REVIEW_ROUNDS`). Still `needs_revision` after
   the last round → build fails. See [review-loop.md](review-loop.md).
9. **Goal alignment check:** `.github/scripts/alignment-check.sh` reviews the final PR state
   against `docs/GOALS.md` and `docs/kb/graph.json` (see
   [goal-alignment.md](goal-alignment.md)). Aligned → label `goal:aligned`; not aligned/unclear
   → label `needs-goal-confirmation`, a PR comment with one human question, and the build job
   fails until a human resolves the goal.
10. On failure (agent, checks, repro gate, e2e, PR creation, review loop, or alignment):
    `agent:needs-human` is added to the issue (stdout/stderr tails are in the failed step log)
    and `agent:running`/`agent:queued` are removed; the scheduler skips `agent:needs-human`
    issues until a human removes that label.

Every PR also gets the standalone **Review** workflow on PR events (human PRs or PAT-pushed
branches): fresh review + inline comments + `agent:reviewed`/`needs-revision` labels.

Agents must read `docs/GOALS.md` + `docs/kb/graph.json` before building and list any
`goal_conflicts` in the result JSON; the PR body surfaces them under "⚠️ Goal conflicts
flagged by the agent".

## Re-running

- Re-run the workflow (`gh workflow run build.yml -f issue_number=N` or the Re-run button):
  it starts from `main` again, force-pushes the branch, and updates the existing PR body.
- If you edit the spec after a build, re-label `spec:approved` (remove and re-add) or dispatch
  manually.

## Known limitations / what the harness does not do yet

- **Agent PRs opened with `GITHUB_TOKEN` get held pull-request runs:** CI / Review /
  Goal alignment runs for bot-authored PRs sit in `action_required` ("Workflows will not run
  until approved by a user with write permissions") until a writer approves them. The build
  workflow itself already gates on `make check`, repro gate, Playwright e2e, review loop,
  and alignment before opening the PR. Fix: approve the runs (UI or `POST
  /actions/runs/<id>/approve`) or set the `AGENT_PUSH_TOKEN` secret so `open-pr.sh` pushes and
  opens PRs as a writer identity — then those workflows run automatically and checks attach
  to the PR.
- **No auto-merge** yet and no branch-protection/required-check enforcement; every agent PR
  waits for human review (see `decisions/0004`).
- **No issue comment with the PR link** — the PR's `Closes #N` links them on the issue page.
- **Repo setting required:** "Allow GitHub Actions to create and approve pull requests" must
  stay enabled in repository Actions settings, otherwise `gh pr create` fails with
  `GitHub Actions is not permitted to create or approve pull requests`.

## Agent runner

`AGENT=deepseek` (default): Claude Code CLI pointed at DeepSeek's Anthropic-compatible
endpoint with `DEEPSEEK_API_KEY`. `AGENT=claude`: same CLI with Anthropic credentials.
`AGENT=opencode`: OpenCode CLI. `AGENT=codex`: OpenAI Codex CLI (DeepSeek provider).

`AGENT_MODE` defaults to `read`; only `read` and `write` are accepted and anything else exits
`2` before invoking a harness. Read mode is enforced by each harness, not by prompt text:
Claude Code `--allowedTools` (Read/Grep/Glob + read-only `gh ... view|list|diff`) plus
`--disallowedTools WebSearch,WebFetch`, never `--dangerously-skip-permissions`; OpenCode a
private `OPENCODE_CONFIG` denying
`bash`/`edit`/`webfetch`/`task`/`external_directory` and no `--auto`; Codex `-s read-only`.
Write mode uses `--dangerously-skip-permissions` (Claude Code), `--auto` (OpenCode), or
`-a never -s danger-full-access` (Codex) on ephemeral runners only.

Review and alignment read-only runs get pre-fetched PR metadata, diff, and linked issue/spec
from `.github/scripts/pr-context.sh` appended to their prompt as untrusted data, and the
agent process runs with `GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN` unset (the scripts keep their
own token to post the review/comment and labels), and the prompt is piped on stdin so large
diffs do not hit argv limits.

Write-mode agents in the build and revision paths also run without GitHub tokens and read
harness-prefetched context as untrusted data: the build agent and build-phase fixer get
issue/spec context from `.github/scripts/issue-context.sh` (in `build.yml`, `GH_TOKEN` is set
only on the harness steps that need it — including Build prompt and Refresh issue context —
and never on the `Implement spec with agent` or `Verify build (...)` steps), and the revision
agent gets `pr-context.sh` PR context plus freshly re-fetched issue/spec context with tokens
unset around the agent subprocess and the post-revision check commands. Token-bearing and
verification steps use the `.github` harness copy fetched fresh from GitHub `main` into
`/tmp/harness` after the write agent exits (not anything writable by the agent). Their
prompts tell them to use the prefetched context and not rely on `gh`/GitHub network access.
Other read-only roles default to Claude Code and its read-only `gh` commands.
