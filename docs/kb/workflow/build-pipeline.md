# Build pipeline (spec:approved → PR)

**Status:** Current (Merge gate auto-merges `risk:low` and small non-protected `risk:med`
PRs with `agent:reviewed` + `goal:aligned` + all checks green; high/oversized/protected PRs
await human review — see [decisions/0015-merge-gate-pm-metrics.md](../decisions/0015-merge-gate-pm-metrics.md)
and `scripts/merge_policy.py`)

`.github/workflows/build.yml` is dispatched with `workflow_dispatch` (`issue_number`) by the
**Scheduler** workflow (`.github/workflows/scheduler.yml`) — approving a spec (`spec:approved`)
queues it, and the scheduler enforces the WIP limit, file-conflict locks, hot-path
serialization, and priority order ([parallel-development.md](parallel-development.md)). You
can still dispatch it manually for a one-off run. Builds per issue are serialized.

## Job layout and trust boundary

Write-mode agents (implementation, build-phase fixer, review revision) must never share a
runner or process tree with GitHub tokens. The workflow is split into jobs:

| Job | Tokens / permissions | Role |
|---|---|---|
| `prepare` | `contents: read`, `issues: write`; `GH_TOKEN` on its steps | Require groomed spec, mark issue `agent:running`, package `.github` harness at `$GITHUB_SHA` + write issue/spec context (`issue-context.sh`) as artifacts |
| `implement` | `contents: read`; **no GitHub token env** | Download harness + issue context, run write-mode implementation agent, upload workspace + runtime artifacts |
| `verify` | `contents: read`; **no GitHub token env** | Download artifacts, run `verify-with-fix.sh` (bounded fixer + gates), upload verified workspace + runtime artifacts |
| `publish` | `contents: write`, `issues: write`, `pull-requests: write` | Apply verified workspace to a fresh checkout, sanitize git, run `open-pr.sh`, run review round 1; package revision artifacts if needed |
| `revision` | `contents: read`; **no GitHub token env** | Download verified workspace + revision prompt/findings/fresh PR/issue context artifacts, run write-mode revision agent |
| `verify_revision` | `contents: read`; **no GitHub token env** | Download revised workspace + harness + issue context, run `verify-with-fix.sh` again |
| `update_review` | `contents: write`, `issues: write`, `pull-requests: write` | Apply final verified workspace, run `open-pr.sh` update, run review round 2 |
| `alignment` | `contents: read`, `issues: write`, `pull-requests: write` | Run `alignment-check.sh` from trusted harness (using `AGENT_ALIGNMENT` harness vars), mark issue done |
| `mark_ready` | `contents: read`, `pull-requests: write`; `AGENT_PUSH_TOKEN` on its step | `if: always()` — mark a draft PR ready once the build/review loop finishes or is cancelled so standalone CI/Review/Alignment run once on the final head; fails loudly if a PR is draft without the writer PAT |
| `notify_failure` | `actions: read`, `contents: read`, `issues: write` | On any stage failure (`if: always() && contains(needs.*.result, 'failure')`): add `agent:needs-human`, fetch fresh harness from `tarball/$GITHUB_SHA`, upsert deduped failure comment |
| `nudge` | `actions: write` | Always nudge the Scheduler to free the WIP slot |

Token-bearing jobs (`publish`, `update_review`, `alignment`) never execute untrusted
build/test commands; they only run trusted harness scripts (`open-pr.sh`, `review-check.sh`,
`alignment-check.sh`) after applying the artifact workspace to a fresh checkout and sanitizing
git metadata. `publish` and `update_review` install the agent CLI while the checkout is still
the trusted `main` tree — before applying any agent-controlled workspace files — so a planted
`package.json`/`.npmrc` cannot influence `npm install`. `prepare` also packages
`scripts/merge_policy.py` in the trusted harness and token-bearing jobs point
`open-pr.sh`'s `MERGE_POLICY_SCRIPT` at that copy, so risk-tier evaluation never executes
workspace code. They set `PYTHONSAFEPATH=1` so repo files cannot shadow Python stdlib
modules, and `alignment` runs `gh auth setup-git` before fetching `origin/main`.

## Flow

0. **Require a groomed spec** (`prepare`) — fails fast with a clear message if the issue has no
   `<!-- homebar-agent:spec -->` comment (the Scheduler skips such issues and labels them
   `needs-spec`). Remove `agent:queued`, `blocked:conflict`, `agent:needs-human`; label the
   issue `agent:running` (add `agent:running` before removing `agent:queued`).
1. **Prepare artifacts** (`prepare`) — check out `main` at `$GITHUB_SHA`, tar `.github` into
   the `harness` artifact, run `.github/scripts/issue-context.sh` with `GH_TOKEN` to write the
   `issue-context` artifact (untrusted data, fails closed on prefetch error).
2. **Implement** (`implement`, tokenless) — check out `main` at `$GITHUB_SHA`, install uv +
   Node 22, `uv sync --frozen`, `frontend npm ci`, agent CLI and Playwright Chromium. Build
   the prompt from harness `agent/build-prompt.md` + the prefetched issue context, then run
   the write-mode agent (`AGENT_MODE=write`, full edit/shell permissions on an ephemeral
   runner) with **no** `GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN` — only model credentials
   (`DEEPSEEK_API_KEY`/`ANTHROPIC_API_KEY`/`CLAUDE_CODE_OAUTH_TOKEN`). It follows `AGENTS.md`,
   adds failing tests first, runs `make check`, adds Playwright e2e + screenshots for frontend
   changes, and writes `$AGENT_RESULT_FILE` JSON: `summary`, `test_command`, `test_files[]`,
   `e2e_command`, `ui_validation`, `screenshots[]`, `risk`, `goal_conflicts`. The job uploads
   the workspace (excluding `.git`, `node_modules`, `.venv`, build caches) and a runtime
   artifact (`agent-result.json` + `ui-shots`) — never the runner's git metadata or tokens.
3. **Verify build** (`verify`, tokenless) — fresh runner/checkout; apply the workspace +
   runtime artifacts, download the harness and issue context, and run
   `verify-with-fix.sh`: validates `$AGENT_RESULT_FILE`, runs `make check`, the repro gate,
   and Playwright e2e; on failure the bounded fixer agent (tokenless) gets the prefetched
   context before the failure log and gates re-run (up to 2 attempts). Uploads
   `verified-workspace` + `verified-runtime` (agent result, screenshots, repro log).
4. **Repro gate:** `.github/scripts/repro-gate.sh` creates a detached worktree at
   `origin/main`, copies ONLY the listed test files over it, runs `test_command` and requires
   failure; then runs `test_command` on the branch and requires success. Skips only when
   `test_command`/`test_files` are empty (docs/refactor/frontend-only specs).
5. **Playwright user validation:** runs `e2e_command` (usually
   `cd frontend && npm run test:e2e`) with `SHOT_DIR=/tmp/ui-shots`, capturing screenshots —
   see [ui-validation.md](ui-validation.md).
6. **Publish PR** (`publish`, token-bearing) — fresh checkout + apply `verified-workspace` /
   `verified-runtime`; sanitize `.git/hooks`, `.git/info/*`, `.git/config` (with
   `core.hooksPath=/dev/null`); run `open-pr.sh`:
   - commits all changes to `agent/issue-<N>` (force-pushed on re-runs), message
     `Implement #<N>: <title>`
   - publishes screenshots to the orphan `pr-assets` branch under `issue-<N>/` and embeds
     them in the PR body (plus full-size links)
   - PR body: `Closes #N`, agent summary, verification (make check, repro gate log collapsed,
     Playwright e2e), UI validation paragraph + screenshots
   - with `AGENT_PUSH_TOKEN`, creates the PR as a **draft** (or converts an existing ready PR
     back to draft before pushing) and copies `lane:*` labels/`risk:<level>`; draft keeps
     standalone CI/Review/Alignment/Fix checks from running on intermediate
     publish/revision pushes. Without the PAT, keeps the legacy non-draft behavior (workflows
     are already held in `action_required` for GITHUB_TOKEN-created PRs)
   - removes `agent:running`.
7. **Review round 1** (`publish`, token-bearing) — `review-loop.sh review 1` runs a
   fresh-context reviewer (`review-check.sh` → `.github/agent/review-prompt.md`) using the
   same `AGENT_REVIEW`/`AGENT_MODEL_REVIEW` harness vars as the standalone Review workflow. `clean` →
   label `agent:reviewed` and continue to alignment. `needs_revision` → label
   `needs-revision`; the harness writes `revision-prompt`, `revision-context` (fresh PR/issue
   context from `pr-context.sh` + `issue-context.sh`), and `review-result` artifacts and sets
   `needs_revision=true`.
8. **Revision + verify** (`revision` / `verify_revision`, tokenless) — only when
   `needs_revision=true`: a fresh runner downloads the verified workspace + revision
   artifacts, runs the write-mode revision agent (`revision-prompt.md` + findings + fresh
   context) with GitHub tokens unset, uploads `revised-workspace` + `revised-runtime`; then a
   separate tokenless job runs `verify-with-fix.sh` and uploads `final-workspace` +
   `final-runtime`.
9. **Update PR + review round 2** (`update_review`, token-bearing) — applies the final
   workspace/runtime, runs `open-pr.sh`, then `review-loop.sh review 2`. Clean → proceed;
   still `needs_revision` after max 2 rounds → job fails (PR keeps `needs-revision` + review
   comments for a human). See [review-loop.md](review-loop.md).
10. **Goal alignment check** (`alignment`, token-bearing) — `alignment-check.sh` reviews the
    final PR state against `docs/GOALS.md` and `docs/kb/graph.json` (see
    [goal-alignment.md](goal-alignment.md)) using the `AGENT_ALIGNMENT`/`AGENT_MODEL_ALIGNMENT`
    harness vars. Aligned → label `goal:aligned`; not aligned/unclear
    → label `needs-goal-confirmation`, a PR comment with one human question, and the job
    fails until a human resolves the goal. On success the issue's `agent:running`/`agent:queued`
    labels are removed. The job gates on `always() && !cancelled()` plus publish success and
    either no revision or a successful `update_review`, so it still runs after a clean round 1.
11. **Mark PR ready** (`mark_ready`, token-bearing) — when publish succeeded or failed
    after opening the PR, `gh pr ready` flips the draft PR to ready; the `ready_for_review`
    event then runs standalone CI/Review/Goal alignment once on the final head. Failed build
    PRs are also made ready so a human/fixer can take over.
12. On failure at any stage (prepare, agent, checks, repro gate, e2e, PR creation, review loop,
    revision verify, or alignment): `notify_failure`
    (`if: always() && contains(needs.*.result, 'failure')`) adds `agent:needs-human` to the
    issue, removes `agent:running`/`agent:queued`, fetches a fresh harness from
    `tarball/$GITHUB_SHA` (so early failures still get a failure comment), and upserts the
    deduped failure comment. The scheduler skips `agent:needs-human` issues until a human
    removes that label.

Every non-draft PR also gets the standalone **Review** workflow on PR events (human PRs or
agent PRs once `mark_ready` flips them ready): fresh review + inline comments +
`agent:reviewed`/`needs-revision` labels.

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
- **No branch-protection/required-check enforcement** yet. Auto-merge via the Merge gate is
  limited to `risk:low` and small non-protected `risk:med` PRs (≤300 changed lines, no
  protected paths) with `agent:reviewed` + `goal:aligned` + all checks green; `risk:high`,
  oversized, protected-path, or blocking-label PRs wait for human review (decision 0015).
- **No issue comment with the PR link** — the PR's `Closes #N` links them on the issue page.
- **Repo setting required:** "Allow GitHub Actions to create and approve pull requests" must
  stay enabled in repository Actions settings, otherwise `gh pr create` fails with
  `GitHub Actions is not permitted to create or approve pull requests`.
- **Network egress is not sandboxed** in write-agent jobs; the boundary is token isolation,
  fresh runners, and artifact-only handoff.

## Agent runner

`AGENT=deepseek` (default): Claude Code CLI pointed at DeepSeek's Anthropic-compatible
endpoint with `DEEPSEEK_API_KEY`. `AGENT=claude`: same CLI with Anthropic credentials.
`AGENT=opencode`: OpenCode CLI. `AGENT=codex`: OpenAI Codex CLI (DeepSeek provider).

`AGENT_MODE` defaults to `read`; only `read` and `write` are accepted and anything else exits
`2` before invoking a harness. Read mode is enforced by each harness, not by prompt text:
Claude Code `--allowedTools` (Read/Grep/Glob + read-only `gh ... view|list|diff`) plus
`--disallowedTools WebSearch,WebFetch`, never `--dangerously-skip-permissions`; OpenCode a
private `OPENCODE_CONFIG` V2 `permissions` denying
`shell`/`edit`/`webfetch`/`websearch`/`subagent`/`external_directory`/`question` and no
`--auto`; Codex `-s read-only`.
Write mode uses `--dangerously-skip-permissions` (Claude Code), `--auto` (OpenCode), or
`-a never -s danger-full-access` (Codex) on ephemeral runners only.

Review and alignment read-only runs get pre-fetched PR metadata, diff, and linked issue/spec
from `.github/scripts/pr-context.sh` appended to their prompt as untrusted data, and the
agent process runs with `GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN` unset (the scripts keep their
own token to post the review/comment and labels), and the prompt is piped on stdin so large
diffs do not hit argv limits.

Build-phase write agents (implementation agent and build-phase fixer) run in tokenless jobs
and read harness-prefetched context as untrusted data: they get issue/spec context from
`.github/scripts/issue-context.sh` via the `issue-context` artifact and never receive
`GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN` in any step env. All harness scripts come from the
trusted `harness` artifact packaged from `.github` at `$GITHUB_SHA`; workspace and
prompt/context/findings flow between jobs only as artifacts. Their prompts tell them to use
the prefetched context and not rely on `gh`. The review revision agent runs the same way in
its own tokenless job; the token-bearing `publish` / `update_review` jobs handle PR updates
and reviewer runs. Other read-only roles default to Claude Code and its read-only `gh`
commands.
