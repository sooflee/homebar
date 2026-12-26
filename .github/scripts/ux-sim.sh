#!/usr/bin/env bash
# UX persona simulation: Playwright persona journeys -> artifacts -> read-only UX critic ->
# evidence-backed findings opened as issues for human triage (labels idea, lane:*, source:ux-sim).
#
# Usage: ux-sim.sh [--dry-run]
# Env: GH_TOKEN, GITHUB_REPOSITORY (required); MAX_FINDINGS (default 4);
#      UX_ARTIFACT_DIR (default /tmp/ux-artifacts); DRY_RUN=1 or --dry-run;
#      PLAYWRIGHT_CONFIG (default playwright.personas.config.ts);
#      UX_PROMPT_SRC (default ../agent/ux-critic-prompt.md);
#      SOURCE_LABEL (default source:ux-sim); ARTIFACT_NAME (default ux-sim-artifacts);
#      EVIDENCE_TITLE (default "Evidence (persona simulation)");
#      RUN_TITLE (default "UX simulation"); FOOTER_NOTE (issue body footer);
#      agent credentials via agent-run.sh env.
set -euo pipefail

DRY_RUN="${DRY_RUN:-0}"
[ "${1:-}" = "--dry-run" ] && DRY_RUN=1

: "${GH_TOKEN:?GH_TOKEN must be set}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
MAX_FINDINGS="${MAX_FINDINGS:-4}"
UX_ARTIFACT_DIR="${UX_ARTIFACT_DIR:-/tmp/ux-artifacts}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
export SCRIPT_DIR
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PROMPT_SRC="${UX_PROMPT_SRC:-$SCRIPT_DIR/../agent/ux-critic-prompt.md}"
PLAYWRIGHT_CONFIG="${PLAYWRIGHT_CONFIG:-playwright.personas.config.ts}"
SOURCE_LABEL="${SOURCE_LABEL:-source:ux-sim}"
ARTIFACT_NAME="${ARTIFACT_NAME:-ux-sim-artifacts}"
EVIDENCE_TITLE="${EVIDENCE_TITLE:-Evidence (persona simulation)}"
RUN_TITLE="${RUN_TITLE:-UX simulation}"
FOOTER_NOTE="${FOOTER_NOTE:-_Proposed by the UX simulation agents (read-only). Triage: add \`groom\` to turn this into a spec, or close it. Nothing is built without human approval._}"
export SOURCE_LABEL ARTIFACT_NAME EVIDENCE_TITLE RUN_TITLE FOOTER_NOTE
raw_out="$(mktemp)"
parsed_json="$(mktemp)"
parse_err_file="$(mktemp)"

# 1. Run persona journeys (Playwright config starts the seeded backend + Vite itself).
echo "--- UX simulation: running persona journeys"
rm -rf "$UX_ARTIFACT_DIR"
mkdir -p "$UX_ARTIFACT_DIR"
(cd "$ROOT/frontend" && UX_ARTIFACT_DIR="$UX_ARTIFACT_DIR" npx playwright test --config "$PLAYWRIGHT_CONFIG")
echo "--- persona artifacts:"
ls -1 "$UX_ARTIFACT_DIR"

# 2. Run the read-only UX critic on the artifacts (retry once on invalid JSON).
prompt_file="$(mktemp)"
sed "s|\${UX_ARTIFACT_DIR}|$UX_ARTIFACT_DIR|g; s|\${MAX_FINDINGS}|$MAX_FINDINGS|g" "$PROMPT_SRC" > "$prompt_file"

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
    print("ERROR: critic output did not contain a JSON object", file=sys.stderr)
    sys.exit(2)
try:
    obj = json.loads(raw[start : end + 1])
except json.JSONDecodeError as exc:
    print(f"ERROR: critic JSON is invalid: {exc}", file=sys.stderr)
    sys.exit(2)
if not isinstance(obj.get("findings"), list):
    print("ERROR: 'findings' must be a list", file=sys.stderr)
    sys.exit(2)

allowed_lanes = {"bug", "feature", "test"}
allowed_sev = {"high", "med", "low"}
valid = []
dropped = []
for i, item in enumerate(obj["findings"]):
    if not isinstance(item, dict):
        dropped.append(f"findings[{i}] is not an object")
        continue
    title = str(item.get("title") or "").strip()
    lane = str(item.get("lane") or "").strip()
    goal_ids = [str(g).strip() for g in (item.get("goal_ids") or []) if re.match(r"^G\d+$", str(g).strip())] if isinstance(item.get("goal_ids"), list) else []
    evidence = [str(e).strip() for e in (item.get("evidence") or []) if str(e).strip()] if isinstance(item.get("evidence"), list) else []
    if not title or lane not in allowed_lanes:
        dropped.append(f"findings[{i}] missing title or invalid lane")
        continue
    if not goal_ids or not evidence:
        dropped.append(f"findings[{i}] missing goal_ids or evidence")
        continue
    if not str(item.get("problem") or "").strip() or not str(item.get("recommendation") or "").strip():
        dropped.append(f"findings[{i}] missing problem or recommendation")
        continue
    confidence = str(item.get("confidence") or "").strip().lower()
    if confidence not in {"high", "med", "low"}:
        dropped.append(f"findings[{i}] missing/invalid confidence")
        continue
    route = str(item.get("route") or "").strip()
    viewport = str(item.get("viewport") or "").strip()
    if not route or not viewport:
        dropped.append(f"findings[{i}] missing route or viewport")
        continue
    steps = (
        [str(step).strip() for step in (item.get("reproduction_steps") or []) if str(step).strip()]
        if isinstance(item.get("reproduction_steps"), list)
        else []
    )
    if not steps:
        dropped.append(f"findings[{i}] missing reproduction_steps")
        continue
    if not str(item.get("dedupe_checked") or "").strip():
        dropped.append(f"findings[{i}] missing dedupe_checked")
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
            "confidence": confidence,
            "route": route,
            "viewport": viewport,
            "reproduction_steps": steps,
            "persona": str(item.get("persona") or "").strip(),
            "goal_ids": goal_ids,
            "problem": str(item["problem"]).strip(),
            "evidence": evidence,
            "recommendation": str(item["recommendation"]).strip(),
            "dedupe_checked": str(item.get("dedupe_checked") or "").strip(),
        }
    )

for note in dropped:
    print(f"WARN: dropped finding: {note}", file=sys.stderr)
obj["findings"] = valid[:max_findings]
obj["personas"] = [
    p for p in (obj.get("personas") or []) if isinstance(p, dict)
]
print(json.dumps(obj, ensure_ascii=False))
PY
}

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
    echo "ux-sim: critic agent run failed (exit $rc)" >&2
    tail -n 25 "$raw_out" >&2 || true
    exit 2
  fi
  if parse_findings "$raw_out"; then
    break
  fi
  if [ "$attempt" -ge 2 ]; then
    echo "ux-sim: critic did not return valid JSON after $attempt attempts:" >&2
    cat "$parse_err_file" >&2 || true
    exit 2
  fi
  echo "ux-sim: invalid JSON on attempt $attempt ($(cat "$parse_err_file")); retrying once" >&2
  attempt=$((attempt + 1))
done

# 3. Dedupe against existing issues and open accepted findings for human triage.
python3 - "$parsed_json" "$GITHUB_REPOSITORY" "$DRY_RUN" "$UX_ARTIFACT_DIR" <<'PY'
import json
import os
import re
import subprocess
import sys

findings_file, repo, dry_run, artifact_dir = sys.argv[1], sys.argv[2], sys.argv[3] == "1", sys.argv[4]
data = json.load(open(findings_file, encoding="utf-8"))
findings = data.get("findings", [])
source_label = os.environ.get("SOURCE_LABEL", "source:ux-sim")
artifact_name = os.environ.get("ARTIFACT_NAME", "ux-sim-artifacts")
evidence_title = os.environ.get("EVIDENCE_TITLE", "Evidence (persona simulation)")
run_title = os.environ.get("RUN_TITLE", "UX simulation")
footer_note = os.environ.get(
    "FOOTER_NOTE",
    "_Proposed by the UX simulation agents (read-only). Triage: add `groom` to turn this "
    "into a spec, or close it. Nothing is built without human approval._",
)

STOPWORDS = {"a", "an", "the", "to", "of", "in", "for", "and", "or", "with", "on", "by", "from", "add", "is", "it", "no", "not"}
STEMS = {
    "orders": "order", "items": "item", "drinks": "drink", "menus": "menu", "categories": "category",
    "pages": "page", "issues": "issue", "users": "user", "sessions": "session", "codes": "code",
    "tests": "test", "labels": "label", "guests": "guest", "errors": "error", "links": "link",
}


def tokens(title: str) -> set[str]:
    text = re.sub(r"^\[[^\]]*\]\s*", "", title.lower())
    return {STEMS.get(word, word) for word in re.findall(r"[a-z0-9]+", text) if word not in STOPWORDS}


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def gh(*args):
    return subprocess.run(["gh", *args, "--repo", repo], capture_output=True, text=True)


sys.path.insert(0, os.environ.get("SCRIPT_DIR", ".github/scripts"))
from backlog_quality import backlog_snapshot, fetch_open_backlog

existing_proc = gh(
    "issue",
    "list",
    "--state",
    "all",
    "--limit",
    "200",
    "--json",
    "number,title,state,labels",
)
if existing_proc.returncode != 0:
    print(
        "ux-sim: failed to list existing issues for dedupe/backlog; refusing to file",
        file=sys.stderr,
    )
    sys.exit(1)
try:
    existing = json.loads(existing_proc.stdout or "[]")
except json.JSONDecodeError as exc:
    print(f"ux-sim: invalid issue list JSON: {exc}", file=sys.stderr)
    sys.exit(1)
existing_titles = [(int(item["number"]), item["title"], item.get("state", "")) for item in existing]
try:
    open_backlog_issues = fetch_open_backlog(repo)
except (OSError, RuntimeError, json.JSONDecodeError) as exc:
    print(f"ux-sim: failed to fetch open backlog for cap check: {exc}", file=sys.stderr)
    sys.exit(1)
backlog = backlog_snapshot(open_backlog_issues)
remaining = backlog["remaining"]
print(
    f"ux-sim: backlog pending={backlog['pending']}/{backlog['limit']} "
    f"raw_ideas={backlog['raw_ideas']} specs_waiting={backlog['specs_waiting']} "
    f"remaining_slots={remaining}"
)

created = []
skipped = []
seen = []
for finding in findings:
    cand_title = finding["title"]
    cand_tokens = tokens(cand_title)
    duplicate_of = None
    for number, title, state in existing_titles:
        other = tokens(title)
        if cand_tokens and (cand_tokens == other or jaccard(cand_tokens, other) >= 0.68):
            duplicate_of = f"#{number} ({state})"
            break
    for prev_title, prev_tokens in seen:
        if cand_tokens and (cand_tokens == prev_tokens or jaccard(cand_tokens, prev_tokens) >= 0.68):
            duplicate_of = f"another finding in this run ('{prev_title}')"
            break
    if duplicate_of:
        skipped.append((cand_title, duplicate_of))
        continue
    if len(created) >= remaining:
        skipped.append((cand_title, f"backlog cap reached ({backlog['pending']}/{backlog['limit']})"))
        continue
    seen.append((cand_title, cand_tokens))

    personaline = f"**Persona:** {finding['persona']}  " if finding["persona"] else ""
    body = "\n".join(
        [
            finding["problem"],
            "",
            "**Reproduction steps**",
            *[f"{i}. {step}" for i, step in enumerate(finding["reproduction_steps"], 1)],
            "",
            f"**{evidence_title}**",
            *[f"- {item}" for item in finding["evidence"]],
            "",
            "**Recommendation**",
            finding["recommendation"],
            "",
            f"**Severity:** {finding['severity']} · **Confidence:** {finding['confidence']} · "
            f"**Goal(s):** {', '.join(finding['goal_ids'])}  ",
            f"**Route:** `{finding['route']}` · **Viewport:** {finding['viewport']}  ",
            personaline + f"**Artifacts:** `persona-*.json` + screenshots uploaded to the `{artifact_name}` workflow artifact ({artifact_dir})",
            "",
            f"**Dedupe check:** {finding['dedupe_checked'] or 'checked open/closed issues and graph'}",
            "",
            "---",
            footer_note,
        ]
    )
    if dry_run:
        print(f"[dry-run] would create: {cand_title}")
        created.append({"title": cand_title, "url": "(dry-run)"})
        continue
    proc = gh(
        "issue", "create", "--title", cand_title, "--body", body,
        "--assignee", os.environ.get("ISSUE_ASSIGNEE", "sooflee"),
        "--label", "idea", "--label", f"lane:{finding['lane']}", "--label", source_label,
    )
    if proc.returncode != 0:
        print(f"ux-sim: failed to create '{cand_title}': {proc.stderr.strip()}", file=sys.stderr)
        skipped.append((cand_title, "creation failed"))
        continue
    url = proc.stdout.strip().splitlines()[-1]
    created.append({"title": cand_title, "url": url})
    print(f"created: {url}")

print(f"ux-sim: summary: {data.get('summary', '')}")
for persona in data.get("personas", []):
    print(f"  persona {persona.get('persona')}: task_success={persona.get('task_success')} — {persona.get('impression', '')}")
print(f"ux-sim: created={len(created)} skipped={len(skipped)}")
for title, reason in skipped:
    print(f"  skipped '{title}': {reason}")

summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
if summary_path:
    lines = [f"## {run_title}", "", data.get("summary", ""), ""]
    if data.get("personas"):
        lines += ["### Personas"] + [
            f"- **{p.get('persona', '?')}** (`{p.get('task_success', '?')}`): {p.get('impression', '')}"
            for p in data["personas"]
        ]
    lines += ["", "### Findings opened as ideas"]
    lines += [f"- [{c['title']}]({c['url']})" for c in created] or ["_None met the bar this run._"]
    if skipped:
        lines += ["", "### Skipped (dedupe/validation)"] + [f"- {t} — {r}" for t, r in skipped]
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
PY
