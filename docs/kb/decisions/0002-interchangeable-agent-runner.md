# 0002 — Interchangeable agent runner (DeepSeek now, Claude later)

**Status:** Accepted (2026-12-21)

## Context

The owner has DeepSeek API access today and will have Claude in the future, and wants the
workflow (labels, prompts, gates) to stay the same while the model/agent changes.

## Decision

- All GitHub workflows call one adapter: `.github/scripts/agent-run.sh`.
- `AGENT=deepseek` (repo variable, default): Claude Code CLI pointed at DeepSeek's
  Anthropic-compatible endpoint (`ANTHROPIC_BASE_URL=https://api.deepseek.com/anthropic`,
  `ANTHROPIC_AUTH_TOKEN=$DEEPSEEK_API_KEY`, model `AGENT_MODEL` or `deepseek-chat`).
- `AGENT=claude`: same CLI with Anthropic credentials (`ANTHROPIC_API_KEY` or
  `CLAUDE_CODE_OAUTH_TOKEN`); model from `AGENT_MODEL` or CLI default.
- `AGENT=opencode`: `opencode run` with optional `AGENT_MODEL`.
- `AGENT_MODE=read` (groom/review): read-only exploration tools allowed.
  `AGENT_MODE=write` (build): full edit/shell for ephemeral CI runners via Claude Code's
  `--dangerously-skip-permissions`.
- The harness (not the agent) owns GitHub mutations, git commits, label changes, and PR
  creation, so swapping agents cannot break the pipeline's bookkeeping.

## Consequences

- Switching to Claude is a repo variable + secret change; no workflow edits.
- DeepSeek runs through the Anthropic-compatible shim, so rare Claude-specific behaviors may
  differ; prompts stay plain Markdown and deterministic.
- `AGENT_MODE=write` is powerful: it must only run on throwaway CI runners (never on a
  developer machine with secrets beyond the repo).
- Verified: groom workflow ran in 46s with DeepSeek on issue #2.
