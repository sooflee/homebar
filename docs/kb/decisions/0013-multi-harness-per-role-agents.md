# 0013 — Multiple agent harnesses (Claude Code / OpenCode / Codex / Aider) and per-role selection

**Status:** Accepted (2026-12-21)

## Context

Claude Code driven through DeepSeek's Anthropic-compatible shim is serviceable but fragile
(model-name warnings, occasional malformed JSON/tool-call quirks). DeepSeek's native API is
OpenAI-compatible, so OpenAI-format harnesses can be more reliable. The owner asked which
other harnesses are usable and how to switch per role.

## Decision

1. **Harnesses in the adapter** (`.github/scripts/agent-run.sh`):
   - `deepseek` — Claude Code CLI → DeepSeek Anthropic-compatible endpoint (existing).
   - `claude` — Claude Code CLI → Anthropic (for when Claude is available).
   - `opencode` — OpenCode CLI (`opencode run --standalone --model ...`), DeepSeek via
     OpenCode's provider (key from `DEEPSEEK_API_KEY`). **Read mode** (`AGENT_MODE=read`)
     writes a private temp config, exports `OPENCODE_CONFIG`, and omits `--auto`: the V2
     `permissions` config denies `shell`, `edit`, `webfetch`, `websearch`, `subagent`,
     `external_directory`, and `question`. **Write mode**
     keeps `--auto` (approves non-denied tool permissions on the ephemeral runner). Model
     default `deepseek/deepseek-flash`, override with `AGENT_MODEL`.
   - `codex` — OpenAI Codex CLI (`codex exec`) pointed at DeepSeek's OpenAI-compatible API
     (`https://api.deepseek.com/v1`, provider block written to `$CODEX_HOME/config.toml`,
     `model = deepseek-chat` default). **Read mode** runs with `-a never -s read-only`;
     **write mode** runs with `-a never -s danger-full-access` on the ephemeral runner.
     Final message captured via `--output-last-message`.
   - **Fail-closed `AGENT_MODE`**: defaults to `read`; only `read` and `write` are accepted.
     Any other value prints `agent-run: invalid AGENT_MODE '<value>' (expected read or write)`
     and exits `2` before invoking any harness. Every harness explicitly handles both modes.
   - **Claude Code** (`deepseek`/`claude`): read mode passes `--allowedTools` (Read/Grep/Glob +
     read-only `gh ... view|list|diff`) and `--disallowedTools WebSearch,WebFetch`, never
     `--dangerously-skip-permissions`; write mode passes `--dangerously-skip-permissions`
     and no `--allowedTools`.
   - **Aider / Goose / OpenHands** are not wired as adapter branches yet; Aider is a good
     fallback for pure code-edit roles (native `--model deepseek/deepseek-chat`).
2. **Per-role harness selection via repo variables** (each falls back to `AGENT`, then
   `deepseek`; model falls back to `AGENT_MODEL`):
   - `AGENT_BUILD` / `AGENT_MODEL_BUILD` — `build.yml` (implement + verify + revision agents)
   - `AGENT_FIX` / `AGENT_MODEL_FIX` — `fix.yml` (PR check repair)
   - `AGENT_REVIEW` / `AGENT_MODEL_REVIEW` — `review.yml` (standalone fresh review) and
     `build.yml` inline review loop rounds 1/2
   - `AGENT_ALIGNMENT` / `AGENT_MODEL_ALIGNMENT` — `alignment.yml` and `build.yml` alignment job
   - `AGENT_GROOM` / `AGENT_MODEL_GROOM` — `groom.yml`
   - `AGENT_IDEAS` / `AGENT_MODEL_IDEAS` — `idea-scout.yml`
   - `AGENT_UX` / `AGENT_MODEL_UX` — `ux-sim.yml`
   Workflows install only the CLI for the role's harness (`claude`/`deepseek` → Claude Code,
   `codex` → `@openai/codex`, `opencode` → official OpenCode v2 release tarball with a pinned
   SHA-256 checksum; see decision 0021).
3. **`review.yml` dispatch overrides**: manual runs accept optional `agent` and `agent_model`
   inputs (e.g. `gh workflow run review.yml -f pr_number=26 -f agent=opencode`), so a role can
   be tried with another harness without changing repo variables.
4. **Recommended split**: read-only JSON roles with pre-fetched context (alignment, review)
   → OpenCode + DeepSeek; read-only roles that still run `gh`/network commands in their
   prompts (groom, ideas, UX critic, audits) → Claude Code + DeepSeek until their context is
   pre-fetched (OpenCode/Codex read modes have no shell/network); write roles
   (build/fix/revision) → Codex or OpenCode (or Claude Code + real Claude later); fall back
   to anything if a harness misbehaves.
5. **Read-only review/alignment context is pre-fetched**: `.github/scripts/pr-context.sh`
   fetches PR metadata, the diff, and linked issues (`Closes/Fixes/Resolves #N`) and fails
   closed on any `gh` error. `review-check.sh` and `alignment-check.sh` append that section
   (clearly marked untrusted data) to the prompt, and run `agent-run.sh` with `GH_TOKEN`,
   `GITHUB_TOKEN`, and `PUSH_TOKEN` unset via `env -u`, while the harness keeps its own token
   for posting comments/labels. `agent-run.sh` feeds the prompt on stdin (never as one argv
   argument), so large prefetched diffs stay under OS argv limits. The prompts no longer ask
   the agent to run `gh`. Residual risk: `review.yml` and `alignment.yml` still use
   `actions/checkout@v7` without `persist-credentials: false`, so the checkout-persisted
   workflow token file remains readable on disk by a read-only agent; fixing that needs a
   workflow edit (out of scope for #102) or a follow-up issue.

## Alternatives considered

- One global harness only — loses per-role flexibility and makes A/B tests hard.
- Driving all roles with a custom hand-rolled tool loop — most control but more maintenance;
  keep as a future option if CLI JSON flakiness persists.
- Aider for every role — great for code edits, weaker for read-only JSON outputs.

## Consequences

- Switching a role is one repo variable (or a dispatch input); no workflow edits.
- Codex/OpenCode write mode runs with relaxed approvals on ephemeral CI runners; read mode
  is enforced by the harness (`-s read-only` for Codex; `OPENCODE_CONFIG` V2 permission denies +
  no `--auto` for OpenCode; `--allowedTools` + `--disallowedTools WebSearch,WebFetch` for
  Claude Code), not by prompt text. Review and
  alignment agents get pre-fetched untrusted context with `GH_TOKEN`/`GITHUB_TOKEN`/
  `PUSH_TOKEN` unset (though the checkout-persisted token file noted above remains a known
  gap until the workflow sets `persist-credentials: false`); their harness and parsers
  validate outputs. Read-only roles that still rely on `gh` shell commands
  (groom/idea-scout/audits) default to Claude Code until their context is pre-fetched.
- Codex config assumes the `@openai/codex` CLI flag names (`exec`, `-a never`, `-s
  danger-full-access`, `-m`, `--output-last-message`); adjust the adapter if a future CLI
  changes them. OpenCode 2.x flags verified locally (`--standalone`, `--auto`, `--model`).
- Docs (`HUMAN.md`, `operations/environments.md`, primer) list the variables and how to test.
