#!/usr/bin/env bash
# Interchangeable agent CLI adapter for Homebar workflows.
#
# Usage:
#   .github/scripts/agent-run.sh <prompt-file | -> [extra args passed to the CLI]
# Reads a prompt (from a file or stdin) and prints the agent's final text to stdout. The prompt
# is fed to the CLI on stdin (not argv) so large prefetched PR context cannot exceed argv limits.
#
# AGENT values:
#   deepseek  Claude Code CLI pointed at DeepSeek's Anthropic-compatible API
#             (default when DEEPSEEK_API_KEY is set; model defaults to deepseek-chat)
#   claude    Claude Code CLI with Anthropic credentials
#             (auto if ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN is set)
#   opencode  OpenCode CLI (`opencode run`) — DeepSeek via its provider (model
#             deepseek/deepseek-flash by default; override with AGENT_MODEL)
#   codex     OpenAI Codex CLI (`codex exec`) pointed at DeepSeek's OpenAI-compatible
#             API (model deepseek-chat by default; override with AGENT_MODEL)
#
# Optional env:
#   AGENT_MODEL  model id override (per-role repo vars map to this in workflows)
#   AGENT_MODE   read (default) -> enforced read-only mode for every harness:
#                                 Claude Code --allowedTools (read/gh view only); OpenCode
#                                 OPENCODE_CONFIG (v2 permissions) denying shell/edit/
#                                 webfetch/websearch/subagent/external_directory/question without --auto; Codex -s read-only.
#                write         -> full edit + shell access for implementing a spec.
#                                 Claude Code uses --dangerously-skip-permissions;
#                                 codex uses -a never -s danger-full-access; opencode uses
#                                 --auto. ONLY for ephemeral CI runners.
#                Any other value fails closed (exit 2) before invoking a harness.
set -euo pipefail

mode="${AGENT_MODE:-read}"
case "$mode" in
  read | write) ;;
  *)
    echo "agent-run: invalid AGENT_MODE '$mode' (expected read or write)" >&2
    exit 2
    ;;
esac

prompt_source="${1:--}"
shift || true

prompt_file="$(mktemp)"
if [ "$prompt_source" = "-" ]; then
  cat > "$prompt_file"
else
  cat "$prompt_source" > "$prompt_file"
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

# Read-only tools allowed without interactive approval (Claude Code). Web tools are denied
# explicitly: in non-interactive runs an unapproved tool request is cancelled by the CLI and
# makes the process exit non-zero even after the model produced its final answer.
ALLOWED_TOOLS="Read,Grep,Glob"
# Read-only gh subcommands used by grooming, Idea Scout, and UX prompts; no general Bash or
# mutating gh commands.
GH_READONLY_TOOLS="Bash(gh issue view:*),Bash(gh issue list:*),Bash(gh pr view:*),Bash(gh pr list:*),Bash(gh pr diff:*),Bash(gh label list:*)"
DISALLOWED_TOOLS="WebSearch,WebFetch"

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
    if [ "$mode" = "read" ]; then
      # Ignore project/local Claude settings/hooks and MCP configs from the checkout: a
      # prompt-injected workspace must not execute code in a token-bearing review job.
      cli_args+=(--allowedTools "$ALLOWED_TOOLS,$GH_READONLY_TOOLS" --disallowedTools "$DISALLOWED_TOOLS" --setting-sources user --strict-mcp-config)
    elif [ "$mode" = "write" ]; then
      cli_args+=(--dangerously-skip-permissions)
    fi
    claude -p "${cli_args[@]}" "$@" < "$prompt_file"
    ;;
  opencode)
    if ! command -v opencode >/dev/null 2>&1; then
      echo "agent-run: opencode CLI not found (npm install -g opencode-ai)" >&2
      exit 1
    fi
    model="${AGENT_MODEL:-deepseek/deepseek-flash}"
    # --standalone runs a private server (required in CI; the pinned v2 release binary
    # installed by install-agent-cli.sh supports it). A timeout guard prevents silent hangs;
    # the prompt is piped on stdin and no positional message is passed.
    timeout_secs="${AGENT_TIMEOUT:-900}"
    if [ "$mode" = "read" ]; then
      # Read mode: deny shell/edit/network/search/task tools via a private config and never
      # pass --auto. Uses OpenCode V2 permissions (V1 `permission` keys are not V2 schema).
      # No shell/network means read-only roles rely on harness pre-fetched context.
      readonly_config="$(mktemp)"
      cat > "$readonly_config" <<'JSON'
{
  "$schema": "https://opencode.ai/config.json",
  "permissions": [
    { "action": "shell", "resource": "*", "effect": "deny" },
    { "action": "edit", "resource": "*", "effect": "deny" },
    { "action": "webfetch", "resource": "*", "effect": "deny" },
    { "action": "websearch", "resource": "*", "effect": "deny" },
    { "action": "subagent", "resource": "*", "effect": "deny" },
    { "action": "external_directory", "resource": "*", "effect": "deny" },
    { "action": "question", "resource": "*", "effect": "deny" }
  ]
}
JSON
      # Ignore project/local configs/plugins/MCP and use a fresh config dir.
      export OPENCODE_CONFIG="$readonly_config"
      export OPENCODE_CONFIG_DIR="$(mktemp -d)"
      export OPENCODE_DISABLE_PROJECT_CONFIG=1
      export OPENCODE_DISABLE_CLAUDE_CODE=1
      run_cmd=(opencode run --standalone --model "$model" "$@")
    elif [ "$mode" = "write" ]; then
      # --auto approves tool permissions not explicitly denied.
      run_cmd=(opencode run --standalone --auto --model "$model" "$@")
    fi
    if command -v timeout >/dev/null 2>&1; then
      timeout "$timeout_secs" "${run_cmd[@]}" < "$prompt_file"
    else
      "${run_cmd[@]}" < "$prompt_file"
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
    if [ "$mode" = "read" ]; then
      # Isolated CODEX_HOME so untrusted workspace/home config, plugins, or MCP cannot load.
      codex_home="$(mktemp -d)"
    fi
    export CODEX_HOME="$codex_home"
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
    # Read mode uses the read-only sandbox (no writes, no network). Write mode disables
    # approvals and grants full access: only for ephemeral CI runners.
    if [ "$mode" = "read" ]; then
      sandbox_args=(-s read-only)
    elif [ "$mode" = "write" ]; then
      sandbox_args=(-s danger-full-access)
    fi
    if ! codex exec --skip-git-repo-check -a never "${sandbox_args[@]}" -m "$model" \
      --output-last-message "$out_file" - "$@" > "$log_file" 2>&1 < "$prompt_file"; then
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
