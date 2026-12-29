#!/usr/bin/env bash
# Risk-tier merge gate: risk:low and small risk:med PRs (<=300 changed lines, no protected
# paths per scripts/merge_policy.py) with goal:aligned + agent:reviewed, no blocking labels,
# MERGEABLE state and ALL required checks green are squash-merged (deleting the branch) using
# the writer PAT so push workflows on main run. risk:high, large med diffs, and med PRs
# touching auth/db/migrations/workflows/deploy/lockfiles stay for a human.
#
# Replaces native GitHub auto-merge + branch protection, which are unavailable on this
# private repo under GitHub Free. Run from the Merge gate workflow on check completions,
# PR label/sync events, or manually.
#
# Env: GH_TOKEN (writer PAT preferred), GITHUB_REPOSITORY; PR_NUMBER (manual) or
#      HEAD_BRANCH (workflow_run); REQUIRED_CHECKS (default "api web e2e e2e-webkit review alignment").
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
: "${GH_TOKEN:?GH_TOKEN must be set}"
REQUIRED_CHECKS="${REQUIRED_CHECKS:-api web e2e e2e-webkit review alignment}"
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
  --json state,isDraft,labels,mergeable,mergeStateStatus,headRefName,headRefOid,additions,deletions,files)"
state="$(printf '%s' "$info" | jq -r '.state')"
head_sha="$(printf '%s' "$info" | jq -r '.headRefOid')"
draft="$(printf '%s' "$info" | jq -r '.isDraft')"
branch="$(printf '%s' "$info" | jq -r '.headRefName')"
mergeable="$(printf '%s' "$info" | jq -r '.mergeable')"
labels="$(printf '%s' "$info" | jq -r '[.labels[].name] | join(" ")')"
additions="$(printf '%s' "$info" | jq -r '.additions // 0')"
deletions="$(printf '%s' "$info" | jq -r '.deletions // 0')"
files_file="$(mktemp)"
printf '%s' "$info" | jq -r '.files[]?.path // empty' > "$files_file"

if [ "$state" != "OPEN" ] || [ "$draft" = "true" ]; then
  echo "merge-gate: PR #$PR_NUMBER is $state$( [ "$draft" = "true" ] && echo ' (draft)') — skipping"
  exit 0
fi

is_dependabot=0
case "$branch" in
  dependabot/*) is_dependabot=1 ;;
esac
echo "merge-gate: PR #$PR_NUMBER branch=$branch mergeable=$mergeable labels=$labels dependabot=$is_dependabot"

skip() {
  echo "merge-gate: not merging yet — $1"
  exit 0
}

policy_mode="$(python3 "$SCRIPT_DIR/../../scripts/merge_policy.py" \
  --labels "$labels" \
  --files-file "$files_file" \
  --additions "$additions" \
  --deletions "$deletions" \
  --dependabot "$is_dependabot" 2>&1)" || {
  skip "$policy_mode"
}
case "$policy_mode" in
  low)
    REQUIRED_LABELS="risk:low goal:aligned agent:reviewed"
    ;;
  med)
    REQUIRED_LABELS="risk:med goal:aligned agent:reviewed"
    echo "merge-gate: risk:med auto-merge policy satisfied (${additions}+${deletions} lines, no protected paths)"
    ;;
  dependabot)
    # Dependabot PR workflows get no repository secrets, so AI review/alignment cannot run.
    # For grouped dependency bumps, CI checks + risk:low + no blocking labels are enough.
    echo "merge-gate: dependabot PR — requiring CI checks (api web e2e e2e-webkit) + risk:low only"
    REQUIRED_LABELS="risk:low"
    REQUIRED_CHECKS="api web e2e e2e-webkit"
    ;;
  *)
    skip "unexpected merge policy mode '$policy_mode'"
    ;;
esac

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
This low-risk PR is ready by labels and checks but cannot be merged automatically because \`main\` moved and the branch conflicts. The **Conflict repair** workflow will attempt an automated merge + agent conflict resolution; if it cannot resolve safely it will comment and flag \`agent:needs-human\` (or run it manually: \`gh workflow run conflict-repair.yml -R $GITHUB_REPOSITORY -f pr_number=$PR_NUMBER\`)." >/dev/null || true
      ;;
  esac
  skip "mergeable=CONFLICTING (needs rebase)"
fi

# Every required check must exist and be SUCCESS. Read check-runs + commit statuses via REST
# (GraphQL statusCheckRollup needs extra Actions access for checkSuite.workflowRun).
checks_file="$(mktemp)"
gh api --paginate "repos/$GITHUB_REPOSITORY/commits/$head_sha/check-runs?per_page=100" \
  --jq '.check_runs[] | "\(.name)\t\(.status)\t\(.conclusion // "")"' > "$checks_file" 2>/dev/null || true
gh api "repos/$GITHUB_REPOSITORY/commits/$head_sha/status" \
  --jq '.statuses[] | "\(.context)\tcompleted\t\(.state)"' >> "$checks_file" 2>/dev/null || true

missing=""
for check in $REQUIRED_CHECKS; do
  status="$(python3 - "$check" "$checks_file" <<'PYCHECK'
import sys
name, path = sys.argv[1], sys.argv[2]
rows = [line.split("\t") for line in open(path, encoding="utf-8").read().splitlines() if line.strip()]
matches = [r for r in rows if r and r[0] == name]
if not matches:
    print("missing")
    sys.exit(0)
# Draft PR events create skipped duplicate check-runs for the same SHA (CI/Review/Alignment
# guards); ignore those when a real run succeeded. If every run is skipped, still fail closed.
active = [
    r for r in matches
    if not (len(r) >= 3 and r[1] == "completed" and r[2].lower() == "skipped")
]
if not active:
    print("skipped")
elif all(len(r) >= 3 and r[1] == "completed" and r[2].lower() == "success" for r in active):
    print("success")
else:
    bad = [
        f"{r[1]}/{r[2] if len(r) > 2 else '?'}"
        for r in active
        if not (len(r) >= 3 and r[1] == "completed" and r[2].lower() == "success")
    ]
    print(",".join(bad) or "pending")
PYCHECK
)"
  if [ "$status" != "success" ]; then
    missing="$missing $check=$status"
  fi
done
if [ -n "$missing" ]; then
  skip "required checks not green:$missing"
fi

echo "merge-gate: all gates green on PR #$PR_NUMBER — squash merging"
gh pr edit "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --add-label automerge >/dev/null 2>&1 || true
merged=0
for attempt in 1 2 3; do
  if GH_TOKEN="$MERGE_TOKEN" gh pr merge "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --squash --delete-branch; then
    merged=1
    break
  fi
  echo "merge-gate: merge attempt $attempt failed (base branch may have moved) — retrying shortly"
  sleep 5
done
if [ "$merged" -ne 1 ]; then
  echo "merge-gate: could not merge PR #$PR_NUMBER after 3 attempts — will retry on next gate event"
  exit 0
fi
echo "merge-gate: merged PR #$PR_NUMBER"
