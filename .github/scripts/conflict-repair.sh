#!/usr/bin/env bash
# Auto-repair merge conflicts on conflicting open pull requests, bounded.
#
# For each conflicting PR: merge latest `main` into the PR branch, let a write-mode agent
# resolve the conflict markers (keeping both main's and the PR's intent), verify locally
# (`make check` + Playwright e2e), and push the merge commit with PUSH_TOKEN so checks
# re-run. If resolution fails, abort the merge (nothing broken is pushed), comment once
# with the reason, and flag the PR `agent:needs-human`. Attempts are capped per PR.
#
# Triggered by the "Conflict repair" workflow on push to main, a 4-hourly schedule, or
# manually. Env: GITHUB_REPOSITORY, GH_TOKEN (read), PUSH_TOKEN (writer PAT) required;
# PR_NUMBERS (space-separated) or PR_NUMBER optional (empty = detect conflicting open PRs);
# MAX_CONFLICT_ATTEMPTS (default 2), FORCE=1 to ignore the cap / agent:needs-human skip;
# agent credentials via agent-run.sh env.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
: "${GH_TOKEN:?GH_TOKEN must be set}"
: "${PUSH_TOKEN:?PUSH_TOKEN (AGENT_PUSH_TOKEN) is required for conflict repair to push}"

MAX_ATTEMPTS="${MAX_CONFLICT_ATTEMPTS:-2}"
FORCE="${FORCE:-0}"
PR_NUMBERS="${PR_NUMBERS:-${PR_NUMBER:-}}"

find_conflicting_prs() {
  gh pr list --repo "$GITHUB_REPOSITORY" --state open --limit 50 \
    --json number,isDraft,isCrossRepository \
    --jq '.[] | select((.isDraft|not) and (.isCrossRepository|not)) | .number' |
    while read -r n; do
      [ -n "$n" ] || continue
      info="$(gh pr view "$n" --repo "$GITHUB_REPOSITORY" --json mergeable,mergeStateStatus)"
      m="$(printf '%s' "$info" | jq -r '.mergeable')"
      s="$(printf '%s' "$info" | jq -r '.mergeStateStatus')"
      if [ "$m" = "CONFLICTING" ] || [ "$s" = "DIRTY" ]; then
        printf '%s ' "$n"
      fi
    done
}

if [ -z "$PR_NUMBERS" ]; then
  PR_NUMBERS="$(find_conflicting_prs | xargs)"
fi
if [ -z "$PR_NUMBERS" ]; then
  echo "conflict-repair: no conflicting open PRs — nothing to do"
  exit 0
fi

# Use the writer PAT for pushes, comments, and labels (reads above used GH_TOKEN).
export GH_TOKEN="$PUSH_TOKEN"
git config --unset-all "http.https://github.com/.extraheader" >/dev/null 2>&1 || true
git remote set-url origin "https://github.com/${GITHUB_REPOSITORY}.git"
gh auth setup-git >/dev/null 2>&1 || true
git config user.name "homebar-agent"
git config user.email "homebar-agent@users.noreply.github.com"

for PR_NUMBER in $PR_NUMBERS; do
  echo "=== conflict-repair: PR #${PR_NUMBER} ==="
  if ! pr_info="$(gh pr view "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" \
    --json state,headRefName,isCrossRepository,isDraft,mergeable,mergeStateStatus,labels,body,title)"; then
    echo "conflict-repair: could not read PR #$PR_NUMBER — skipping"
    continue
  fi
  pr_state="$(printf '%s' "$pr_info" | jq -r '.state')"
  draft="$(printf '%s' "$pr_info" | jq -r '.isDraft')"
  cross="$(printf '%s' "$pr_info" | jq -r '.isCrossRepository')"
  mergeable="$(printf '%s' "$pr_info" | jq -r '.mergeable')"
  merge_state="$(printf '%s' "$pr_info" | jq -r '.mergeStateStatus')"
  BRANCH="$(printf '%s' "$pr_info" | jq -r '.headRefName')"
  labels="$(printf '%s' "$pr_info" | jq -r '[.labels[].name] | join(" ")')"
  pr_title="$(printf '%s' "$pr_info" | jq -r '.title')"
  pr_body="$(printf '%s' "$pr_info" | jq -r '.body // ""')"
  if [ "$pr_state" != "OPEN" ] || [ "$draft" = "true" ] || [ "$cross" = "true" ]; then
    echo "conflict-repair: PR #$PR_NUMBER is closed/draft/fork — skipping"
    continue
  fi
  case "$BRANCH" in
    dependabot/*)
      echo "conflict-repair: dependabot branch $BRANCH — skipping"
      continue
      ;;
  esac
  IS_DIRTY=0
  if [ "$mergeable" = "CONFLICTING" ] || [ "$merge_state" = "DIRTY" ]; then
    IS_DIRTY=1
  fi
  if [ "$IS_DIRTY" -ne 1 ] && [ "$FORCE" != "1" ]; then
    echo "conflict-repair: PR #$PR_NUMBER is not conflicting ($mergeable/$merge_state) — skipping"
    continue
  fi
  case " $labels " in
    *" agent:needs-human "*)
      if [ "$FORCE" != "1" ]; then
        echo "conflict-repair: PR #$PR_NUMBER is flagged agent:needs-human — skipping (use force=true to retry)"
        continue
      fi
      ;;
  esac
  ISSUE_NUMBER="$(printf '%s' "$pr_body" | grep -oE 'Closes #[0-9]+' | head -n 1 | grep -oE '[0-9]+' || true)"
  if [ -z "$ISSUE_NUMBER" ]; then
    ISSUE_NUMBER="$(printf '%s' "$BRANCH" | sed -nE 's#^agent/issue-([0-9]+).*#\1#p')"
  fi
  ISSUE_NUMBER="${ISSUE_NUMBER:-n/a}"

  comments_json="$(gh api "repos/$GITHUB_REPOSITORY/issues/$PR_NUMBER/comments" --paginate)"
  # Only failed attempts count against the cap; successful repairs may repeat as main moves.
  attempts="$(printf '%s' "$comments_json" | jq '[.[] | select(.body | contains("<!-- homebar-agent:conflict-repair-failed -->"))] | length')"
  if [ "$FORCE" != "1" ] && [ "$attempts" -ge "$MAX_ATTEMPTS" ]; then
    exhausted="$(printf '%s' "$comments_json" | jq '[.[] | select(.body | contains("<!-- homebar-agent:conflict-exhausted -->"))] | length')"
    if [ "$exhausted" -eq 0 ]; then
      gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "<!-- homebar-agent:conflict-exhausted -->
### Auto conflict repair stopped
I already tried **${attempts}** automatic conflict repair attempt(s) on this PR, so I'm not looping. A human needs to resolve the remaining conflicts.

- Rebase/merge \`main\` locally and push, or re-run the build.
- Retry explicitly: \`gh workflow run conflict-repair.yml -R ${GITHUB_REPOSITORY} -f pr_number=${PR_NUMBER} -f force=true\`." >/dev/null || true
      gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label agent:needs-human >/dev/null 2>&1 || true
    fi
    echo "conflict-repair: attempt cap reached ($attempts/$MAX_ATTEMPTS) for PR #$PR_NUMBER — flagged for a human"
    continue
  fi

  # Reset to a clean main before checking out the PR branch.
  git merge --abort >/dev/null 2>&1 || true
  git rebase --abort >/dev/null 2>&1 || true
  git fetch -q origin main "$BRANCH"
  git checkout -q -B "$BRANCH" "origin/$BRANCH"
  git reset -q --hard "origin/$BRANCH"
  git clean -fdq

  attempt=$((attempts + 1))
  merge_log="$(mktemp)"
  set +e
  git merge --no-edit origin/main > "$merge_log" 2>&1
  merge_rc=$?
  set -e
  conflicted="$(git diff --name-only --diff-filter=U)"
  initial_conflicted="$conflicted"
  if [ "$merge_rc" -ne 0 ] && [ -z "$conflicted" ]; then
    echo "--- merge failed without conflict markers:"
    tail -n 20 "$merge_log" || true
    git merge --abort >/dev/null 2>&1 || true
    gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "<!-- homebar-agent:conflict-repair -->
<!-- homebar-agent:conflict-repair-failed -->
### Auto conflict repair attempt ${attempt} — merge failed
Merging \`main\` into \`${BRANCH}\` failed without a resolvable conflict (see workflow logs). A human needs to look." >/dev/null || true
    gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label agent:needs-human >/dev/null 2>&1 || true
    continue
  fi

  summary_file="$(mktemp)"
  if [ "$merge_rc" -ne 0 ]; then
    deterministic_note=""
    if printf '%s\n' "$conflicted" | grep -qx 'docs/kb/graph.json'; then
      if python3 "$SCRIPT_DIR/resolve_graph_conflicts.py"; then
        conflicted="$(printf '%s\n' "$conflicted" | grep -vx 'docs/kb/graph.json' || true)"
        deterministic_note="Resolved docs/kb/graph.json deterministically (union of nodes/edges, no content collisions)."
      else
        echo "conflict-repair: deterministic graph.json resolution failed — falling back to the agent" >&2
      fi
    fi
    if [ -z "$conflicted" ]; then
      printf '%s\n' "$deterministic_note" > "$summary_file"
      echo "--- deterministic resolution: $deterministic_note"
    else
      echo "--- conflict files:"
      printf '%s\n' "$conflicted"
      context_file="$(mktemp)"
      {
        echo "# Conflict context"
        echo
        echo "- PR: #${PR_NUMBER} — ${pr_title}"
        echo "- Branch: \`${BRANCH}\` (issue #${ISSUE_NUMBER})"
        echo "- Base: \`main\`"
        echo
        if [ -n "$deterministic_note" ]; then
          echo "$deterministic_note"
          echo
        fi
        echo "## Conflicted files"
        printf '%s\n' "$conflicted" | sed 's/^/- `/; s/$/`/'
        echo
        echo "## PR body excerpt"
        printf '%s\n' "$pr_body" | head -c 2500
        echo
        echo
        echo "## git status (short)"
        echo '```text'
        git status --short | head -n 40 || true
        echo '```'
      } > "$context_file"
      prompt_file="$(mktemp)"
      sed "s|\${PR_NUMBER}|$PR_NUMBER|g; s|\${ISSUE_NUMBER}|$ISSUE_NUMBER|g; s|\${BRANCH}|$BRANCH|g" \
        "$SCRIPT_DIR/../agent/conflict-prompt.md" > "$prompt_file"
      {
        printf '\n\n'
        cat "$context_file"
      } >> "$prompt_file"

      echo "=== conflict-repair: running conflict agent on PR #$PR_NUMBER (attempt ${attempt}/${MAX_ATTEMPTS}) ==="
      agent_err="$(mktemp)"
      set +e
      AGENT_MODE=write "$SCRIPT_DIR/agent-run.sh" "$prompt_file" > "$summary_file" 2> "$agent_err"
      agent_rc=$?
      set -e
      if [ "$agent_rc" -ne 0 ]; then
        echo "conflict-repair: agent failed to run (exit $agent_rc)" >&2
        tail -n 30 "$agent_err" >&2 || true
        git merge --abort >/dev/null 2>&1 || true
        git reset -q --hard "origin/$BRANCH" || true
        git clean -fdq || true
        gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "<!-- homebar-agent:conflict-repair -->
<!-- homebar-agent:conflict-repair-failed -->
### Auto conflict repair attempt ${attempt} — agent error
The conflict-resolution agent failed to run (exit ${agent_rc}); nothing was pushed. A human needs to look." >/dev/null || true
        gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label agent:needs-human >/dev/null 2>&1 || true
        continue
      fi
      echo "--- conflict agent summary:"
      tail -n 16 "$summary_file" || true
    fi

    # Refuse to continue if markers remain unresolved.
    markers_left=0
    while IFS= read -r file; do
      [ -n "$file" ] || continue
      if grep -qE '^(<<<<<<<|=======|>>>>>>>)' "$file" 2>/dev/null; then
        markers_left=1
        echo "conflict-repair: conflict markers remain in $file" >&2
      fi
    done <<< "$initial_conflicted"
    if [ "$markers_left" -ne 0 ]; then
      git merge --abort >/dev/null 2>&1 || true
      git reset -q --hard "origin/$BRANCH" || true
      git clean -fdq || true
      gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "<!-- homebar-agent:conflict-repair -->
<!-- homebar-agent:conflict-repair-failed -->
### Auto conflict repair attempt ${attempt} — unresolved markers
Conflict markers were still present after the agent's edit (files: $(printf '%s' "$initial_conflicted" | tr '\n' ' ')); nothing was pushed. A human needs to resolve this." >/dev/null || true
      gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label agent:needs-human >/dev/null 2>&1 || true
      continue
    fi
    git add -A
    if ! GIT_EDITOR=true git commit -q -m "Merge main into ${BRANCH} (auto conflict repair for PR #${PR_NUMBER})"; then
      echo "conflict-repair: could not complete merge commit" >&2
      git merge --abort >/dev/null 2>&1 || true
      git reset -q --hard "origin/$BRANCH" || true
      git clean -fdq || true
      gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "<!-- homebar-agent:conflict-repair -->
<!-- homebar-agent:conflict-repair-failed -->
### Auto conflict repair attempt ${attempt} — commit failed
Could not complete the merge commit after conflict resolution; nothing was pushed. A human needs to look." >/dev/null || true
      gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label agent:needs-human >/dev/null 2>&1 || true
      continue
    fi
  fi

  # Verify locally; only push if everything passes.
  check_log="$(mktemp)"
  checks_ok=1
  echo "--- make check"
  if ! make check > "$check_log" 2>&1; then
    checks_ok=0
  fi
  if [ "$checks_ok" -eq 1 ]; then
    echo "--- Playwright e2e"
    if ! npm --prefix frontend run test:e2e >> "$check_log" 2>&1; then
      checks_ok=0
    fi
  fi
  summary_excerpt="$(head -c 1200 "$summary_file" 2>/dev/null || true)"
  if [ "$checks_ok" -ne 1 ]; then
    git reset -q --hard "origin/$BRANCH" || true
    git clean -fdq || true
    tail -n 25 "$check_log" > /tmp/conflict-check-tail.log || true
    {
      printf '<!-- homebar-agent:conflict-repair -->\n<!-- homebar-agent:conflict-repair-failed -->\n### Auto conflict repair attempt %s\n\n' "$attempt"
      if [ -n "$summary_excerpt" ]; then printf '%s\n\n' "$summary_excerpt"; fi
      printf 'Resolved conflicts in: %s\n\n' "$(printf '%s' "$initial_conflicted" | tr '\n' ' ')"
      printf -- '- **Result:** ⚠️ local `make check` / Playwright e2e failed after conflict resolution (nothing pushed).\n'
      printf '\n<details><summary>Local check tail</summary>\n\n```text\n'
      tail -n 20 /tmp/conflict-check-tail.log || true
      printf '\n```\n\n</details>\n\nA human needs to look (labeled `agent:needs-human`).\n'
    } > /tmp/conflict-comment.md
    gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body-file /tmp/conflict-comment.md >/dev/null || true
    gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label agent:needs-human >/dev/null 2>&1 || true
    echo "conflict-repair: checks failed after resolution on PR #$PR_NUMBER — flagged for a human"
    continue
  fi

  if git push -q origin "HEAD:${BRANCH}"; then
    sha="$(git rev-parse --short HEAD)"
    resolved_files="$(printf '%s' "$initial_conflicted" | tr '\n' ' ')"
    {
      printf '<!-- homebar-agent:conflict-repair -->\n### Auto conflict repair — resolved\n\n'
      if [ -n "$summary_excerpt" ]; then printf '%s\n\n' "$summary_excerpt"; fi
      if [ -n "$resolved_files" ]; then printf 'Conflicted files resolved: %s\n\n' "$resolved_files"; fi
      printf -- '- **Result:** ✅ merged latest `main` into `%s` and pushed `%s` after `make check` + Playwright e2e passed locally. Checks are re-running.\n' "$BRANCH" "$sha"
    } > /tmp/conflict-comment.md
    gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body-file /tmp/conflict-comment.md >/dev/null || true
    echo "conflict-repair: resolved conflicts and pushed ${sha} to ${BRANCH} for PR #$PR_NUMBER"
  else
    echo "conflict-repair: push to ${BRANCH} failed (remote may have moved) — flagging for a human" >&2
    git reset -q --hard "origin/$BRANCH" || true
    git clean -fdq || true
    gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "<!-- homebar-agent:conflict-repair -->
<!-- homebar-agent:conflict-repair-failed -->
### Auto conflict repair attempt ${attempt} — push failed
Conflicts were resolved and checks passed locally, but pushing to \`${BRANCH}\` failed (the branch may have moved during repair). Nothing was pushed; a human should retry." >/dev/null || true
    gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label agent:needs-human >/dev/null 2>&1 || true
  fi
done
