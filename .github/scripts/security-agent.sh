#!/usr/bin/env bash
# Security audit agent: read-only LLM security review of the repo; opens a small number of
# evidence-backed `idea` issues labeled `security` + `source:security-audit` for human triage.
# Never writes code, opens PRs, or probes production.
#
# Usage: security-agent.sh [--dry-run]
# Env: GH_TOKEN, GITHUB_REPOSITORY (required); MAX_FINDINGS (default 4);
#      ISSUE_ASSIGNEE (default sooflee); DRY_RUN=1 or --dry-run;
#      agent credentials via agent-run.sh env.
set -euo pipefail

DRY_RUN="${DRY_RUN:-0}"
[ "${1:-}" = "--dry-run" ] && DRY_RUN=1

: "${GH_TOKEN:?GH_TOKEN must be set}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
MAX_FINDINGS="${MAX_FINDINGS:-4}"
ISSUE_ASSIGNEE="${ISSUE_ASSIGNEE:-sooflee}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROMPT_SRC="$SCRIPT_DIR/../agent/security-prompt.md"
raw_out="$(mktemp)"
parsed_json="$(mktemp)"
parse_err_file="$(mktemp)"

parse_findings() {
  python3 - "$1" "$MAX_FINDINGS" > "$parsed_json" 2> "$parse_err_file" <<'PY'
import json
import re
import sys

raw = open(sys.argv[1], encoding="utf-8").read().strip()
max_findings = int(sys.argv[2])
if raw.startswith("```"):
    raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
start, end = raw.find("{"), raw.rfind("}")
if start == -1 or end == -1:
    print("ERROR: security agent output did not contain a JSON object", file=sys.stderr)
    sys.exit(2)
try:
    obj = json.loads(raw[start : end + 1])
except json.JSONDecodeError as exc:
    print(f"ERROR: security JSON is invalid: {exc}", file=sys.stderr)
    sys.exit(2)
if not isinstance(obj.get("findings"), list):
    print("ERROR: 'findings' must be a list", file=sys.stderr)
    sys.exit(2)

allowed_lanes = {"bug", "feature", "test", "refactor"}
allowed_sev = {"high", "med", "low"}
valid = []
dropped = []
for i, item in enumerate(obj["findings"]):
    if not isinstance(item, dict):
        dropped.append(f"findings[{i}] is not an object")
        continue
    title = str(item.get("title") or "").strip()
    lane = str(item.get("lane") or "").strip()
    goal_ids = (
        [str(g).strip() for g in (item.get("goal_ids") or []) if re.match(r"^G\d+$", str(g).strip())]
        if isinstance(item.get("goal_ids"), list)
        else []
    )
    evidence = (
        [str(e).strip() for e in (item.get("evidence") or []) if str(e).strip()]
        if isinstance(item.get("evidence"), list)
        else []
    )
    if not title or lane not in allowed_lanes:
        dropped.append(f"findings[{i}] missing title or invalid lane")
        continue
    if not goal_ids or not evidence:
        dropped.append(f"findings[{i}] missing goal_ids or evidence")
        continue
    if (
        not str(item.get("problem") or "").strip()
        or not str(item.get("recommendation") or "").strip()
        or not str(item.get("attack_scenario") or "").strip()
    ):
        dropped.append(f"findings[{i}] missing problem, attack_scenario, or recommendation")
        continue
    if not title.startswith("["):
        title = f"[{lane}] {title}"
    severity = str(item.get("severity") or "med").strip().lower()
    if severity not in allowed_sev:
        severity = "med"
    valid.append(
        {
            "title": title,
            "lane": lane,
            "severity": severity,
            "cwe": str(item.get("cwe") or "").strip(),
            "goal_ids": goal_ids,
            "problem": str(item["problem"]).strip(),
            "evidence": evidence,
            "attack_scenario": str(item["attack_scenario"]).strip(),
            "recommendation": str(item["recommendation"]).strip(),
            "dedupe_checked": str(item.get("dedupe_checked") or "").strip(),
        }
    )

for note in dropped:
    print(f"WARN: dropped finding: {note}", file=sys.stderr)
obj["findings"] = valid[:max_findings]
obj["scan_summary"] = str(obj.get("scan_summary") or "").strip()
print(json.dumps(obj, ensure_ascii=False))
PY
}

prompt_file="$(mktemp)"
sed "s|\${MAX_FINDINGS}|$MAX_FINDINGS|g" "$PROMPT_SRC" > "$prompt_file"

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
  AGENT_MODE=read "$SCRIPT_DIR/agent-run.sh" "$current_prompt" > "$raw_out"
  rc=$?
  set -e
  if [ "$rc" -ne 0 ]; then
    echo "security-agent: agent run failed (exit $rc)" >&2
    tail -n 25 "$raw_out" >&2 || true
    exit 2
  fi
  if parse_findings "$raw_out"; then
    break
  fi
  if [ "$attempt" -ge 2 ]; then
    echo "security-agent: agent did not return valid JSON after $attempt attempts:" >&2
    cat "$parse_err_file" >&2 || true
    exit 2
  fi
  echo "security-agent: invalid JSON on attempt $attempt ($(cat "$parse_err_file")); retrying once" >&2
  attempt=$((attempt + 1))
done

python3 - "$parsed_json" "$GITHUB_REPOSITORY" "$DRY_RUN" "$ISSUE_ASSIGNEE" <<'PY'
import json
import os
import re
import subprocess
import sys

findings_file, repo, dry_run, assignee = (
    sys.argv[1],
    sys.argv[2],
    sys.argv[3] == "1",
    sys.argv[4],
)
data = json.load(open(findings_file, encoding="utf-8"))
findings = data.get("findings", [])

STOPWORDS = {
    "a", "an", "the", "to", "of", "in", "for", "and", "or", "with", "on", "by", "from",
    "add", "is", "it", "no", "not", "missing", "allows", "via", "into", "without",
}
STEMS = {
    "errors": "error", "orders": "order", "items": "item", "codes": "code", "sessions": "session",
    "tokens": "token", "secrets": "secret", "headers": "header", "endpoints": "endpoint",
    "requests": "request", "issues": "issue", "pages": "page", "users": "user", "tests": "test",
    "limits": "limit", "rate": "rate", "files": "file", "checks": "check",
}


def tokens(title: str) -> set[str]:
    text = re.sub(r"^\[[^\]]*\]\s*", "", title.lower())
    return {STEMS.get(w, w) for w in re.findall(r"[a-z0-9]+", text) if w not in STOPWORDS}


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def gh(*args):
    return subprocess.run(["gh", *args, "--repo", repo], capture_output=True, text=True)


existing = json.loads(
    gh("issue", "list", "--state", "all", "--limit", "200", "--json", "number,title,state").stdout
    or "[]"
)
existing_titles = [(int(i["number"]), i["title"], i.get("state", "")) for i in existing]

created = []
skipped = []
seen = []
for finding in findings:
    cand_title = finding["title"]
    cand_tokens = tokens(cand_title)
    duplicate_of = None
    for number, title, state in existing_titles:
        other = tokens(title)
        if cand_tokens and (cand_tokens == other or jaccard(cand_tokens, other) >= 0.6):
            duplicate_of = f"#{number} ({state})"
            break
    for prev_title, prev_tokens in seen:
        if cand_tokens and (cand_tokens == prev_tokens or jaccard(cand_tokens, prev_tokens) >= 0.6):
            duplicate_of = f"another finding in this run ('{prev_title}')"
            break
    if duplicate_of:
        skipped.append((cand_title, duplicate_of))
        continue
    seen.append((cand_title, cand_tokens))

    body_lines = [
        finding["problem"],
        "",
        "**Evidence**",
        *[f"- {item}" for item in finding["evidence"]],
        "",
        "**Attack scenario**",
        finding["attack_scenario"],
        "",
        "**Recommendation**",
        finding["recommendation"],
        "",
        f"**Severity:** {finding['severity']}"
        + (f" · **CWE:** {finding['cwe']}" if finding["cwe"] else "")
        + f"  ",
        f"**Goal(s):** {', '.join(finding['goal_ids'])}",
        "",
        f"**Dedupe check:** {finding['dedupe_checked'] or 'checked open/closed issues and repo docs'}",
        "",
        "---",
        "_Proposed by the Security audit agent (read-only; no production probing). Triage: "
        "add `groom` to turn this into a spec, or close it. Nothing is built without human approval._",
    ]
    body = "\n".join(body_lines)
    if dry_run:
        print(f"[dry-run] would create: {cand_title}")
        created.append({"title": cand_title, "url": "(dry-run)"})
        continue
    proc = gh(
        "issue",
        "create",
        "--title",
        cand_title,
        "--body",
        body,
        "--assignee",
        assignee,
        "--label",
        "idea",
        "--label",
        f"lane:{finding['lane']}",
        "--label",
        "security",
        "--label",
        "source:security-audit",
    )
    if proc.returncode != 0:
        print(f"security-agent: failed to create '{cand_title}': {proc.stderr.strip()}", file=sys.stderr)
        skipped.append((cand_title, "creation failed"))
        continue
    url = proc.stdout.strip().splitlines()[-1]
    created.append({"title": cand_title, "url": url})
    print(f"created: {url}")

print(f"security-agent: scan_summary: {data.get('scan_summary', '')}")
print(f"security-agent: created={len(created)} skipped={len(skipped)}")
for title, reason in skipped:
    print(f"  skipped '{title}': {reason}")

summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
if summary_path:
    lines = ["## Security audit", "", data.get("scan_summary", ""), ""]
    if created:
        lines += ["### Security findings opened"] + [f"- [{c['title']}]({c['url']})" for c in created]
    else:
        lines += ["_No new security findings met the bar this run._"]
    if skipped:
        lines += ["", "### Skipped (dedupe/validation)"] + [f"- {t} — {r}" for t, r in skipped]
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
PY
