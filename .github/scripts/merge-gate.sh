#!/usr/bin/env bash
# Low-risk merge gate: when a PR has risk:low + goal:aligned + agent:reviewed, none of the
# blocking labels, MERGEABLE state and ALL required checks green, squash-merge it (deleting
# the branch) using the writer PAT so push workflows on main run.
#
# Replaces native GitHub auto-merge + branch protection, which are unavailable on this
# private repo under GitHub Free. Run from the Merge gate workflow on check completions,
# PR label/sync events, or manually.
#
# Env: GH_TOKEN (writer PAT preferred), GITHUB_REPOSITORY; PR_NUMBER (manual) or
#      HEAD_BRANCH (workflow_run); REQUIRED_CHECKS (default "api web e2e review alignment").
set -euo pipefail

: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
: "${GH_TOKEN:?GH_TOKEN must be set}"
REQUIRED_CHECKS="${REQUIRED_CHECKS:-api web e2e review alignment}"
REQUIRED_LABELS="risk:low goal:aligned agent:reviewed"
BLOCKING_LABELS="needs-goal-confirmation needs-revision agent:needs-human blocked:conflict blocked:dependency"
# Reads use GH_TOKEN (the workflow GITHUB_TOKEN, which has checks: read). Only the merge
# itself uses MERGE_TOKEN (AGENT_PUSH_TOKEN) so post-merge push workflows run.
MERGE_TOKEN="${MERGE_TOKEN:-$GH_TOKEN}"
PR_NUMBER="${PR_NUMBER:-}"

if [ -z "$PR_NUMBER" ]; then
  if [ -z "${HEAD_BRANCH:-}" ]; then
    echo "merge-gate: no PR number or branch given — skipping"
    exit 0
  fi
  PR_NUMBER="$(gh pr list --repo "$GITHUB_REPOSITORY" --head "$HEAD_BRANCH" --state open --json number -q '.[0].number // ""')"
  if [ -z "$PR_NUMBER" ]; then
    echo "merge-gate: no open PR for branch '$HEAD_BRANCH' — skipping"
    exit 0
  fi
fi

info="$(gh pr view "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" \
  --json state,isDraft,labels,mergeable,mergeStateStatus,headRefName,statusCheckRollup)"
state="$(printf '%s' "$info" | jq -r '.state')"
draft="$(printf '%s' "$info" | jq -r '.isDraft')"
branch="$(printf '%s' "$info" | jq -r '.headRefName')"
mergeable="$(printf '%s' "$info" | jq -r '.mergeable')"
labels="$(printf '%s' "$info" | jq -r '[.labels[].name] | join(" ")')"

if [ "$state" != "OPEN" ] || [ "$draft" = "true" ]; then
  echo "merge-gate: PR #$PR_NUMBER is $state$( [ "$draft" = "true" ] && echo ' (draft)') — skipping"
  exit 0
fi

is_dependabot=0
case "$branch" in
  dependabot/*) is_dependabot=1 ;;
esac
if [ "$is_dependabot" -eq 1 ]; then
  # Dependabot PR workflows get no repository secrets, so AI review/alignment cannot run.
  # For grouped dependency bumps, CI checks + risk:low + no blocking labels are enough.
  echo "merge-gate: dependabot PR — requiring CI checks (api web e2e) + risk:low only"
  REQUIRED_LABELS="risk:low"
  REQUIRED_CHECKS="api web e2e"
fi

echo "merge-gate: PR #$PR_NUMBER branch=$branch mergeable=$mergeable labels=$labels dependabot=$is_dependabot"

skip() {
  echo "merge-gate: not merging yet — $1"
  exit 0
}

for label in $REQUIRED_LABELS; do
  case " $labels " in *" $label "*) ;; *) skip "missing label $label" ;; esac
done
for label in $BLOCKING_LABELS; do
  case " $labels " in *" $label "*) skip "has blocking label $label" ;; esac
done

if [ "$mergeable" = "CONFLICTING" ]; then
  marker="<!-- homebar-agent:merge-conflict -->"
  comments="$(gh pr view "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --json comments --jq '[.comments[].body] | join("\n")')"
  case "$comments" in
    *"$marker"*) ;;
    *)
      gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body "$marker
### Merge gate: branch is out of date / conflicting
This low-risk PR is ready by labels and checks but cannot be merged automatically because \`main\` moved and the branch conflicts. Please rebase/update the branch, or re-run the build to regenerate it." >/dev/null || true
      ;;
  esac
  skip "mergeable=CONFLICTING (needs rebase)"
fi

# Every required check must exist and be SUCCESS. statusCheckRollup items are either
# CheckRun (name + conclusion/status) or StatusContext (context + state).
missing=""
for check in $REQUIRED_CHECKS; do
  status="$(printf '%s' "$info" | jq -r --arg name "$check" '
    (.statusCheckRollup // [])
    | map(select((.name // .context // "") == $name))
    | map(if .conclusion then (.conclusion | ascii_downcase) else ((.state // "pending") | ascii_downcase) end)
    | if length == 0 then "missing"
      elif all(. == "success") then "success"
      else (map(select(. != "success")) | join(","))
      end
  ')"
  if [ "$status" != "success" ]; then
    missing="$missing $check=$status"
  fi
done
if [ -n "$missing" ]; then
  skip "required checks not green:$missing"
fi

echo "merge-gate: all gates green on PR #$PR_NUMBER — squash merging"
gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label automerge >/dev/null 2>&1 || true
GH_TOKEN="$MERGE_TOKEN" gh pr merge "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --squash --delete-branch
echo "merge-gate: merged PR #$PR_NUMBER"
