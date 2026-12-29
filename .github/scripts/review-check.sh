#!/usr/bin/env bash
# Fresh reviewer for a pull request.
#
# Runs the reviewer agent (read-only, fresh context) on PR #<pr_number>, validates its JSON
# verdict, posts a GitHub PR review (inline comments where a finding pins to a new-file diff
# line, plus a summary body), saves the result JSON to $REVIEW_RESULT_FILE, and sets labels:
#   clean          -> agent:reviewed (needs-revision removed)   exit 0
#   needs_revision -> needs-revision (agent:reviewed removed)   exit 1
#   blocked / errors                                             exit 2
#
# Usage: review-check.sh <pr_number>
# Requires: GH_TOKEN, GITHUB_REPOSITORY; agent credentials via agent-run.sh env.
set -euo pipefail

pr_number="${1:?usage: review-check.sh <pr_number>}"
: "${GH_TOKEN:?GH_TOKEN must be set}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROMPT_SRC="$SCRIPT_DIR/../agent/review-prompt.md"
REVIEW_RESULT_FILE="${REVIEW_RESULT_FILE:-/tmp/review-result.json}"

prompt_file="$(mktemp)"
raw_out="$(mktemp)"
verdict_json="$(mktemp)"
parse_err_file="$(mktemp)"

sed 's/${PR_NUMBER}/'"$pr_number"'/g' "$PROMPT_SRC" > "$prompt_file"
if ! bash "$SCRIPT_DIR/pr-context.sh" "$pr_number" >> "$prompt_file"; then
  echo "review: failed to pre-fetch PR context" >&2
  exit 2
fi

# Parse and validate the reviewer JSON (tolerating accidental code fences).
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
    print("ERROR: reviewer output did not contain a JSON object", file=sys.stderr)
    sys.exit(2)
try:
    obj = json.loads(raw[start : end + 1])
except json.JSONDecodeError as exc:
    print(f"ERROR: reviewer JSON is invalid: {exc}", file=sys.stderr)
    sys.exit(2)
if obj.get("verdict") not in {"clean", "needs_revision", "blocked"}:
    print(f"ERROR: unexpected verdict {obj.get('verdict')!r}", file=sys.stderr)
    sys.exit(2)
if not isinstance(obj.get("findings"), list):
    print("ERROR: findings must be a list", file=sys.stderr)
    sys.exit(2)
clean_findings = []
for i, f in enumerate(obj["findings"]):
    if not isinstance(f, dict):
        print(f"ERROR: findings[{i}] is not an object", file=sys.stderr)
        sys.exit(2)
    if f.get("severity") not in {"must_fix", "should_fix", "nit"}:
        print(f"ERROR: findings[{i}] has invalid severity {f.get('severity')!r}", file=sys.stderr)
        sys.exit(2)
    line = f.get("line")
    if line is not None and not isinstance(line, int):
        line = None
    clean_findings.append(
        {
            "severity": f["severity"],
            "category": str(f.get("category") or "bug"),
            "title": str(f.get("title") or "Finding"),
            "file": str(f.get("file") or ""),
            "line": line,
            "body": str(f.get("body") or ""),
        }
    )
if any(f["severity"] == "must_fix" for f in clean_findings) and obj["verdict"] != "needs_revision":
    print("ERROR: must_fix findings require verdict needs_revision", file=sys.stderr)
    sys.exit(2)
obj["findings"] = clean_findings
print(json.dumps(obj, ensure_ascii=False))
PY
}

# Run the reviewer; if the output is not valid JSON, retry once with a repair prompt.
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
  env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN AGENT_MODE=read "$SCRIPT_DIR/agent-run.sh" \
    "$current_prompt" > "$raw_out"
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    echo "review: reviewer agent run failed (exit $rc)" >&2
    tail -n 25 "$raw_out" >&2 || true
    exit 2
  fi
  if parse_verdict "$raw_out"; then
    break
  fi
  if [ "$attempt" -ge 2 ]; then
    echo "review: reviewer did not return valid JSON after $attempt attempts:" >&2
    cat "$parse_err_file" >&2 || true
    exit 2
  fi
  echo "review: attempt $attempt returned invalid JSON ($(cat "$parse_err_file")); retrying once" >&2
  attempt=$((attempt + 1))
done

cp "$verdict_json" "$REVIEW_RESULT_FILE"

# Post the review (inline comments validated against the PR diff, summary body) and set labels.
set +e
python3 - "$REVIEW_RESULT_FILE" "$pr_number" "$GITHUB_REPOSITORY" <<'PY'
import json
import os
import re
import subprocess
import sys

result_file, pr_number, repo = sys.argv[1:4]
obj = json.load(open(result_file, encoding="utf-8"))
findings = obj["findings"]
verdict = obj["verdict"]


def gh(*args, check=False, input_path=None):
    cmd = ["gh", *args]
    if input_path:
        cmd += ["--input", input_path]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip())
    return proc


def valid_new_lines(files):
    """Map path -> set of new-file line numbers present in the PR diff (patches)."""
    valid = {}
    for f in files:
        patch = f.get("patch") or ""
        lines = set()
        new_line = None
        for raw in patch.splitlines():
            match = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", raw)
            if match:
                new_line = int(match.group(1))
                continue
            if new_line is None:
                continue
            if raw.startswith("+") and not raw.startswith("+++"):
                lines.add(new_line)
                new_line += 1
            elif raw.startswith("-") and not raw.startswith("---"):
                continue
            elif raw.startswith(" "):
                lines.add(new_line)
                new_line += 1
        valid[f["filename"]] = lines
    return valid


files = json.loads(gh("api", f"repos/{repo}/pulls/{pr_number}/files", "--paginate").stdout or "[]")
commit_id = gh("pr", "view", str(pr_number), "--json", "headRefOid", "-q", ".headRefOid").stdout.strip()
valid = valid_new_lines(files)

inline_comments = []
unpinned = []
for f in findings:
    loc = f"{f['file']}:{f['line']}" if f.get("file") and f.get("line") is not None else (f.get("file") or "")
    if f.get("file") and isinstance(f.get("line"), int) and f["line"] in valid.get(f["file"], set()):
        body = f"**{f['severity']} · {f['category']}** — {f['title']}\n\n{f['body']}"
        inline_comments.append({"path": f["file"], "line": f["line"], "side": "RIGHT", "body": body})
    else:
        unpinned.append(f)

if verdict == "clean":
    verdict_line = "**Verdict:** ✅ Clean — no must-fix findings"
elif verdict == "needs_revision":
    verdict_line = "**Verdict:** ⚠️ Needs revision — must-fix findings below"
else:
    verdict_line = "**Verdict:** ⛔ Blocked — reviewer could not complete the review"

lines = [
    "<!-- homebar-agent:review -->",
    "### Fresh review (agent)",
    "",
    verdict_line,
    "",
    f"**Summary:** {str(obj.get('summary') or '').strip()}",
    "",
    f"**Checked:** {str(obj.get('what_was_checked') or '').strip()}",
    "",
    "#### Findings",
    "",
]
if not findings:
    lines.append("- None")
for f in findings:
    loc = ""
    if f.get("file"):
        loc = f" `{f['file']}" + (f":{f['line']}" if f.get("line") is not None else "") + "`"
    lines.append(f"- **{f['severity']}** ({f['category']}){loc} — {f['title']}")
if unpinned:
    lines += ["", "#### Details (not pinned to diff lines)", ""]
    for f in unpinned:
        loc = f"`{f['file']}` " if f.get("file") else ""
        lines.append(f"- **{f['severity']}** {loc}— {f['title']}: {f['body']}")
if verdict == "needs_revision":
    lines += [
        "",
        "_Every `must_fix` finding must be resolved (and `should_fix` fixed or answered) before merge._",
    ]
lines.append("")
lines.append("_Categories: bug / security / test / reuse / spec / docs. Direction & goals are checked separately by Goal alignment._")
review_body = "\n".join(lines)

payload = {
    "commit_id": commit_id,
    "event": "COMMENT",
    "body": review_body,
    "comments": inline_comments,
}
payload_file = "/tmp/review-payload.json"
with open(payload_file, "w", encoding="utf-8") as fh:
    json.dump(payload, fh)

posted = gh("api", "--method", "POST", f"repos/{repo}/pulls/{pr_number}/reviews", input_path=payload_file)
if posted.returncode != 0:
    print(
        f"review: review API failed ({posted.stderr.strip()}); falling back to a PR comment",
        file=sys.stderr,
    )
    fallback = "\n".join(lines + ["", "#### All findings", ""] + [
        f"- **{f['severity']}** ({f['category']}) `{f.get('file') or '—'}:{f.get('line') or '—'}` — {f['title']}: {f['body']}"
        for f in findings
    ])
    fb_file = "/tmp/review-fallback.md"
    open(fb_file, "w", encoding="utf-8").write(fallback)
    gh("api", "--method", "POST", f"repos/{repo}/issues/{pr_number}/comments", "-F", f"body=@{fb_file}")

labels_add = ["agent:reviewed"] if verdict == "clean" else (["needs-revision"] if verdict == "needs_revision" else ["agent:needs-human"])
labels_remove = ["needs-revision"] if verdict == "clean" else (["agent:reviewed"] if verdict == "needs_revision" else [])
for label in labels_add:
    gh("api", "--method", "POST", f"repos/{repo}/issues/{pr_number}/labels", "-f", f"labels[]={label}")
for label in labels_remove:
    gh("api", "--method", "DELETE", f"repos/{repo}/issues/{pr_number}/labels/{label}")

if posted.returncode == 0:
    print(f"review: posted review with {len(inline_comments)} inline comment(s)")
else:
    print("review: posted fallback PR comment", file=sys.stderr)
print(f"review: labels added={labels_add or 'none'} removed={labels_remove or 'none'}")
print(f"review: verdict={verdict} findings={len(findings)} inline={len(inline_comments)}")
must_fix = [f for f in findings if f["severity"] == "must_fix"]
for finding in must_fix:
    loc = (
        f"{finding['file']}:{finding['line']}"
        if finding.get("file") and finding.get("line") is not None
        else (finding.get("file") or "—")
    )
    print(f"review: must_fix {loc} — {finding['title']}")
if verdict == "needs_revision":
    print(
        f"::error title=Review needs revision::"
        f"{len(must_fix)} must-fix finding(s) in PR #{pr_number} — see posted review comments"
    )
elif verdict != "clean":
    print(f"::error title=Review blocked::reviewer verdict={verdict} for PR #{pr_number}")
summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
if summary_path:
    summary_lines = [
        f"## Review: {verdict}",
        "",
        f"- Findings: {len(findings)}",
        f"- Must fix: {len(must_fix)}",
        f"- Inline comments: {len(inline_comments)}",
    ]
    if must_fix:
        summary_lines += ["", "### Must-fix findings", ""]
        summary_lines += [
            f"- `{f['file']}:{f['line']}` — {f['title']}"
            if f.get("file") and f.get("line") is not None
            else f"- `{f.get('file') or '—'}` — {f['title']}"
            for f in must_fix
        ]
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(summary_lines) + "\n")
PY
post_rc=$?
set -e
if [ "$post_rc" -ne 0 ]; then
  echo "review: posting review failed" >&2
  exit 2
fi

verdict="$(jq -r '.verdict' "$REVIEW_RESULT_FILE")"
case "$verdict" in
  clean)
    echo "review: exit 0 — clean review"
    exit 0
    ;;
  needs_revision)
    echo "review: exit 1 — needs-revision blocks merge until must-fix findings are resolved"
    exit 1
    ;;
  *)
    echo "review: exit 2 — reviewer verdict=${verdict:-unknown} (blocked/error)" >&2
    exit 2
    ;;
esac
