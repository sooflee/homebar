#!/usr/bin/env bash
# Comment on the issue explaining why an agent run failed and what a human needs to do.
# Called from the failure handlers in build.yml / groom.yml. Upserts one comment marked
# `<!-- homebar-agent:failure -->`.
#
# Env: GITHUB_REPOSITORY, ISSUE_NUMBER, GH_TOKEN, GITHUB_RUN_ID (set by Actions).
set -euo pipefail

: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
: "${ISSUE_NUMBER:?ISSUE_NUMBER must be set}"
: "${GH_TOKEN:?GH_TOKEN must be set}"

run_id="${GITHUB_RUN_ID:-}"
run_url="https://github.com/${GITHUB_REPOSITORY}/actions/runs/${run_id}"
failed_steps=""
if [ -n "$run_id" ]; then
  failed_steps="$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$run_id/jobs" \
    --jq '[.jobs[] | .steps[]? | select(.conclusion=="failure") | .name] | unique | join(", ")' \
    2>/dev/null || true)"
fi
# If the jobs API was unreadable (e.g. missing actions: read permission) or returned
# something that is not a plain step list, fall back to a readable placeholder.
case "$failed_steps" in
  ""|*"{"*|*"message"*|*"documentation_url"*) failed_steps="unknown step (could not read run jobs)" ;;
esac

case "$failed_steps" in
  *"Require groomed spec"*)
    hint="This issue has no groomed spec yet. Add the \`groom\` label, review the drafted spec, then add \`spec:approved\`." ;;
  *"Open pull request"*)
    hint="Creating/pushing the PR failed. Common causes: the \`AGENT_PUSH_TOKEN\` fine-grained PAT is missing the **Workflows: Read and write** permission when the branch touches a workflow file (e.g. \`.github/workflows/ci.yml\`), or the agent produced no changes. Check the run log for the exact git/gh error, fix the cause, then remove \`agent:needs-human\`." ;;
  *"Verify build"*|*"Repro gate"*|*"Playwright"*)
    hint="Verification failed even after the auto-fix attempts. Read the failing test/lint/e2e output in the run log, fix the cause (or adjust/regenerate the spec with \`groom\`), then remove \`agent:needs-human\` to retry." ;;
  *"Review loop"*)
    hint="The fresh reviewer still had must-fix findings after two revision rounds (or the review step errored). Read the PR's inline review comments and the run log; fix or close, then remove \`agent:needs-human\`." ;;
  *"Goal alignment"*)
    hint="Goal alignment needs a human decision: answer the question in the PR's alignment comment, then re-run alignment (\`gh workflow run alignment.yml -R ${GITHUB_REPOSITORY} -f pr_number=<N>\`)." ;;
  *"Draft spec"*|*"Validate spec output"*|*"Install agent CLI"*)
    hint="Spec grooming failed (agent error or invalid spec output). Check the run log, fix the cause (e.g. credentials/spec prompt), then re-add \`groom\`." ;;
  *)
    hint="Open the failed run log for the exact error, fix the cause, then remove \`agent:needs-human\` to let the Scheduler retry." ;;
esac

body_file="$(mktemp)"
cat > "$body_file" <<EOF
<!-- homebar-agent:failure -->
### ⚠️ Agent run failed — needs a human

- **Failed step(s):** ${failed_steps}
- **Run:** ${run_url}

**What's needed from you:** ${hint}

After fixing: remove the \`agent:needs-human\` label from this issue to re-queue it (the Scheduler triggers on label changes), or run \`gh workflow run build.yml -R ${GITHUB_REPOSITORY} -f issue_number=${ISSUE_NUMBER}\`.
EOF

comment_id="$(gh api "repos/$GITHUB_REPOSITORY/issues/$ISSUE_NUMBER/comments" --paginate \
  --jq '.[] | select(.body | contains("<!-- homebar-agent:failure -->")) | .id' | tail -n 1 || true)"
if [ -n "$comment_id" ]; then
  gh api --method PATCH "repos/$GITHUB_REPOSITORY/issues/comments/$comment_id" \
    -F "body=@$body_file" >/dev/null || true
else
  gh issue comment "$ISSUE_NUMBER" -R "$GITHUB_REPOSITORY" --body-file "$body_file" >/dev/null || true
fi
