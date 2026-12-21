#!/usr/bin/env bash
# Goal alignment gate for a pull request.
#
# Runs the alignment agent (read-only) on PR #<pr_number>, validates its JSON verdict, upserts
# a PR comment, and sets the labels:
#   goal:aligned              + exit 0  when the PR is aligned with docs/GOALS.md + graph.json
#   needs-goal-confirmation   + exit 1  when a human must confirm or define the goal
#   harness/prefetch errors     exit 2
#
# Usage: .github/scripts/alignment-check.sh <pr_number>
# Requires: GH_TOKEN, GITHUB_REPOSITORY; agent credentials via agent-run.sh env.
set -euo pipefail

pr_number="${1:?usage: alignment-check.sh <pr_number>}"
: "${GH_TOKEN:?GH_TOKEN must be set}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
prompt_file="$(mktemp)"
raw_out="$(mktemp)"
verdict_json="$(mktemp)"
body_file="$(mktemp)"

sed 's/${PR_NUMBER}/'"$pr_number"'/g' "$SCRIPT_DIR/../agent/alignment-prompt.md" > "$prompt_file"
if ! bash "$SCRIPT_DIR/pr-context.sh" "$pr_number" >> "$prompt_file"; then
  echo "alignment: failed to pre-fetch PR context" >&2
  exit 2
fi

parse_err_file="$(mktemp)"

# Parse and validate the agent's JSON verdict (tolerating accidental code fences).
parse_verdict() {
  python3 - "$1" > "$verdict_json" 2> "$parse_err_file" <<'PY'
import json
import re
import sys

raw = open(sys.argv[1], encoding="utf-8").read().strip()
if raw.startswith("```"):
    raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
start, end = raw.find("{"), raw.rfind("}")
if start == -1 or end == -1:
    print("ERROR: agent output did not contain a JSON object", file=sys.stderr)
    sys.exit(2)
try:
    obj = json.loads(raw[start : end + 1])
except json.JSONDecodeError as exc:
    print(f"ERROR: agent JSON is invalid: {exc}", file=sys.stderr)
    sys.exit(2)
missing = [k for k in ("aligned", "verdict", "goal_ids", "summary") if k not in obj]
if missing:
    print(f"ERROR: agent JSON missing fields: {missing}", file=sys.stderr)
    sys.exit(2)
if not isinstance(obj["aligned"], bool):
    print("ERROR: 'aligned' must be a boolean", file=sys.stderr)
    sys.exit(2)
if obj["verdict"] not in {"aligned", "needs_goal_confirmation", "off_goal"}:
    print(f"ERROR: unexpected verdict {obj['verdict']!r}", file=sys.stderr)
    sys.exit(2)
if (obj["verdict"] == "aligned") != obj["aligned"]:
    print("ERROR: inconsistent 'aligned' and 'verdict'", file=sys.stderr)
    sys.exit(2)
print(json.dumps(obj, ensure_ascii=False))
PY
}

# Run the agent; if its output is not valid JSON for the schema, retry once with a repair
# prompt that includes the validation error and the previous raw reply.
attempt=1
while true; do
  current_prompt="$prompt_file"
  if [ "$attempt" -gt 1 ]; then
    repair_prompt="$(mktemp)"
    {
      printf '%s\n' "Your previous reply was not valid JSON for the required schema. Validation errors:"
      cat "$parse_err_file" || true
      printf '\n\nRe-read the instructions below and return ONLY one corrected, valid JSON object matching the schema exactly (double quotes, no comments, no trailing commas, no markdown fences).\n\n'
      cat "$prompt_file"
      printf '\n\nYour previous reply (raw):\n<<<PREVIOUS\n'
      cat "$raw_out"
      printf '\nPREVIOUS>>>\n'
    } > "$repair_prompt"
    current_prompt="$repair_prompt"
  fi

  set +e
  env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN AGENT_MODE="${AGENT_MODE:-read}" \
    "$SCRIPT_DIR/agent-run.sh" "$current_prompt" > "$raw_out"
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    echo "alignment: agent run failed (exit $rc)" >&2
    tail -n 25 "$raw_out" >&2 || true
    exit 1
  fi

  if parse_verdict "$raw_out"; then
    break
  fi
  if [ "$attempt" -ge 2 ]; then
    echo "alignment: agent did not return valid JSON after $attempt attempts:" >&2
    cat "$parse_err_file" >&2 || true
    exit 1
  fi
  echo "alignment: attempt $attempt returned invalid JSON ($(cat "$parse_err_file")); retrying once with a repair prompt" >&2
  attempt=$((attempt + 1))
done

# Render the PR comment body.
python3 - "$verdict_json" "$pr_number" "$GITHUB_REPOSITORY" > "$body_file" <<'PY'
import json
import sys

obj = json.load(open(sys.argv[1], encoding="utf-8"))
pr_number, repo = sys.argv[2], sys.argv[3]
aligned = obj["aligned"]
goal_ids = obj.get("goal_ids") or []
graph_nodes = obj.get("graph_nodes") or []
concerns = obj.get("concerns") or []
missing = obj.get("missing_from_graph") or []
suggestions = obj.get("suggested_graph_updates") or []

lines = ["<!-- homebar-agent:alignment -->", "### Goal alignment check (agent)", ""]
if aligned:
    lines.append("**Verdict:** ✅ Aligned with the project goals")
else:
    lines.append("**Verdict:** ⚠️ Needs human confirmation — not clearly on goal")
lines.append("")
lines.append(f"**Goals served:** {', '.join(goal_ids) if goal_ids else '—'}")
nodes = ", ".join(f"`{n}`" for n in graph_nodes) if graph_nodes else "—"
lines.append(f"**Knowledge graph nodes:** {nodes}")
lines += ["", f"**Summary:** {str(obj['summary']).strip()}", ""]
lines.append("**Concerns:**")
lines += [f"- {c}" for c in concerns] or ["- None"]
if missing:
    lines += ["", "**Missing from graph:**"] + [f"- {m}" for m in missing]
if suggestions:
    lines += ["", "**Suggested graph updates:**"] + [f"- {s}" for s in suggestions]

if not aligned:
    question = (obj.get("human_question") or "").strip() or "Please confirm whether this PR is on goal."
    lines += [
        "",
        "### 🖐 Human intervention needed",
        "",
        f"> {question}",
        "",
        "**How to resolve:** reply on this PR with the goal decision, then:",
        "- if the goal is changing: update `docs/GOALS.md` and `docs/kb/graph.json` in a "
        "human-approved PR, then re-run **Goal alignment**;",
        "- if the existing goal stands: re-run **Goal alignment** "
        "(`gh workflow run alignment.yml -f pr_number=" + pr_number + "`).",
        "",
        "The alignment check stays red and the PR must not merge until a human resolves this.",
    ]

lines += [
    "",
    f"_Checked against [`docs/GOALS.md`](https://github.com/{repo}/blob/main/docs/GOALS.md) "
    f"and [`docs/kb/graph.json`](https://github.com/{repo}/blob/main/docs/kb/graph.json)._",
]
print("\n".join(lines))
PY

# Upsert the comment (edits the previous alignment comment on re-runs).
comment_id="$(gh api "repos/$GITHUB_REPOSITORY/issues/$pr_number/comments" --paginate \
  --jq '.[] | select(.body | contains("<!-- homebar-agent:alignment -->")) | .id' | tail -n 1 || true)"
if [ -n "$comment_id" ]; then
  gh api --method PATCH "repos/$GITHUB_REPOSITORY/issues/comments/$comment_id" \
    -F "body=@$body_file" >/dev/null
else
  gh issue comment "$pr_number" --body-file "$body_file" >/dev/null
fi

aligned="$(jq -r '.aligned' "$verdict_json")"
verdict="$(jq -r '.verdict' "$verdict_json")"

if [ "$aligned" = "true" ]; then
  gh api --method POST "repos/$GITHUB_REPOSITORY/issues/$pr_number/labels" \
    -f "labels[]=goal:aligned" >/dev/null
  gh api --method DELETE \
    "repos/$GITHUB_REPOSITORY/issues/$pr_number/labels/needs-goal-confirmation" \
    >/dev/null 2>&1 || true
else
  gh api --method POST "repos/$GITHUB_REPOSITORY/issues/$pr_number/labels" \
    -f "labels[]=needs-goal-confirmation" >/dev/null
  gh api --method DELETE "repos/$GITHUB_REPOSITORY/issues/$pr_number/labels/goal:aligned" \
    >/dev/null 2>&1 || true
fi

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  {
    echo "## Goal alignment: ${verdict}"
    echo
    jq -r '.summary' "$verdict_json"
    echo
    jq -r 'if (.human_question // "") != "" then "**Human question:** " + .human_question else empty end' "$verdict_json"
  } >> "$GITHUB_STEP_SUMMARY"
fi

if [ "$aligned" = "true" ]; then
  echo "Alignment PASSED: goals $(jq -r '.goal_ids | join(", ")' "$verdict_json")"
  exit 0
fi
echo "Alignment REQUIRES HUMAN INTERVENTION: verdict=$verdict"
jq -r 'if (.human_question // "") != "" then "Human question: " + .human_question else empty end' "$verdict_json"
exit 1
