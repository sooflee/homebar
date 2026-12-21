#!/usr/bin/env bash
# Install the agent CLI selected by AGENT at an exact pinned version.
# No ranges, no `curl | bash`: supply-chain inputs are fixed versions.
set -euo pipefail

CLAUDE_CODE_VERSION="2.1.353"
CODEX_VERSION="0.179.0"
OPENCODE_VERSION="1.19.6"

AGENT="${AGENT:-deepseek}"

case "$AGENT" in
  claude|deepseek)
    npm install -g --no-audit --no-fund "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}"
    ;;
  codex)
    npm install -g --no-audit --no-fund "@openai/codex@${CODEX_VERSION}"
    ;;
  opencode)
    npm install -g --no-audit --no-fund "opencode-ai@${OPENCODE_VERSION}"
    ;;
  *)
    echo "unknown AGENT: $AGENT" >&2
    exit 1
    ;;
esac
