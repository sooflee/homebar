#!/usr/bin/env bash
# Repair failing checks on an open pull request (CI or Review failure), bounded.
#
# Triggered by the "Fix checks" workflow on workflow_run failure (CI / Review) or manually.
# A write-mode fixer agent gets the failed logs / review findings, fixes the root cause,
# runs `make check` + Playwright e2e, and — only if they pass — commits and pushes to the PR
# branch with PUSH_TOKEN so checks re-run. After MAX_FIX_ATTEMPTS attempts per PR the script
# flags the PR `agent:needs-human` and stops (no infinite loop).
#
# Env: GH_TOKEN, PUSH_TOKEN (required, writer PAT), GITHUB_REPOSITORY (required);
#      PR_NUMBER (manual) or HEAD_BRANCH + FAILED_RUN_ID + FAILED_WORKFLOW + FAILED_SHA
#      (workflow_run); MAX_FIX_ATTEMPTS (default 2), FORCE=1 to ignore the cap
#      (human-triggered); agent credentials via agent-run.sh env.
#
# Stale runs skip: if the PR branch head moved since the failed run (FAILED_SHA), another
# actor already pushed a fix, so this run exits without spending agent time or commenting.
# Pushes fetch/rebase onto the latest branch head and retry after concurrent updates.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
: "${GH_TOKEN:?GH_TOKEN must be set}"
: "${PUSH_TOKEN:?PUSH_TOKEN (AGENT_PUSH_TOKEN) is required for the fixer to push}"

PR_NUMBER="${PR_NUMBER:-}"
MAX_ATTEMPTS="${MAX_FIX_ATTEMPTS:-2}"
FORCE="${FORCE:-0}"

if [ -z "$PR_NUMBER" ]; then
  if [ -z "${HEAD_BRANCH:-}" ]; then
    echo "fix: no PR number or branch given — skipping"
    exit 0
  fi
  PR_NUMBER="$(gh pr list --repo "$GITHUB_REPOSITORY" --head "$HEAD_BRANCH" --state open --json number -q '.[0].number // ""')"
  if [ -z "$PR_NUMBER" ]; then
    echo "fix: no open PR for branch '$HEAD_BRANCH' — skipping"
    exit 0
  fi
fi

pr_info="$(gh pr view "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --json state,headRefName,headRefOid,isCrossRepository,body,labels)"
pr_state="$(printf '%s' "$pr_info" | jq -r '.state')"
if [ "$pr_state" != "OPEN" ]; then
  echo "fix: PR #$PR_NUMBER is $pr_state — skipping"
  exit 0
fi
if [ "$(printf '%s' "$pr_info" | jq -r '.isCrossRepository')" = "true" ]; then
  echo "fix: PR #$PR_NUMBER comes from a fork — cannot push fixes, skipping"
  exit 0
fi
BRANCH="$(printf '%s' "$pr_info" | jq -r '.headRefName')"
BRANCH_SHA="$(printf '%s' "$pr_info" | jq -r '.headRefOid')"
ISSUE_NUMBER="$(printf '%s' "$pr_info" | jq -r '.body' | grep -oE 'Closes #[0-9]+' | head -n 1 | grep -oE '[0-9]+' || true)"
if [ -z "$ISSUE_NUMBER" ]; then
  ISSUE_NUMBER="$(printf '%s' "$BRANCH" | sed -nE 's#^agent/issue-([0-9]+).*#\1#p')"
fi
ISSUE_NUMBER="${ISSUE_NUMBER:-n/a}"

if [ "$FORCE" != "1" ] && [ -n "${FAILED_SHA:-}" ] && [ "$BRANCH_SHA" != "$FAILED_SHA" ]; then
  echo "fix: branch $BRANCH moved since failed run ($FAILED_SHA -> $BRANCH_SHA) — skipping stale fix"
  exit 0
fi

# Count prior auto-fix attempts (marker comments) — one cap per PR so bot pushes cannot loop.
comments_json="$(gh api "repos/$GITHUB_REPOSITORY/issues/$PR_NUMBER/comments" --paginate)"
attempts="$(printf '%s' "$comments_json" | jq '[.[] | select(.body | contains("<!-- homebar-agent:fix -->"))] | length')"
if [ "$FORCE" != "1" ] && [ "$attempts" -ge "$MAX_ATTEMPTS" ]; then
  exhausted="$(printf '%s' "$comments_json" | jq '[.[] | select(.body | contains("<!-- homebar-agent:fix-exhausted -->"))] | length')"
  if [ "$exhausted" -eq 0 ]; then
    gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "<!-- homebar-agent:fix-exhausted -->
### Auto-fix stopped
I already tried **${attempts}** automatic fix attempt(s) on this PR and checks are still failing, so I'm not looping. A human needs to look.

- Check the failing run's logs (and this PR's review comments).
- Fix/push yourself, or re-run the fixer explicitly: \`gh workflow run fix.yml -R ${GITHUB_REPOSITORY} -f pr_number=${PR_NUMBER} -f force=true\`."
    gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label agent:needs-human >/dev/null 2>&1 || true
  fi
  echo "fix: attempt cap reached ($attempts/$MAX_ATTEMPTS) for PR #$PR_NUMBER — flagged for a human"
  exit 0
fi

# Act as the writer identity for push + comments/labels.
export GH_TOKEN="$PUSH_TOKEN"
git config --unset-all "http.https://github.com/.extraheader" >/dev/null 2>&1 || true
git remote set-url origin "https://github.com/${GITHUB_REPOSITORY}.git"
gh auth setup-git >/dev/null 2>&1 || true

echo "--- fix: checking out PR #$PR_NUMBER branch $BRANCH"
git fetch -q origin "$BRANCH"
git checkout -q -B "$BRANCH" "origin/$BRANCH"
uv sync --frozen >/dev/null 2>&1 || uv sync >/dev/null 2>&1 || true
(cd frontend && npm ci >/dev/null 2>&1) || true

context_file="$(mktemp)"
{
  echo "# Failure context"
  echo
  if [ -n "${FAILED_WORKFLOW:-}" ]; then
    echo "- Trigger: **${FAILED_WORKFLOW}** failed on run ${FAILED_RUN_ID:-?} (event: ${FAILED_EVENT:-pull_request})"
  else
    echo "- Trigger: manual fix request (human)"
  fi
  if [ -n "${FAILED_RUN_ID:-}" ] && [ "${FAILED_WORKFLOW:-}" != "Review" ]; then
    echo
    echo "## Failed job log (tail)"
    echo '```text'
    gh run view "$FAILED_RUN_ID" --repo "$GITHUB_REPOSITORY" --log-failed 2>&1 | tail -n 160 || true
    echo '```'
  fi
  if [ -z "${FAILED_WORKFLOW:-}" ] || [ "${FAILED_WORKFLOW:-}" = "Review" ] || [ "${FAILED_WORKFLOW:-}" = "CI" ]; then
    echo
    echo "## Reviewer findings (inline review comments on this PR)"
    gh api "repos/$GITHUB_REPOSITORY/pulls/$PR_NUMBER/comments" --paginate \
      --jq '.[] | "- `\(.path)`\(if .line then ":\(.line)" else "" end) — \(.body | gsub("\n"; " ") | .[0:500])"' 2>/dev/null | tail -n 30 || true
    echo
    echo "## Latest fresh review summary"
    gh pr view "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --json comments \
      -q '[.comments[] | select(.body | contains("homebar-agent:review"))] | last | .body // ""' 2>/dev/null | head -c 2500 || true
  fi
} > "$context_file"

prompt_file="$(mktemp)"
sed "s|\${PR_NUMBER}|$PR_NUMBER|g; s|\${ISSUE_NUMBER}|$ISSUE_NUMBER|g; s|\${PHASE}|pull request repair|g" \
  "$SCRIPT_DIR/../agent/fix-prompt.md" > "$prompt_file"
{
  printf '\n\n## Failure context\n\n'
  cat "$context_file"
} >> "$prompt_file"

echo "=== Running fixer agent on PR #$PR_NUMBER (attempt $((attempts + 1))/${MAX_ATTEMPTS}) ==="
summary_file="$(mktemp)"
set +e
AGENT_MODE=write "$SCRIPT_DIR/agent-run.sh" "$prompt_file" > "$summary_file" 2> /tmp/fix-agent-stderr.log
rc=$?
set -e
if [ "$rc" -ne 0 ]; then
  echo "fix: fixer agent failed to run (exit $rc)" >&2
  tail -n 30 /tmp/fix-agent-stderr.log >&2 || true
  gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "<!-- homebar-agent:fix -->
### Auto-fix attempt $((attempts + 1)) — agent error
The fixer agent failed to run (exit ${rc}). A human needs to look." >/dev/null || true
  gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label agent:needs-human >/dev/null 2>&1 || true
  exit 0
fi

echo "--- fixer summary:"
tail -n 14 "$summary_file" || true

# Verify locally; only push if checks pass (and re-verify after any rebase).
check_log="$(mktemp)"
run_checks() {
  echo "--- make check"
  if ! make check > "$check_log" 2>&1; then
    return 1
  fi
  echo "--- Playwright e2e"
  if ! npm --prefix frontend run test:e2e >> "$check_log" 2>&1; then
    return 1
  fi
}
checks_ok=1
if ! run_checks; then
  checks_ok=0
fi

attempt=$((attempts + 1))
summary_excerpt="$(head -c 1200 "$summary_file")"
pushed=0
changed=0
push_failed=0
reverify_failed=0
if [ "$checks_ok" -eq 1 ] && [ -n "$(git status --porcelain)" ]; then
  changed=1
  git config user.name "homebar-agent"
  git config user.email "homebar-agent@users.noreply.github.com"
  git add -A
  git commit -q -m "Auto-fix failing checks for PR #${PR_NUMBER} (attempt ${attempt})"
  # Another workflow (conflict repair, review-loop revision, earlier fixer) may publish
  # while the agent runs. Fetch/rebase onto the latest branch head, re-verify the combined
  # tree, and retry the push.
  for push_attempt in 1 2 3; do
    if ! git fetch -q origin "$BRANCH"; then
      echo "fix: fetch of origin/$BRANCH failed (attempt $push_attempt)"
      sleep 2
      continue
    fi
    if ! git merge-base --is-ancestor "origin/$BRANCH" HEAD; then
      echo "fix: origin/$BRANCH moved during fix — rebasing local commit"
      if ! git rebase -q "origin/$BRANCH"; then
        git rebase --abort >/dev/null 2>&1 || true
        echo "fix: rebase onto origin/$BRANCH conflicted"
        break
      fi
      echo "fix: re-running verification after rebase"
      if ! run_checks; then
        checks_ok=0
        reverify_failed=1
        break
      fi
    fi
    if git push -q origin "HEAD:${BRANCH}"; then
      pushed=1
      break
    fi
    echo "fix: push attempt $push_attempt rejected — retrying after fetching latest $BRANCH"
    sleep 2
  done
fi
if [ "$pushed" -eq 1 ]; then
  commit_sha="$(git rev-parse --short HEAD)"
  echo "fix: pushed ${commit_sha} to ${BRANCH}"
  gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "<!-- homebar-agent:fix -->
### Auto-fix attempt ${attempt}

${summary_excerpt}

- **Result:** ✅ pushed \`${commit_sha}\` to \`${BRANCH}\` after \`make check\` + Playwright e2e passed locally. Checks are re-running." >/dev/null
  exit 0
fi
if [ "$changed" -eq 1 ] && [ "$pushed" -eq 0 ]; then
  push_failed=1
fi

# Not verified, nothing changed, or push rejected: discard the working tree, flag a human.
git reset -q --hard "origin/${BRANCH}" || true
git clean -fdq || true
if [ "$checks_ok" -ne 1 ]; then
  if [ "$reverify_failed" -eq 1 ]; then
    reason="checks were still failing after rebasing onto the latest branch (nothing pushed)"
  else
    reason="checks were still failing after the fixer's changes (nothing pushed)"
  fi
elif [ "$push_failed" -eq 1 ]; then
  reason="push to ${BRANCH} was rejected after retries (branch moved or update conflicted; nothing pushed)"
else
  reason="the fixer made no changes (nothing pushed)"
fi
tail -n 25 "$check_log" > /tmp/fix-check-tail.log || true
{
  printf '<!-- homebar-agent:fix -->\n### Auto-fix attempt %s\n\n%s\n\n- **Result:** ⚠️ %s.\n' "$attempt" "$summary_excerpt" "$reason"
  if [ "$checks_ok" -ne 1 ]; then
    printf '\n<details><summary>Local check tail</summary>\n\n```text\n'
    tail -n 20 /tmp/fix-check-tail.log || true
    printf '\n```\n\n</details>\n'
  fi
  printf '\nA human needs to look (labeled `agent:needs-human`).\n'
} > /tmp/fix-comment.md
gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body-file /tmp/fix-comment.md >/dev/null
gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label agent:needs-human >/dev/null 2>&1 || true
echo "fix: attempt ${attempt} unsuccessful (${reason}) — flagged for a human"
exit 0
