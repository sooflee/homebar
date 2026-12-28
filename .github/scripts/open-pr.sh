#!/usr/bin/env bash
# Commit the agent's changes, publish UI screenshots to the pr-assets branch, and open (or
# update) the pull request for the issue.
#
# Required env: ISSUE_NUMBER, AGENT_RESULT_FILE, GITHUB_REPOSITORY, GH_TOKEN
# Optional env: SHOT_DIR (screenshots dir), REPRO_LOG (text log), BASE_BRANCH (default main),
#               ASSET_BRANCH (default pr-assets)
set -euo pipefail

: "${ISSUE_NUMBER:?ISSUE_NUMBER must be set}"
: "${AGENT_RESULT_FILE:?AGENT_RESULT_FILE must be set}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
: "${GH_TOKEN:?GH_TOKEN must be set}"

# gh repo clone below talks to GitHub over https; in CI no git credential helper is set up
# by default, so wire gh's helper (it uses GH_TOKEN from the environment).
gh auth setup-git >/dev/null 2>&1 || true

# Optional PUSH_TOKEN (secret AGENT_PUSH_TOKEN: a fine-grained PAT or GitHub App token with
# Contents + Pull requests + Issues write). When set, pushes and PR creation happen as that
# identity instead of github-actions[bot]. GITHUB_TOKEN-created PRs get their pull_request
# workflows held in "action_required" ("Workflows will not run until approved by a user with
# write permissions"); a user/app token with write access lets CI/Review/Alignment run
# automatically. Without it everything still works, but those standalone runs need approval.
if [ -n "${PUSH_TOKEN:-}" ]; then
  export GH_TOKEN="$PUSH_TOKEN"
  git config --unset-all "http.https://github.com/.extraheader" >/dev/null 2>&1 || true
  git remote set-url origin "https://github.com/${GITHUB_REPOSITORY}.git"
  gh auth setup-git >/dev/null 2>&1 || true
fi

REPRO_LOG="${REPRO_LOG:-}"
SHOT_DIR="${SHOT_DIR:-}"
BASE_BRANCH="${BASE_BRANCH:-main}"
ASSET_BRANCH="${ASSET_BRANCH:-pr-assets}"
branch="agent/issue-${ISSUE_NUMBER}"

issue_title="$(gh issue view "$ISSUE_NUMBER" --json title -q .title)"

# 1. Branch + commit
git config user.name "homebar-agent[bot]"
git config user.email "homebar-agent@users.noreply.github.com"
git checkout -B "$branch" >/dev/null
git add -A
if git diff --cached --quiet; then
  echo "open-pr: agent produced no changes" >&2
  exit 1
fi
git commit -q -m "Implement #${ISSUE_NUMBER}: ${issue_title}"

# Rebase onto the latest main before pushing so the branch never regresses files main changed
# while the build was running (which also trips fine-grained PAT "workflow" scope checks on
# stale bases). On conflict, keep the un-rebased branch and let normal checks surface it.
if git fetch -q origin main >/dev/null 2>&1; then
  if ! git merge-base --is-ancestor origin/main HEAD; then
    echo "open-pr: rebasing onto latest origin/main"
    if ! git rebase -q origin/main; then
      echo "open-pr: rebase conflict — aborting rebase, pushing branch as-is" >&2
      git rebase --abort >/dev/null 2>&1 || true
    fi
  fi
fi
# With a writer PAT, keep the PR draft during the build loop so standalone
# CI/Review/Alignment/Fix runs wait until build.yml's mark_ready job finishes. Without a PAT
# GITHUB_TOKEN-created PRs already hold workflows in action_required, so keep the legacy
# non-draft behavior.
existing_pr="$(gh pr list --head "$branch" --state open --json number -q '.[0].number // ""')"
if [ -n "$existing_pr" ] && [ -n "${PUSH_TOKEN:-}" ]; then
  is_draft="$(gh pr view "$existing_pr" --json isDraft -q .isDraft)"
  if [ "$is_draft" != "true" ]; then
    echo "open-pr: converting PR #$existing_pr back to draft during build"
    gh pr ready "$existing_pr" --undo >/dev/null
  fi
fi
git push --force-with-lease origin "HEAD:refs/heads/${branch}" >/dev/null

# 2. Publish screenshots to the asset branch (keeps binaries out of main)
shot_files=()
if [ -n "$SHOT_DIR" ] && [ -d "$SHOT_DIR" ]; then
  while IFS= read -r -d '' f; do
    shot_files+=("$f")
  done < <(find "$SHOT_DIR" -maxdepth 1 -type f \( -name '*.png' -o -name '*.jpg' -o -name '*.jpeg' -o -name '*.webp' \) -print0 | sort -z)
fi

if [ "${#shot_files[@]}" -gt 0 ]; then
  assets_dir="$(mktemp -d)"
  gh repo clone "$GITHUB_REPOSITORY" "$assets_dir" -- --depth 1 >/dev/null 2>&1
  git -C "$assets_dir" config user.name "homebar-agent[bot]"
  git -C "$assets_dir" config user.email "homebar-agent@users.noreply.github.com"
  if git -C "$assets_dir" ls-remote --exit-code --heads origin "$ASSET_BRANCH" >/dev/null 2>&1; then
    git -C "$assets_dir" fetch -q origin "$ASSET_BRANCH"
    git -C "$assets_dir" checkout -q -B "$ASSET_BRANCH" FETCH_HEAD
  else
    git -C "$assets_dir" checkout -q --orphan "$ASSET_BRANCH"
    git -C "$assets_dir" rm -rfq --ignore-unmatch . >/dev/null 2>&1 || true
  fi
  rm -rf "${assets_dir:?}/issue-${ISSUE_NUMBER}"
  mkdir -p "$assets_dir/issue-${ISSUE_NUMBER}"
  for f in "${shot_files[@]}"; do
    cp "$f" "$assets_dir/issue-${ISSUE_NUMBER}/$(basename "$f")"
  done
  git -C "$assets_dir" add -A
  if ! git -C "$assets_dir" diff --cached --quiet; then
    git -C "$assets_dir" commit -q -m "Screenshots for issue #${ISSUE_NUMBER}"
    git -C "$assets_dir" push -q origin "$ASSET_BRANCH"
  fi
  rm -rf "$assets_dir"
fi

# 3. Render PR body
body_file="$(mktemp)"
python3 - "$AGENT_RESULT_FILE" "$ISSUE_NUMBER" "$GITHUB_REPOSITORY" "$ASSET_BRANCH" "$SHOT_DIR" "$REPRO_LOG" > "$body_file" <<'PY'
import json
import os
import sys

result_file, issue, repo, asset_branch, shot_dir, repro_log = sys.argv[1:7]
with open(result_file, encoding="utf-8") as fh:
    result = json.load(fh)

summary = (result.get("summary") or "").strip()
ui_validation = (result.get("ui_validation") or "").strip()
e2e_command = (result.get("e2e_command") or "").strip()
screenshots = result.get("screenshots") or []

repro_text = ""
if repro_log and os.path.exists(repro_log):
    lines = open(repro_log, encoding="utf-8", errors="replace").read().strip().splitlines()
    repro_text = "\n".join(lines[-40:])

goal_conflicts = result.get("goal_conflicts") or []

out = [f"Closes #{issue}", ""]
out.append(summary or "_No summary provided by the agent._")
if goal_conflicts:
    out += ["", "## ⚠️ Goal conflicts flagged by the agent", ""]
    out += [f"- {conflict}" for conflict in goal_conflicts]
out += ["", "## Verification", "", "- **`make check`** — passed in the build workflow"]
if repro_text:
    out += [
        "- **Repro gate (fail-before / pass-after)** — passed in the build workflow",
        "",
        "<details><summary>Repro gate log</summary>",
        "",
        "```text",
        repro_text,
        "```",
        "",
        "</details>",
    ]
if e2e_command:
    out.append(f"- **Playwright e2e** — `{e2e_command}` passed in the build workflow")

out += ["", "## UI validation & screenshots", ""]
if ui_validation:
    out.append(ui_validation)
elif not e2e_command:
    out.append("Not a frontend change (no Playwright validation requested by the agent).")

base_url = f"https://github.com/{repo}/blob/{asset_branch}/issue-{issue}"
published = []
if shot_dir and os.path.isdir(shot_dir):
    published = sorted(
        f for f in os.listdir(shot_dir) if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
    )

captions = {item.get("file"): item.get("caption") for item in screenshots if item.get("file")}
# Prefer the screenshots the agent explicitly described (ignores routine shots like
# landing.png taken by older or untouched e2e specs).
described = [name for name in published if name in captions]
if described:
    published = described
if published:
    out += ["", "Captured with headless Chromium at a mobile viewport (390x844).", ""]
    for name in published:
        caption = captions.get(name) or name
        url = f"{base_url}/{name}"
        out += [f"**{caption}**", "", f"![{caption}]({url}?raw=true)", "", f"[Open full size]({url})", ""]
elif screenshots:
    out += ["", "_The agent listed screenshots but none were found in SHOT_DIR._"]

print("\n".join(out))
PY

# 4. Create or update the PR
existing_pr="${existing_pr:-$(gh pr list --head "$branch" --state open --json number -q '.[0].number // ""')}"
if [ -n "$existing_pr" ]; then
  gh pr edit "$existing_pr" --body-file "$body_file" >/dev/null
  pr_url="$(gh pr view "$existing_pr" --json url -q .url)"
  echo "Updated PR #$existing_pr: $pr_url"
else
  # Agent PRs open as drafts when a writer PAT is available so standalone checks only run on
  # the final head SHA after build.yml's inline review/revision loop marks the PR ready.
  draft_flag=()
  if [ -n "${PUSH_TOKEN:-}" ]; then draft_flag=(--draft); fi
  pr_url="$(gh pr create "${draft_flag[@]}" --base "$BASE_BRANCH" --head "$branch" \
    --title "Implement #${ISSUE_NUMBER}: ${issue_title}" --body-file "$body_file")"
  echo "Opened PR: $pr_url"
fi

# 5. Carry lane labels from the issue and add the risk tier
MERGE_POLICY_SCRIPT="${MERGE_POLICY_SCRIPT:-scripts/merge_policy.py}"
label_args=()
while IFS= read -r label; do
  [ -n "$label" ] && label_args+=("$label")
done < <(gh issue view "$ISSUE_NUMBER" --json labels -q '.labels[].name | select(startswith("lane:"))')
risk="$(jq -r '.risk // "med"' "$AGENT_RESULT_FILE")"
# Never trust the write agent's risk tier blindly: escalate when the actual diff touches a
# protected path (auth/db/migrations/workflows/deploy/lockfiles/goals) or a low-tier diff is
# over the 300-line auto-merge budget (#171).
risk_files="$(mktemp)"
git diff --name-only "origin/${BASE_BRANCH}...HEAD" > "$risk_files" 2>/dev/null || true
read -r risk_adds risk_dels < <(git diff --numstat "origin/${BASE_BRANCH}...HEAD" 2>/dev/null \
  | awk '{a+=$1; d+=$2} END {print a+0, d+0}')
risk="$(python3 "$MERGE_POLICY_SCRIPT" --effective-risk --declared-risk "$risk" \
  --files-file "$risk_files" --additions "${risk_adds:-0}" --deletions "${risk_dels:-0}" 2>/dev/null || echo high)"
case "$risk" in
  low | med | high) label_args+=("risk:${risk}") ;;
  *) label_args+=("risk:high") ;;
esac
for label in "${label_args[@]}"; do
  gh pr edit "$pr_url" --add-label "$label" >/dev/null
done

echo "$pr_url"
