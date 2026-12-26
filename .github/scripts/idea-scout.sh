#!/usr/bin/env bash
# Idea Scout: read-only agent that proposes a small number of evidence-backed, goal-linked
# idea issues for human triage. Never writes code or opens PRs.
#
# Usage: idea-scout.sh [--dry-run]
# Env: GH_TOKEN, GITHUB_REPOSITORY (required); MAX_IDEAS_PER_RUN (default 4);
#      agent credentials via agent-run.sh env (DEEPSEEK_API_KEY etc.).
# DRY_RUN=1 or --dry-run prints the ideas without creating issues.
set -euo pipefail

DRY_RUN="${DRY_RUN:-0}"
[ "${1:-}" = "--dry-run" ] && DRY_RUN=1

: "${GH_TOKEN:?GH_TOKEN must be set}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"
MAX_IDEAS="${MAX_IDEAS_PER_RUN:-4}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
export SCRIPT_DIR
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PROMPT_SRC="$SCRIPT_DIR/../agent/idea-prompt.md"
raw_out="$(mktemp)"
parsed_json="$(mktemp)"
parse_err_file="$(mktemp)"
signals_file="$(mktemp)"
prompt_file="$(mktemp)"

# Attach deterministic signals (graph gaps, out-of-scope harvest, code markers, failed runs)
# so the Scout starts from concrete evidence instead of re-deriving context every run.
if ! python3 "$ROOT/scripts/idea_signals.py" --repo "$GITHUB_REPOSITORY" > "$signals_file" 2>/dev/null; then
  printf '%s\n' "## Systematic signals" "" "(signal collection failed; inspect goals/graph/backlog directly)" > "$signals_file"
fi
{
  cat "$PROMPT_SRC"
  printf '\n\n'
  cat "$signals_file"
} > "$prompt_file"

# Run the scout (read-only tools); retry once with a repair prompt on invalid JSON.
parse_ideas() {
  python3 - "$1" "$MAX_IDEAS" > "$parsed_json" 2> "$parse_err_file" <<'PY'
import json
import re
import sys

raw = open(sys.argv[1], encoding="utf-8").read().strip()
max_ideas = int(sys.argv[2])
if raw.startswith("```"):
    raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
start, end = raw.find("{"), raw.rfind("}")
if start == -1 or end == -1:
    print("ERROR: scout output did not contain a JSON object", file=sys.stderr)
    sys.exit(2)
try:
    obj = json.loads(raw[start : end + 1])
except json.JSONDecodeError as exc:
    print(f"ERROR: scout JSON is invalid: {exc}", file=sys.stderr)
    sys.exit(2)
if not isinstance(obj.get("ideas"), list):
    print("ERROR: 'ideas' must be a list", file=sys.stderr)
    sys.exit(2)

allowed_lanes = {"feature", "bug", "test", "refactor"}
allowed_priorities = {"p0", "p1", "p2"}
allowed_sizes = {"S", "M"}
allowed_confidence = {"high", "med", "low"}
valid = []
dropped = []
for i, idea in enumerate(obj["ideas"]):
    if not isinstance(idea, dict):
        dropped.append(f"ideas[{i}] is not an object")
        continue
    title = str(idea.get("title") or "").strip()
    lane = str(idea.get("lane") or "").strip()
    goal_ids = idea.get("goal_ids") if isinstance(idea.get("goal_ids"), list) else []
    evidence = idea.get("evidence") if isinstance(idea.get("evidence"), list) else []
    goal_ids = [str(g).strip() for g in goal_ids if re.match(r"^G\d+$", str(g).strip())]
    evidence = [str(e).strip() for e in evidence if str(e).strip()]
    if not title or lane not in allowed_lanes:
        dropped.append(f"ideas[{i}] missing title or invalid lane")
        continue
    if not goal_ids:
        dropped.append(f"ideas[{i}] has no valid goal_ids")
        continue
    if not evidence:
        dropped.append(f"ideas[{i}] has no evidence")
        continue
    if not str(idea.get("problem") or "").strip() or not str(idea.get("proposed_outcome") or "").strip():
        dropped.append(f"ideas[{i}] missing problem or proposed_outcome")
        continue
    if not str(idea.get("dedupe_checked") or "").strip():
        dropped.append(f"ideas[{i}] missing dedupe_checked")
        continue
    if not title.startswith("["):
        title = f"[{lane}] {title}"
    entry = {
        "title": title,
        "lane": lane,
        "goal_ids": goal_ids,
        "priority_hint": str(idea.get("priority_hint") or "p2").strip().lower(),
        "problem": str(idea.get("problem")).strip(),
        "evidence": evidence,
        "proposed_outcome": str(idea.get("proposed_outcome")).strip(),
        "if_we_do_nothing": str(idea.get("if_we_do_nothing") or "").strip(),
        "rough_size": str(idea.get("rough_size") or "S").strip().upper(),
        "confidence": str(idea.get("confidence") or "med").strip().lower(),
        "dedupe_checked": str(idea.get("dedupe_checked") or "").strip(),
    }
    if entry["priority_hint"] not in allowed_priorities:
        entry["priority_hint"] = "p2"
    if entry["rough_size"] not in allowed_sizes:
        entry["rough_size"] = "S"
    if entry["confidence"] not in allowed_confidence:
        entry["confidence"] = "med"
    valid.append(entry)

for note in dropped:
    print(f"WARN: dropped idea: {note}", file=sys.stderr)
obj["ideas"] = valid[:max_ideas]
obj["goal_questions"] = [str(q).strip() for q in (obj.get("goal_questions") or []) if str(q).strip()]
print(json.dumps(obj, ensure_ascii=False))
PY
}

attempt=1
while true; do
  if [ "$attempt" -eq 1 ]; then
    current_prompt="$prompt_file"
  else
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
    echo "idea-scout: agent run failed (exit $rc)" >&2
    tail -n 25 "$raw_out" >&2 || true
    exit 2
  fi
  if parse_ideas "$raw_out"; then
    break
  fi
  if [ "$attempt" -ge 2 ]; then
    echo "idea-scout: agent did not return valid JSON after $attempt attempts:" >&2
    cat "$parse_err_file" >&2 || true
    exit 2
  fi
  echo "idea-scout: invalid JSON on attempt $attempt ($(cat "$parse_err_file")); retrying once" >&2
  attempt=$((attempt + 1))
done

# Dedupe against existing issues (open + closed) and create accepted ideas.
python3 - "$parsed_json" "$GITHUB_REPOSITORY" "$DRY_RUN" <<'PY'
import json
import os
import re
import subprocess
import sys

ideas_file, repo, dry_run = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
data = json.load(open(ideas_file, encoding="utf-8"))
ideas = data.get("ideas", [])

STOPWORDS = {"a", "an", "the", "to", "of", "in", "for", "and", "or", "with", "on", "by", "from", "add", "is", "it"}
STEMS = {
    "orders": "order", "items": "item", "drinks": "drink", "menus": "menu", "categories": "category",
    "pages": "page", "issues": "issue", "users": "user", "sessions": "session", "codes": "code",
    "tests": "test", "labels": "label", "changes": "change", "statuses": "status", "guests": "guest",
    "staff": "staff",
}


def tokens(title: str) -> set[str]:
    text = re.sub(r"^\[[^\]]*\]\s*", "", title.lower())
    words = re.findall(r"[a-z0-9]+", text)
    out = set()
    for word in words:
        if word in STOPWORDS:
            continue
        out.add(STEMS.get(word, word))
    return out


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def gh(*args, check=False):
    proc = subprocess.run(["gh", *args, "--repo", repo], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip())
    return proc


sys.path.insert(0, os.environ.get("SCRIPT_DIR", ".github/scripts"))
from backlog_quality import backlog_snapshot, fetch_open_backlog

try:
    existing_proc = gh(
        "issue",
        "list",
        "--state",
        "all",
        "--limit",
        "200",
        "--json",
        "number,title,state,labels",
        check=True,
    )
    existing = json.loads(existing_proc.stdout or "[]")
except (RuntimeError, json.JSONDecodeError) as exc:
    print(f"idea-scout: failed to list existing issues; refusing to file: {exc}", file=sys.stderr)
    sys.exit(1)
existing_titles = [(int(item["number"]), item["title"], item.get("state", "")) for item in existing]
try:
    open_backlog_issues = fetch_open_backlog(repo)
except (OSError, RuntimeError, json.JSONDecodeError) as exc:
    print(f"idea-scout: failed to fetch open backlog for cap check: {exc}", file=sys.stderr)
    sys.exit(1)
backlog = backlog_snapshot(open_backlog_issues)
remaining = backlog["remaining"]
print(
    f"idea-scout: backlog pending={backlog['pending']}/{backlog['limit']} "
    f"raw_ideas={backlog['raw_ideas']} specs_waiting={backlog['specs_waiting']} "
    f"remaining_slots={remaining}"
)

created = []
skipped = []
seen = []
for idea in ideas:
    cand_title = idea["title"]
    cand_tokens = tokens(cand_title)
    duplicate_of = None
    for number, title, state in existing_titles:
        other = tokens(title)
        if cand_tokens and cand_tokens == other:
            duplicate_of = f"#{number} ({state})"
            break
        if jaccard(cand_tokens, other) >= 0.68:
            duplicate_of = f"#{number} ({state}, similar title)"
            break
    for prev_title, prev_tokens in seen:
        if cand_tokens and (cand_tokens == prev_tokens or jaccard(cand_tokens, prev_tokens) >= 0.68):
            duplicate_of = f"another idea in this run ('{prev_title}')"
            break
    if duplicate_of:
        skipped.append((cand_title, duplicate_of))
        continue
    if len(created) >= remaining:
        skipped.append((cand_title, f"backlog cap reached ({backlog['pending']}/{backlog['limit']})"))
        continue
    seen.append((cand_title, cand_tokens))

    body = "\n".join(
        [
            idea["problem"],
            "",
            "**Why now / evidence**",
            *[f"- {item}" for item in idea["evidence"]],
            "",
            "**Proposed outcome**",
            idea["proposed_outcome"],
            "",
            "**If we do nothing**",
            idea["if_we_do_nothing"] or "—",
            "",
            f"**Goal(s):** {', '.join(idea['goal_ids'])}  ",
            f"**Priority hint:** {idea['priority_hint']} · **Rough size:** {idea['rough_size']} · "
            f"**Confidence:** {idea['confidence']}",
            "",
            f"**Dedupe check:** {idea['dedupe_checked'] or 'checked open/closed issues and graph'}",
            "",
            "---",
            "_Proposed by the Idea Scout agent (read-only). Triage: add `groom` to turn this into "
            "an agent-ready spec, or close it. Nothing is built without human approval._",
        ]
    )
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
        os.environ.get("ISSUE_ASSIGNEE", "sooflee"),
        "--label",
        "idea",
        "--label",
        f"lane:{idea['lane']}",
        "--label",
        "source:scout",
    )
    if proc.returncode != 0:
        print(f"idea-scout: failed to create '{cand_title}': {proc.stderr.strip()}", file=sys.stderr)
        skipped.append((cand_title, "creation failed"))
        continue
    url = proc.stdout.strip().splitlines()[-1]
    created.append({"title": cand_title, "url": url})
    print(f"created: {url}")

print(f"idea-scout: scan_summary: {data.get('scan_summary', '')}")
print(f"idea-scout: created={len(created)} skipped={len(skipped)}")
for title, reason in skipped:
    print(f"  skipped '{title}': {reason}")
for question in data.get("goal_questions", []):
    print(f"  goal question: {question}")

summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
if summary_path:
    lines = ["## Idea Scout", "", data.get("scan_summary", ""), ""]
    if created:
        lines += ["### Proposed ideas"] + [f"- [{c['title']}]({c['url']})" for c in created]
    else:
        lines += ["_No new ideas met the bar this run._"]
    if skipped:
        lines += ["", "### Skipped (dedupe/validation)"] + [f"- {t} — {r}" for t, r in skipped]
    if data.get("goal_questions"):
        lines += ["", "### Goal questions for a human"] + [f"- {q}" for q in data["goal_questions"]]
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
PY
