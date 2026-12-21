#!/usr/bin/env bash
# Install the agent CLI selected by AGENT at an exact pinned version.
# No ranges, no `curl | bash`: supply-chain inputs are fixed versions/checksums.
set -euo pipefail

CLAUDE_CODE_VERSION="2.1.353"
CODEX_VERSION="0.179.0"
# OpenCode v2 (which supports `opencode run --standalone`) ships as a release binary;
# the npm opencode-ai package still carries the v1 CLI without --standalone.
OPENCODE_VERSION="2.6.6"
OPENCODE_LINUX_X64_SHA256="66c939505a2f03124afbe472501be419ab12c41458563ae09932c8bc6aa5072e"

AGENT="${AGENT:-deepseek}"

case "$AGENT" in
  claude|deepseek)
    npm install -g --no-audit --no-fund "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}"
    ;;
  codex)
    npm install -g --no-audit --no-fund "@openai/codex@${CODEX_VERSION}"
    ;;
  opencode)
    if [ "$(uname -s)" != "Linux" ] || [ "$(uname -m)" != "x86_64" ]; then
      echo "opencode installer supports Linux x86_64 only" >&2
      exit 1
    fi
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT
    url="https://github.com/anomalyco/opencode/releases/download/v${OPENCODE_VERSION}/opencode-linux-x64.tar.gz"
    curl -fsSL "$url" -o "$tmp/opencode-linux-x64.tar.gz"
    echo "${OPENCODE_LINUX_X64_SHA256}  $tmp/opencode-linux-x64.tar.gz" | sha256sum -c -
    tar -xzf "$tmp/opencode-linux-x64.tar.gz" -C "$tmp"
    mkdir -p "$HOME/.opencode/bin"
    install -m 0755 "$tmp/opencode" "$HOME/.opencode/bin/opencode"
    if [ -n "${GITHUB_PATH:-}" ]; then
      echo "$HOME/.opencode/bin" >> "$GITHUB_PATH"
    fi
    ;;
  *)
    echo "unknown AGENT: $AGENT" >&2
    exit 1
    ;;
esac
