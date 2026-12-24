#!/usr/bin/env bash
# Build-phase verification with bounded auto-fix.
#
# Runs the verification gates for an implemented spec — agent result JSON validation,
# `make check`, the repro gate, and Playwright e2e — and, if any fail, gives a write-mode
# fixer agent the failure log and re-runs the gates (up to FIX_MAX_ATTEMPTS, default 2).
# Exits 0 only when all gates pass.
#
# Env: ISSUE_NUMBER, AGENT_RESULT_FILE, SHOT_DIR, REPRO_LOG, FIX_MAX_ATTEMPTS (default 2);
#      agent credentials via agent-run.sh env.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
: "${AGENT_RESULT_FILE:?AGENT_RESULT_FILE must be set}"
SHOT_DIR="${SHOT_DIR:-/tmp/ui-shots}"
REPRO_LOG="${REPRO_LOG:-/tmp/repro-gate.log}"
ISSUE_NUMBER="${ISSUE_NUMBER:-n/a}"
MAX_ATTEMPTS="${FIX_MAX_ATTEMPTS:-2}"

# Read the harness-refreshed issue/spec context once, before any fixer agent runs, so a fixer
# cannot swap the context file between attempts. Fail closed if the contract is missing.
ISSUE_CONTEXT_FILE="${ISSUE_CONTEXT_FILE:-/tmp/issue-context.md}"
if [ ! -s "$ISSUE_CONTEXT_FILE" ]; then
  echo "verify-with-fix: missing prefetched issue context ($ISSUE_CONTEXT_FILE)" >&2
  exit 1
fi
issue_context="$(cat "$ISSUE_CONTEXT_FILE")"

attempt=0
while true; do
  fail_log="$(mktemp)"
  json_err="$(mktemp)"
  repro_iter="$(mktemp)"
  : > "$REPRO_LOG"
  failed=0

  echo "--- validate agent result JSON"
  if ! jq . "$AGENT_RESULT_FILE" >/dev/null 2> "$json_err"; then
    failed=1
    {
      echo "agent result JSON validation FAILED ($AGENT_RESULT_FILE):"
      cat "$json_err"
    } >> "$fail_log"
  fi

  if [ "$failed" -eq 0 ]; then
    echo "--- make check"
    if ! make check > "$fail_log" 2>&1; then
      failed=1
      echo "make check FAILED" >> "$fail_log"
    fi
  fi

  if [ "$failed" -eq 0 ]; then
    echo "--- repro gate (fail on main, pass on branch)"
    set +e
    bash "$SCRIPT_DIR/repro-gate.sh" "$AGENT_RESULT_FILE" > "$repro_iter" 2>&1
    gate_rc=$?
    set -e
    cat "$repro_iter" | tee "$REPRO_LOG"
    if [ "$gate_rc" -ne 0 ]; then
      failed=1
      { echo "repro gate FAILED"; cat "$repro_iter"; } >> "$fail_log"
    fi
  fi

  if [ "$failed" -eq 0 ]; then
    cmd="$(jq -r '.e2e_command // ""' "$AGENT_RESULT_FILE")"
    if [ -n "$cmd" ]; then
      echo "--- Playwright e2e: $cmd"
      if ! SHOT_DIR="$SHOT_DIR" bash -c "$cmd" >> "$fail_log" 2>&1; then
        failed=1
        echo "Playwright e2e FAILED" >> "$fail_log"
      fi
    fi
  fi

  if [ "$failed" -eq 0 ]; then
    echo "Verification passed (after ${attempt} auto-fix attempt(s))"
    exit 0
  fi

  echo "--- verification failed (attempt ${attempt}/${MAX_ATTEMPTS} of auto-fix used)"
  tail -n 60 "$fail_log" >&2 || true
  if [ "$attempt" -ge "$MAX_ATTEMPTS" ]; then
    echo "Verification still failing after ${MAX_ATTEMPTS} auto-fix attempt(s) — flagging for a human" >&2
    exit 1
  fi

  attempt=$((attempt + 1))
  echo "=== Auto-fix attempt ${attempt}/${MAX_ATTEMPTS} ==="
  prompt_file="$(mktemp)"
  verify_phase="${VERIFY_PHASE:-build verification, before the PR exists}"
  sed "s|\${PR_NUMBER}|n/a|g; s|\${ISSUE_NUMBER}|${ISSUE_NUMBER}|g; s|\${PHASE}|${verify_phase}|g" \
    "$SCRIPT_DIR/../agent/fix-prompt.md" > "$prompt_file"
  if [ -n "$issue_context" ]; then
    printf '\n\n%s\n' "$issue_context" >> "$prompt_file"
  fi
  {
    printf '\n\n## Failure context\n\nThe build verification gates (including agent result JSON validation) failed before a PR was opened.\n\n```text\n'
    tail -n 160 "$fail_log"
    printf '\n```\n'
  } >> "$prompt_file"

  set +e
  env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN AGENT_MODE=write "$SCRIPT_DIR/agent-run.sh" "$prompt_file" > /tmp/fix-stdout.log 2> /tmp/fix-stderr.log
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    echo "Fixer agent failed to run (exit $rc)" >&2
    tail -n 30 /tmp/fix-stdout.log /tmp/fix-stderr.log >&2 || true
    exit 1
  fi
  echo "--- fixer summary:"
  tail -n 12 /tmp/fix-stdout.log || true
done
