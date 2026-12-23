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
#   opencode  OpenCode CLI (`opencode run`) — DeepSeek via its provider (model
#             deepseek/deepseek-v4-pro by default; override with AGENT_MODEL)
#   codex     OpenAI Codex CLI (`codex exec`) pointed at DeepSeek's OpenAI-compatible
#             API (model deepseek-chat by default; override with AGENT_MODEL)
#
# Optional env:
#   AGENT_MODEL  model id override (per-role repo vars map to this in workflows)
#   AGENT_MODE   read (default) -> read-only tools where the harness supports it
#                write         -> full edit + shell access for implementing a spec.
#                                 On Claude Code this uses --dangerously-skip-permissions;
#                                 codex/opencode run with approvals disabled in ci. ONLY for
#                                 ephemeral CI runners.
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
    echo "agent-run: set AGENT (deepseek|claude|opencode|codex) and its credentials" >&2
    exit 1
  fi
fi

mode="${AGENT_MODE:-read}"

# Read-only tools allowed without interactive approval (Claude Code).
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
      echo "agent-run: opencode CLI not found (npm install -g opencode-ai)" >&2
      exit 1
    fi
    model="${AGENT_MODEL:-deepseek/deepseek-v4-pro}"
    # --standalone runs a private server (required in CI; the pinned v2 release binary
    # installed by install-agent-cli.sh supports it). --auto approves tool permissions not explicitly
    # denied. A timeout guard prevents silent hangs; stdin is closed so it never waits on input.
    timeout_secs="${AGENT_TIMEOUT:-900}"
    run_cmd=(opencode run --standalone --auto --model "$model" "$prompt" "$@")
    if command -v timeout >/dev/null 2>&1; then
      timeout "$timeout_secs" "${run_cmd[@]}" < /dev/null
    else
      "${run_cmd[@]}" < /dev/null
    fi
    ;;
  codex)
    if ! command -v codex >/dev/null 2>&1; then
      echo "agent-run: codex CLI not found (npm install -g @openai/codex)" >&2
      exit 1
    fi
    if [ -z "${DEEPSEEK_API_KEY:-}" ]; then
      echo "agent-run: DEEPSEEK_API_KEY is required for AGENT=codex (DeepSeek provider)" >&2
      exit 1
    fi
    model="${AGENT_MODEL:-deepseek-chat}"
    codex_home="${CODEX_HOME:-$HOME/.codex}"
    mkdir -p "$codex_home"
    if ! grep -q 'model_provider = "deepseek"' "$codex_home/config.toml" 2>/dev/null; then
      cat > "$codex_home/config.toml" <<EOF
model = "${model}"
model_provider = "deepseek"

[model_providers.deepseek]
name = "DeepSeek"
base_url = "https://api.deepseek.com/v1"
env_key = "DEEPSEEK_API_KEY"
wire_api = "chat"
EOF
    fi
    out_file="$(mktemp)"
    log_file="$(mktemp)"
    # Approvals disabled + full access: needed for non-interactive CI and network access for
    # `gh` commands. Ephemeral runner only — prompts still scope what the agent should do.
    if ! codex exec --skip-git-repo-check -a never -s danger-full-access -m "$model" \
      --output-last-message "$out_file" "$prompt" "$@" > "$log_file" 2>&1; then
      tail -n 40 "$log_file" >&2 || true
      exit 1
    fi
    if [ -s "$out_file" ]; then
      cat "$out_file"
    else
      tail -n 80 "$log_file"
    fi
    ;;
  *)
    echo "agent-run: unknown AGENT '$agent' (expected deepseek, claude, opencode, or codex)" >&2
    exit 2
    ;;
esac
