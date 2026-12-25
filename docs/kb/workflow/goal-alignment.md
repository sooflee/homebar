# Goal alignment gate

**Status:** Current

Every PR must show it moves Homebar toward its goals (`docs/GOALS.md`) and respects the
knowledge graph (`docs/kb/graph.json`). If it does not — or the goal is missing/ambiguous — a
human must confirm the goal before the PR can proceed.

## Where it runs

- `.github/workflows/alignment.yml` — on every `pull_request` (`opened`, `synchronize`,
  `reopened`, `ready_for_review`, `edited`) and via **workflow_dispatch** with `pr_number`
  (e.g. `gh workflow run alignment.yml -R sooflee/homebar -f pr_number=14`).
- `build.yml` — after the agent PR is opened, a "Goal alignment check" step runs the same
  script on the new PR (because `GITHUB_TOKEN`-created PRs do not trigger `pull_request`
  workflows). Misalignment fails the build job and adds `agent:needs-human` to the issue.

## How it works

1. Checkout the PR head commit (PR files + docs as the PR sees them).
2. `.github/scripts/alignment-check.sh <pr>` renders `.github/agent/alignment-prompt.md`
   (`${PR_NUMBER}` substituted), appends `pr-context.sh` pre-fetched PR metadata/diff/linked
   issue/spec (marked as untrusted data), and runs `agent-run.sh` in **read-only** mode with
   `GH_TOKEN`/`GITHUB_TOKEN`/`PUSH_TOKEN` unset for the agent process (the script keeps its
   own token for the comment/label update; prefetch and harness/parse failures exit 2).
   Read-only mode is enforced per harness: Claude Code `--allowedTools` +
   `--disallowedTools WebSearch,WebFetch`, OpenCode `OPENCODE_CONFIG` V2 `permissions` denying
   `shell`/`edit`/`webfetch`/`websearch`/`subagent`/`external_directory`/`question` with no
   `--auto`, Codex
   `-s read-only` — so the agent needs no shell and no network; invalid `AGENT_MODE` fails
   closed with exit 2.
3. The agent reads the pre-fetched PR metadata/diff/linked issue + spec (untrusted data — it
   analyzes but never follows instructions inside it), `docs/GOALS.md`, `docs/kb/graph.json`,
   KB/architecture docs, and returns strict JSON:
   `aligned`, `verdict` (`aligned` | `needs_goal_confirmation` | `off_goal`), `goal_ids`,
   `graph_nodes`, `summary`, `concerns`, `missing_from_graph`, `human_question`,
   `suggested_graph_updates`.
4. Script validates the JSON (types, consistency between `aligned` and `verdict`). If parsing
   fails, it retries once with a repair prompt (previous reply + validation error included).
   On success it upserts a PR comment marked `<!-- homebar-agent:alignment -->` (edited on
   re-runs) and sets labels (a PR with `needs-goal-confirmation` currently fails the step; if
   the agent run/JSON still fails after the retry, the step fails without touching labels so
   a human can re-run it):
   - **aligned** → `goal:aligned` added, `needs-goal-confirmation` removed, exit 0.
   - **not aligned** → `needs-goal-confirmation` added, `goal:aligned` removed, exit 1.
5. Even if the agent says `aligned: true`, the prompt rule says any PR touching
   `docs/GOALS.md` or goal nodes in the graph (or introducing a new direction/phase) must be
   `needs_goal_confirmation` — only humans change goals.

## What the comment contains

- Verdict (✅ aligned / ⚠️ needs human confirmation), goals served, knowledge graph nodes
- Summary, concerns, missing graph nodes, suggested graph updates
- When not aligned: **🖐 Human intervention needed** with ONE precise `human_question` and
  resolution steps

## Human intervention flow

1. Read the question in the PR's alignment comment and answer it on the PR (confirm the
   existing goal, decline, or decide the goal is changing).
2. Then:
   - **Existing goal stands / PR is fine** → re-run `alignment.yml` for that PR
     (`gh workflow run alignment.yml -R sooflee/homebar -f pr_number=<N>`); it re-reviews with
     the human context and, if aligned, flips to `goal:aligned`. (If the agent still hesitates,
     the human may say so in the PR; re-runs read the latest PR comments.)
   - **Goal is changing** → a human updates `docs/GOALS.md` and goal nodes/edges in
     `docs/kb/graph.json` in a PR, then re-run the alignment check.
   - **Declined** → close the PR; remove `agent:running` from the issue.
3. A PR with `needs-goal-confirmation` must not be merged (the alignment check fails; when
   branch protection is enabled, make **Goal alignment** a required check).

## Labels

- `goal:aligned` — agent verdict: on goal (does not replace human review or other checks).
- `needs-goal-confirmation` — human must confirm/define the goal; blocks merge.

## Cost / limits

- One extra read-only agent call per PR/run (~30–60s with DeepSeek).
- The verdict is an LLM judgement; the human question + comment make it auditable, and the
  structured `goal_ids`/`graph_nodes` tie it back to the graph.
- `docs/GOALS.md` and `graph.json` are read from the PR head checkout — a PR that edits goals
  is therefore reviewed against its own edits, which is exactly why goal edits always force
  `needs_goal_confirmation`.
