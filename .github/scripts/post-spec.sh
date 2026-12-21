#!/usr/bin/env bash
# Post an agent-drafted spec to the issue as a comment (updating the previous draft if it
# exists), then move the issue from `groom` to `spec:ready-for-review`.
#
# Usage: .github/scripts/post-spec.sh <spec-file>
# Requires: ISSUE_NUMBER, GITHUB_REPOSITORY, GH_TOKEN
set -euo pipefail

spec_file="${1:?usage: post-spec.sh <spec-file>}"
: "${ISSUE_NUMBER:?ISSUE_NUMBER must be set}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
: "${GH_TOKEN:?GH_TOKEN must be set}"

body_file="$(mktemp)"
{
  printf '<!-- homebar-agent:spec -->\n'
  printf '### Drafted spec (agent)\n\n'
  printf '> Review this draft, edit it if needed, then add the `spec:approved` label. Re-apply `groom` to regenerate.\n\n'
  cat "$spec_file"
} > "$body_file"

comment_id="$(gh api "repos/$GITHUB_REPOSITORY/issues/$ISSUE_NUMBER/comments" --paginate \
  --jq '.[] | select(.body | contains("<!-- homebar-agent:spec -->")) | .id' | tail -n 1 || true)"

if [ -n "$comment_id" ]; then
  gh api --method PATCH "repos/$GITHUB_REPOSITORY/issues/comments/$comment_id" \
    -F "body=@$body_file" >/dev/null
  echo "Updated spec comment $comment_id on #$ISSUE_NUMBER"
else
  gh issue comment "$ISSUE_NUMBER" --body-file "$body_file" >/dev/null
  echo "Posted spec comment on #$ISSUE_NUMBER"
fi

was_auto_groom=0
if gh api "repos/$GITHUB_REPOSITORY/issues/$ISSUE_NUMBER/labels" --jq '.[].name' 2>/dev/null \
  | grep -qx 'agent:grooming'; then
  was_auto_groom=1
fi

gh api --method POST "repos/$GITHUB_REPOSITORY/issues/$ISSUE_NUMBER/labels" \
  -f "labels[]=spec:ready-for-review" >/dev/null
gh api --method DELETE "repos/$GITHUB_REPOSITORY/issues/$ISSUE_NUMBER/labels/groom" >/dev/null 2>&1 || true
gh api --method DELETE "repos/$GITHUB_REPOSITORY/issues/$ISSUE_NUMBER/labels/agent:grooming" >/dev/null 2>&1 || true

# Auto-groomed specs never inherit a pre-spec approval: clear spec:approved so the spec
# returns to the human as spec:ready-for-review for confirmation before any build.
if [ "$was_auto_groom" -eq 1 ]; then
  gh api --method DELETE "repos/$GITHUB_REPOSITORY/issues/$ISSUE_NUMBER/labels/spec:approved" >/dev/null 2>&1 || true
  echo "post-spec: auto-groomed spec — cleared inherited spec:approved; awaiting human approval"
fi
