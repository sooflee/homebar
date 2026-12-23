#!/usr/bin/env bash
# Build-workflow review loop: fresh reviewer -> revision rounds -> re-review.
#
# Round 1: review the PR created by the build agent.
# If the verdict is needs_revision, run a write-mode revision agent with the findings, re-run
# make check + repro gate + e2e, update the PR, then review again (round 2).
# Exits 0 when a review comes back clean; exits 1 if findings remain after the last round or
# any harness/agent step fails.
#
# Env: ISSUE_NUMBER, PR_NUMBER (or derived from branch agent/issue-<N>), AGENT_RESULT_FILE,
#      SHOT_DIR, REPRO_LOG, GH_TOKEN, GITHUB_REPOSITORY, AGENT, AGENT_MODEL,
#      MAX_REVIEW_ROUNDS (default 2), REVIEW_RESULT_FILE (default /tmp/review-result.json)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
: "${ISSUE_NUMBER:?ISSUE_NUMBER must be set}"
: "${AGENT_RESULT_FILE:?AGENT_RESULT_FILE must be set}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
: "${GH_TOKEN:?GH_TOKEN must be set}"

REVIEW_RESULT_FILE="${REVIEW_RESULT_FILE:-/tmp/review-result.json}"
MAX_ROUNDS="${MAX_REVIEW_ROUNDS:-2}"
SHOT_DIR="${SHOT_DIR:-/tmp/ui-shots}"
REPRO_LOG="${REPRO_LOG:-/tmp/repro-gate.log}"
PR_NUMBER="${PR_NUMBER:-$(gh pr view "agent/issue-${ISSUE_NUMBER}" --json number -q .number)}"

# Re-fetch a fresh harness from GitHub main and reset git metadata after a write agent
# runs, before any token-bearing harness script or git operation.
refresh_trusted_harness() {
  local tmp
  tmp="$(mktemp -d)"
  gh api "repos/$GITHUB_REPOSITORY/tarball/main" | tar -xz -C "$tmp" --strip-components=1
  rm -rf /tmp/harness
  mkdir -p /tmp/harness
  cp -r "$tmp/.github/." /tmp/harness/
  rm -rf "$tmp"
}

sanitize_git() {
  rm -rf .git/hooks
  mkdir -p .git/hooks
  rm -f .git/info/attributes .git/info/exclude
  cat > .git/config <<EOF
[core]
	repositoryformatversion = 0
	filemode = true
	bare = false
	logallrefupdates = true
	hooksPath = /dev/null
[remote "origin"]
	url = https://github.com/${GITHUB_REPOSITORY}.git
	fetch = +refs/heads/*:refs/remotes/origin/*
EOF
  gh auth setup-git >/dev/null 2>&1 || true
  git fetch -q origin main
  git reset --mixed -q origin/main
}

round=1
while true; do
  echo "=== Review round ${round}/${MAX_ROUNDS} on PR #${PR_NUMBER} ==="
  set +e
  REVIEW_RESULT_FILE="$REVIEW_RESULT_FILE" "$SCRIPT_DIR/review-check.sh" "$PR_NUMBER"
  rc=$?
  set -e
  if [ "$rc" -eq 0 ]; then
    echo "Review clean on round ${round}"
    exit 0
  fi
  if [ "$rc" -ne 1 ]; then
    echo "Review harness failed (exit $rc)" >&2
    exit 1
  fi
  if [ "$round" -ge "$MAX_ROUNDS" ]; then
    echo "Review still needs revision after ${MAX_ROUNDS} rounds — leaving needs-revision for a human" >&2
    exit 1
  fi

  echo "=== Revision round ${round}: addressing reviewer findings ==="
  revision_prompt="$(mktemp)"
  sed 's/${PR_NUMBER}/'"$PR_NUMBER"'/g; s/${ISSUE_NUMBER}/'"$ISSUE_NUMBER"'/g' \
    "$SCRIPT_DIR/../agent/revision-prompt.md" > "$revision_prompt"
  if ! bash "$SCRIPT_DIR/pr-context.sh" "$PR_NUMBER" >> "$revision_prompt"; then
    echo "revision: failed to pre-fetch PR context" >&2
    exit 2
  fi
  # Re-fetch the issue/spec in the harness (after the write agents ran) instead of trusting
  # /tmp/issue-context.md, which a write agent could have overwritten (or replaced with a
  # symlink). Append it directly to the prompt without touching a shared temp path.
  {
    printf '\n\n'
    if ! bash "$SCRIPT_DIR/issue-context.sh" "$ISSUE_NUMBER"; then
      echo "revision: failed to pre-fetch issue context" >&2
      exit 2
    fi
  } >> "$revision_prompt"
  {
    printf '\n\n## Reviewer findings (JSON)\n\n```json\n'
    cat "$REVIEW_RESULT_FILE"
    printf '\n```\n'
  } >> "$revision_prompt"

  set +e
  env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN AGENT_MODE=write "$SCRIPT_DIR/agent-run.sh" "$revision_prompt" \
    > /tmp/revision-stdout.log 2> /tmp/revision-stderr.log
  rev_rc=$?
  set -e
  if [ "$rev_rc" -ne 0 ]; then
    echo "Revision agent failed (exit $rev_rc)" >&2
    tail -n 30 /tmp/revision-stdout.log /tmp/revision-stderr.log >&2 || true
    exit 1
  fi
  # The revision write agent had full file/git access; restore trusted harness + git
  # metadata before running any later token-bearing scripts or one more review round.
  refresh_trusted_harness
  sanitize_git
  jq . "$AGENT_RESULT_FILE" >/dev/null

  echo "--- make check (after revision)"
  env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN make check

  echo "--- repro gate (after revision)"
  set +e
  env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN "$SCRIPT_DIR/repro-gate.sh" "$AGENT_RESULT_FILE" 2>&1 | tee "$REPRO_LOG"
  gate_rc=${PIPESTATUS[0]}
  set -e
  if [ "$gate_rc" -ne 0 ]; then
    echo "Repro gate failed after revision" >&2
    exit 1
  fi

  cmd="$(jq -r '.e2e_command // ""' "$AGENT_RESULT_FILE")"
  if [ -n "$cmd" ]; then
    echo "--- Playwright e2e (after revision): $cmd"
    env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN SHOT_DIR="$SHOT_DIR" bash -c "$cmd"
  fi

  echo "--- updating PR"
  SHOT_DIR="$SHOT_DIR" REPRO_LOG="$REPRO_LOG" "$SCRIPT_DIR/open-pr.sh" > /tmp/pr-url.txt
  round=$((round + 1))
done
