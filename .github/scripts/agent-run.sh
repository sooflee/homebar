#!/usr/bin/env bash
# Interchangeable agent CLI adapter for Homebar workflows.
#
# Usage:
#   .github/scripts/agent-run.sh <prompt-file | -> [extra args passed to the CLI]
# Reads a prompt (from a file or stdin) and prints the agent's final text to stdout.
#
# AGENT values:
#   deepseek  Claude Code CLI pointed at DeepSeek's Anthropic-compatible API
#             (default when DEEPSEEK_API_KEY is set; model defaults to deepseek-chat)
#   claude    Claude Code CLI with Anthropic credentials
#             (auto if ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN is set)
#   opencode  OpenCode CLI (`opencode run`)
#
# Optional env:
#   AGENT_MODEL  model id override (deepseek default: deepseek-chat; claude/opencode: CLI default)
#   AGENT_MODE   read (default) -> read-only repo/issue exploration tools (grooming)
#                write         -> full edit + shell access for implementing a spec.
#                                 Uses Claude Code's --dangerously-skip-permissions, so it
#                                 is ONLY for ephemeral CI runners.
set -euo pipefail

prompt_source="${1:--}"
shift || true

if [ "$prompt_source" = "-" ]; then
  prompt="$(cat)"
else
  prompt="$(cat "$prompt_source")"
fi

agent="${AGENT:-}"
if [ -z "$agent" ]; then
  if [ -n "${DEEPSEEK_API_KEY:-}" ]; then
    agent=deepseek
  elif [ -n "${ANTHROPIC_API_KEY:-}" ] || [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
    agent=claude
  else
    echo "agent-run: set AGENT (deepseek|claude|opencode) and its credentials" >&2
    exit 1
  fi
fi

mode="${AGENT_MODE:-read}"

# Read-only tools allowed without interactive approval.
ALLOWED_TOOLS="Read,Grep,Glob,Bash(gh issue view:*),Bash(gh issue list:*),Bash(gh pr view:*),Bash(gh pr diff:*),Bash(gh pr list:*),Bash(gh label list:*)"

case "$agent" in
  deepseek | claude)
    if ! command -v claude >/dev/null 2>&1; then
      echo "agent-run: claude CLI not found (npm install -g @anthropic-ai/claude-code)" >&2
      exit 1
    fi
    if [ "$agent" = "deepseek" ]; then
      if [ -z "${DEEPSEEK_API_KEY:-}" ]; then
        echo "agent-run: DEEPSEEK_API_KEY is required for AGENT=deepseek" >&2
        exit 1
      fi
      export ANTHROPIC_BASE_URL="https://api.deepseek.com/anthropic"
      export ANTHROPIC_AUTH_TOKEN="$DEEPSEEK_API_KEY"
      model="${AGENT_MODEL:-deepseek-chat}"
      export ANTHROPIC_MODEL="$model"
      export ANTHROPIC_SMALL_FAST_MODEL="$model"
      unset ANTHROPIC_API_KEY || true
    else
      unset ANTHROPIC_BASE_URL || true
      unset ANTHROPIC_AUTH_TOKEN || true
      if [ -n "${AGENT_MODEL:-}" ]; then
        export ANTHROPIC_MODEL="$AGENT_MODEL"
      fi
    fi

    cli_args=(--output-format text)
    if [ "$mode" = "write" ]; then
      cli_args+=(--dangerously-skip-permissions)
    else
      cli_args+=(--allowedTools "$ALLOWED_TOOLS")
    fi
    claude -p "$prompt" "${cli_args[@]}" "$@"
    ;;
  opencode)
    if ! command -v opencode >/dev/null 2>&1; then
      echo "agent-run: opencode CLI not found" >&2
      exit 1
    fi
    args=(run)
    if [ -n "${AGENT_MODEL:-}" ]; then
      args+=(--model "$AGENT_MODEL")
    fi
    opencode "${args[@]}" "$prompt" "$@"
    ;;
  *)
    echo "agent-run: unknown AGENT '$agent' (expected deepseek, claude, or opencode)" >&2
    exit 2
    ;;
esac
