#!/usr/bin/env bash
# Task-based user simulation (issue #173): a read-only agent proposes concrete user tasks
# (host / guest / staff / admin), a Playwright runner executes them against the local seeded
# demo app recording DOM/console/network errors + screenshots, then a read-only critic files
# deduped evidence-backed `idea` issues labeled `source:user-sim`.
#
# Usage: user-sim.sh [--dry-run]
# Env: GH_TOKEN, GITHUB_REPOSITORY (required); MAX_SCENARIOS (default 5, max 5);
#      MAX_FINDINGS (default 4, max 5); USER_SIM_ARTIFACT_DIR (default /tmp/user-sim-artifacts);
#      USER_SIM_BASE_URL (default http://127.0.0.1:4173 — local seeded demo; non-local targets
#      are forced read-only by the runner guard); USER_SIM_RUNNER (optional test/alt runner);
#      DRY_RUN=1 or --dry-run; agent credentials via agent-run.sh env.
set -euo pipefail

DRY_RUN="${DRY_RUN:-0}"
[ "${1:-}" = "--dry-run" ] && DRY_RUN=1

: "${GH_TOKEN:?GH_TOKEN must be set}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
export SCRIPT_DIR
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

MAX_SCENARIOS="${MAX_SCENARIOS:-5}"
MAX_FINDINGS="${MAX_FINDINGS:-4}"
case "$MAX_SCENARIOS" in ''|*[!0-9]*) echo "user-sim: MAX_SCENARIOS must be an integer" >&2; exit 2 ;; esac
case "$MAX_FINDINGS" in ''|*[!0-9]*) echo "user-sim: MAX_FINDINGS must be an integer" >&2; exit 2 ;; esac
[ "$MAX_SCENARIOS" -gt 5 ] && MAX_SCENARIOS=5
[ "$MAX_SCENARIOS" -lt 3 ] && MAX_SCENARIOS=3
[ "$MAX_FINDINGS" -gt 5 ] && MAX_FINDINGS=5

USER_SIM_ARTIFACT_DIR="${USER_SIM_ARTIFACT_DIR:-/tmp/user-sim-artifacts}"
USER_SIM_BASE_URL="${USER_SIM_BASE_URL:-http://127.0.0.1:4173}"
PROMPT_SRC="${USER_SIM_PROMPT_SRC:-$SCRIPT_DIR/../agent/user-sim-prompt.md}"
SOURCE_LABEL="${SOURCE_LABEL:-source:user-sim}"
ARTIFACT_NAME="${ARTIFACT_NAME:-user-sim-artifacts}"
EVIDENCE_TITLE="${EVIDENCE_TITLE:-Evidence (task-based user simulation)}"
RUN_TITLE="${RUN_TITLE:-User simulation}"
FOOTER_NOTE="${FOOTER_NOTE:-_Proposed by the read-only user-simulation agents (local seeded demo only; no production mutations). Triage: add \`groom\` to turn this into a spec, or close it. Nothing is built without human approval._}"
export MAX_SCENARIOS MAX_FINDINGS USER_SIM_ARTIFACT_DIR USER_SIM_BASE_URL SOURCE_LABEL ARTIFACT_NAME
export EVIDENCE_TITLE RUN_TITLE FOOTER_NOTE

raw_out="$(mktemp)"
parse_err_file="$(mktemp)"
scenarios_file="$(mktemp)"
findings_file="$(mktemp)"
cleanup_tmp() {
  rm -rf "${SIM_TMP:-}" 2>/dev/null || true
  for pid in ${BACKEND_PID:-} ${VITE_PID:-}; do
    kill -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  done
}
trap cleanup_tmp EXIT

render_phase() { # phase outfile
  python3 - "$PROMPT_SRC" "$1" "$2" <<'PY'
import os
import re
import sys

src, phase, out = sys.argv[1], sys.argv[2], sys.argv[3]
text = open(src, encoding="utf-8").read()
match = re.search(
    rf"<!--\s*phase:{re.escape(phase)}\s*-->(.*?)<!--\s*/phase:{re.escape(phase)}\s*-->",
    text,
    re.DOTALL,
)
if not match:
    sys.exit(f"user-sim: prompt missing phase:{phase} section")
body = match.group(1)
for key in ("USER_SIM_ARTIFACT_DIR", "MAX_SCENARIOS", "MAX_FINDINGS"):
    body = body.replace("${" + key + "}", os.environ.get(key, ""))
open(out, "w", encoding="utf-8").write(body.strip() + "\n")
PY
}

parse_scenarios() { # raw_file out_file
  python3 - "$1" "$MAX_SCENARIOS" > "$2" 2> "$parse_err_file" <<'PY'
import json
import re
import sys

raw = open(sys.argv[1], encoding="utf-8").read().strip()
max_scenarios = int(sys.argv[2])
if raw.startswith("```"):
    raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
start, end = raw.find("{"), raw.rfind("}")
if start == -1 or end == -1:
    print("ERROR: scenario planner output did not contain a JSON object", file=sys.stderr)
    sys.exit(2)
try:
    obj = json.loads(raw[start : end + 1])
except json.JSONDecodeError as exc:
    print(f"ERROR: scenario planner JSON is invalid: {exc}", file=sys.stderr)
    sys.exit(2)
if not isinstance(obj, dict) or not isinstance(obj.get("scenarios"), list):
    print("ERROR: 'scenarios' must be a list", file=sys.stderr)
    sys.exit(2)

allowed_personas = {"host", "guest", "staff", "admin"}
allowed_roles = {
    "button", "link", "tab", "checkbox", "heading", "dialog", "region",
    "status", "textbox", "menuitem", "option",
}


def clean_step(step):
    if not isinstance(step, dict):
        return None
    action = str(step.get("action") or "").strip()
    if action == "goto":
        url = str(step.get("url") or "").strip()
        # Relative-path only: reject scheme-relative URLs, backslashes, and any
        # whitespace/control characters (WHATWG URL parsing strips tabs/newlines, so
        # "/\t/evil.com" would otherwise resolve to http://evil.com/).
        if (
            not url.startswith("/")
            or url.startswith("//")
            or "\\" in url
            or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url)
        ):
            return None
        return {"action": "goto", "url": url[:200]}
    if action == "click":
        role, name = str(step.get("role") or "").strip(), str(step.get("name") or "").strip()
        if role not in allowed_roles or not name:
            return None
        return {"action": "click", "role": role, "name": name[:120]}
    if action == "fill":
        label, value = str(step.get("label") or "").strip(), step.get("value")
        if not label or not isinstance(value, str):
            return None
        return {"action": "fill", "label": label[:120], "value": value[:200]}
    if action == "press":
        key = str(step.get("key") or "").strip()
        if not key:
            return None
        return {"action": "press", "key": key[:40]}
    if action == "expect_text":
        text = str(step.get("text") or "").strip()
        if not text:
            return None
        return {"action": "expect_text", "text": text[:160]}
    if action == "expect_role":
        role, name = str(step.get("role") or "").strip(), str(step.get("name") or "").strip()
        if role not in allowed_roles or not name:
            return None
        return {"action": "expect_role", "role": role, "name": name[:120]}
    if action == "wait":
        ms = step.get("ms")
        if isinstance(ms, bool) or not isinstance(ms, (int, float)):
            return None
        return {"action": "wait", "ms": max(0, min(int(ms), 3000))}
    if action == "screenshot":
        name = str(step.get("name") or "screen").strip() or "screen"
        name = re.sub(r"[^a-zA-Z0-9_-]+", "-", name).strip("-")[:60] or "screen"
        return {"action": "screenshot", "name": name}
    return None


valid, dropped, seen = [], [], set()
for i, item in enumerate(obj["scenarios"]):
    if not isinstance(item, dict):
        dropped.append(f"scenarios[{i}] is not an object")
        continue
    sid = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(item.get("id") or "").strip())
    sid = sid.strip("-")[:48].strip("-")
    persona = str(item.get("persona") or "").strip().lower()
    goal = str(item.get("goal") or "").strip()
    steps_raw = item.get("steps")
    if not sid or persona not in allowed_personas:
        dropped.append(f"scenarios[{i}] missing id or invalid persona")
        continue
    if not goal:
        dropped.append(f"scenarios[{i}] ({sid}) missing goal")
        continue
    if not isinstance(steps_raw, list) or not 1 <= len(steps_raw) <= 12:
        dropped.append(f"scenarios[{i}] ({sid}) must have 1-12 steps")
        continue
    steps, ok = [], True
    for j, raw_step in enumerate(steps_raw):
        step = clean_step(raw_step)
        if step is None:
            dropped.append(f"scenarios[{i}] ({sid}) step {j} invalid")
            ok = False
            break
        steps.append(step)
    if not ok:
        continue
    if sid in seen:
        dropped.append(f"scenarios[{i}] duplicate id {sid}")
        continue
    seen.add(sid)
    constraints = item.get("constraints")
    constraints = [str(c).strip() for c in constraints if str(c).strip()] if isinstance(constraints, list) else []
    viewport = item.get("viewport")
    if (
        not isinstance(viewport, dict)
        or not isinstance(viewport.get("width"), int)
        or not isinstance(viewport.get("height"), int)
        or not 320 <= viewport["width"] <= 1920
        or not 320 <= viewport["height"] <= 1920
    ):
        viewport = {"width": 390, "height": 844}
    valid.append(
        {
            "id": sid,
            "persona": persona,
            "goal": goal[:400],
            "constraints": constraints[:8],
            "viewport": viewport,
            "steps": steps,
        }
    )

if len(valid) < 3:
    print(f"ERROR: expected 3-5 valid scenarios, got {len(valid)}", file=sys.stderr)
    sys.exit(2)
for extra in valid[max_scenarios:]:
    dropped.append(f"scenario beyond MAX_SCENARIOS ({max_scenarios}) dropped: {extra['id']}")
for note in dropped:
    print(f"WARN: dropped scenario: {note}", file=sys.stderr)
print(json.dumps({"scenarios": valid[:max_scenarios]}, ensure_ascii=False))
PY
}

parse_findings() { # raw_file out_file
  python3 - "$1" "$MAX_FINDINGS" > "$2" 2> "$parse_err_file" <<'PY'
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
if not isinstance(obj, dict) or not isinstance(obj.get("findings"), list):
    print("ERROR: 'findings' must be a list", file=sys.stderr)
    sys.exit(2)

allowed_lanes = {"bug", "feature", "test"}
allowed_sev = {"high", "med", "low"}
valid, dropped = [], []
for i, item in enumerate(obj["findings"]):
    if not isinstance(item, dict):
        dropped.append(f"findings[{i}] is not an object")
        continue
    title = str(item.get("title") or "").strip()
    lane = str(item.get("lane") or "").strip().lower()
    goal_ids = item.get("goal_ids")
    goal_ids = (
        [str(g).strip() for g in goal_ids if re.match(r"^G\d+$", str(g).strip())]
        if isinstance(goal_ids, list)
        else []
    )
    evidence = item.get("evidence")
    evidence = (
        [str(e).strip() for e in evidence if str(e).strip()]
        if isinstance(evidence, list)
        else []
    )
    repro = item.get("reproduction_steps")
    repro = (
        [str(s).strip() for s in repro if str(s).strip()]
        if isinstance(repro, list)
        else []
    )
    if not title or lane not in allowed_lanes:
        dropped.append(f"findings[{i}] missing title or invalid lane")
        continue
    if not goal_ids:
        dropped.append(f"findings[{i}] missing goal_ids")
        continue
    if not evidence:
        dropped.append(f"findings[{i}] missing evidence")
        continue
    if not repro:
        dropped.append(f"findings[{i}] missing reproduction_steps")
        continue
    if not str(item.get("problem") or "").strip() or not str(item.get("recommendation") or "").strip():
        dropped.append(f"findings[{i}] missing problem or recommendation")
        continue
    if not str(item.get("dedupe_checked") or "").strip():
        dropped.append(f"findings[{i}] missing dedupe_checked")
        continue
    confidence = str(item.get("confidence") or "").strip().lower()
    if confidence not in {"high", "med", "low"}:
        dropped.append(f"findings[{i}] missing/invalid confidence")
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
            "persona": str(item.get("persona") or "").strip().lower(),
            "scenario": str(item.get("scenario") or "").strip(),
            "goal_ids": goal_ids,
            "problem": str(item["problem"]).strip(),
            "reproduction_steps": repro,
            "evidence": evidence,
            "recommendation": str(item["recommendation"]).strip(),
            "dedupe_checked": str(item.get("dedupe_checked") or "").strip(),
        }
    )

for note in dropped:
    print(f"WARN: dropped finding: {note}", file=sys.stderr)
scenarios = obj.get("scenarios")
scenarios = [s for s in scenarios if isinstance(s, dict)] if isinstance(scenarios, list) else []
print(
    json.dumps(
        {
            "summary": str(obj.get("summary") or "").strip(),
            "scenarios": scenarios,
            "findings": valid[:max_findings],
        },
        ensure_ascii=False,
    )
)
PY
}

run_json_phase() { # phase parser prompt_file out_file
  local phase="$1" parser="$2" prompt_file="$3" out_file="$4"
  local attempt=1 current repair rc
  while true; do
    current="$prompt_file"
    if [ "$attempt" -gt 1 ]; then
      repair="$(mktemp)"
      {
        printf '%s\n' "Your previous reply was not valid JSON for the required schema. Validation errors:"
        cat "$parse_err_file" || true
        printf '\n\nRe-read the instructions below and return ONLY one corrected, valid JSON object matching the schema exactly (double quotes, no comments, no trailing commas, no markdown fences).\n\n'
        cat "$prompt_file"
        printf '\n\nYour previous reply (raw):\n<<<PREVIOUS\n'
        cat "$raw_out"
        printf '\nPREVIOUS>>>\n'
      } > "$repair"
      current="$repair"
    fi
    set +e
    AGENT_MODE=read "$SCRIPT_DIR/agent-run.sh" "$current" > "$raw_out"
    rc=$?
    set -e
    if [ "$rc" -ne 0 ]; then
      echo "user-sim: $phase agent run failed (exit $rc)" >&2
      tail -n 25 "$raw_out" >&2 || true
      exit 2
    fi
    if "$parser" "$raw_out" "$out_file"; then
      [ -s "$parse_err_file" ] && cat "$parse_err_file" >&2
      return 0
    fi
    if [ "$attempt" -ge 2 ]; then
      echo "user-sim: $phase did not return valid JSON after $attempt attempts:" >&2
      cat "$parse_err_file" >&2 || true
      exit 2
    fi
    echo "user-sim: invalid $phase JSON on attempt $attempt ($(head -n 2 "$parse_err_file")); retrying once" >&2
    attempt=$((attempt + 1))
  done
}

start_server() { # workdir logfile cmd...
  local dir="$1" log="$2"
  shift 2
  if command -v setsid >/dev/null 2>&1; then
    ( cd "$dir" && exec setsid "$@" ) > "$log" 2>&1 &
  else
    ( cd "$dir" && exec "$@" ) > "$log" 2>&1 &
  fi
  STARTED_PID=$!
}

stop_backend() {
  if [ -n "${BACKEND_PID:-}" ]; then
    kill -- "-$BACKEND_PID" 2>/dev/null || kill "$BACKEND_PID" 2>/dev/null || true
    wait "$BACKEND_PID" 2>/dev/null || true
    BACKEND_PID=""
    # Wait briefly for the port to close so the next scenario's backend can bind.
    local i
    for i in $(seq 1 25); do
      curl -fsS "http://127.0.0.1:8100/api/health" >/dev/null 2>&1 || return 0
      sleep 0.2
    done
  fi
}

wait_for_url() { # url label
  local url="$1" label="$2" i
  for i in $(seq 1 90); do
    if curl -fsS "$url" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  echo "user-sim: $label did not become ready at $url" >&2
  return 1
}

run_playwright_scenarios() { # scenarios_file artifact_dir
  local scenarios="$1" artifacts="$2"
  SIM_TMP="$(mktemp -d)"
  cat > "$SIM_TMP/runner.cjs" <<'JS'
const fs = require('node:fs')
const path = require('node:path')

const scenariosFile = process.argv[2]
const artifactDir = process.argv[3]
const baseURL = process.env.USER_SIM_BASE_URL || 'http://127.0.0.1:4173'
if (!scenariosFile || !artifactDir) {
  console.error('usage: runner.cjs <scenarios.json> <artifact-dir>')
  process.exit(2)
}
const { scenarios = [] } = JSON.parse(fs.readFileSync(scenariosFile, 'utf8'))
let parsedBase
try {
  parsedBase = new URL(baseURL)
} catch {
  console.error(`user-sim: invalid base URL ${baseURL}`)
  process.exit(2)
}
const localHosts = new Set(['127.0.0.1', 'localhost', '::1', '[::1]'])
const isLocal = localHosts.has(parsedBase.hostname)
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')

const safe = (value) =>
  String(value)
    .replace(/[^a-zA-Z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48)
    .replace(/-+$/g, '') || 'screen'

async function digest(page) {
  return page.evaluate(() => {
    const clean = (value) => (value || '').replace(/\s+/g, ' ').trim()
    return {
      url: location.pathname + location.search,
      title: document.title,
      lang: document.documentElement.lang || '(none)',
      headings: [...document.querySelectorAll('h1,h2,h3,h4')]
        .map((el) => `${el.tagName.toLowerCase()}: ${clean(el.textContent)}`)
        .slice(0, 20),
      buttons: [...document.querySelectorAll('button')]
        .map((el) => `${clean(el.textContent)}${el.disabled ? ' [disabled]' : ''}`)
        .slice(0, 25),
      links: [...document.querySelectorAll('a')]
        .map((el) => `${clean(el.textContent)} -> ${el.getAttribute('href')}`)
        .slice(0, 25),
      text: clean(document.body.innerText).slice(0, 800),
      horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth + 1,
    }
  })
}

async function installGuard(page, readOnly) {
  const networkErrors = []
  const readOnlyViolations = []
  page.on('response', (response) => {
    if (response.status() >= 400) {
      const pathname = new URL(response.url()).pathname
      networkErrors.push(`${response.status()} ${response.request().method()} ${pathname}`)
    }
  })
  page.on('requestfailed', (request) => {
    let pathname = '/'
    try {
      pathname = new URL(request.url()).pathname
    } catch {}
    const failure = request.failure() ? request.failure().errorText : ''
    if (failure === 'net::ERR_ABORTED') return
    networkErrors.push(`FAILED ${request.method()} ${pathname} ${failure}`.trim())
  })
  if (readOnly) {
    // read-only production guard: no production mutations may leave the browser.
    await page.route('**/api/**', async (route) => {
      const request = route.request()
      const method = request.method().toUpperCase()
      const pathname = new URL(request.url()).pathname
      if (method === 'GET' || method === 'HEAD' || method === 'OPTIONS') {
        await route.continue()
        return
      }
      readOnlyViolations.push(`${method} ${pathname}`)
      await route.fulfill({
        status: 403,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'user-sim read-only production guard' }),
      })
    })
  }
  return { networkErrors, readOnlyViolations }
}

async function perform(page, step) {
  const timeout = 4000
  if (step.action === 'goto') {
    if (
      typeof step.url !== 'string' ||
      !step.url.startsWith('/') ||
      step.url.startsWith('//') ||
      step.url.includes('\\') ||
      /[\s\u0000-\u001f\u007f]/.test(step.url)
    ) {
      throw new Error(`blocked unsafe goto url: ${step.url}`)
    }
    await page.goto(step.url, { waitUntil: 'domcontentloaded', timeout: 10000 })
    await page.waitForTimeout(250)
  } else if (step.action === 'click') {
    await page.getByRole(step.role, { name: step.name }).first().click({ timeout })
    await page.waitForTimeout(150)
  } else if (step.action === 'fill') {
    await page.getByLabel(step.label).first().fill(step.value, { timeout })
  } else if (step.action === 'press') {
    await page.keyboard.press(step.key)
  } else if (step.action === 'expect_text') {
    await page.getByText(step.text).filter({ visible: true }).first().waitFor({ state: 'visible', timeout })
  } else if (step.action === 'expect_role') {
    await page.getByRole(step.role, { name: step.name }).first().waitFor({ state: 'visible', timeout })
  } else if (step.action === 'wait') {
    await page.waitForTimeout(step.ms)
  } else {
    throw new Error(`unsupported action ${step.action}`)
  }
}

async function main() {
  const browser = await chromium.launch()
  try {
    for (const scenario of scenarios) {
      const id = safe(scenario.id)
      const record = {
        id: scenario.id,
        persona: scenario.persona,
        goal: scenario.goal,
        constraints: scenario.constraints || [],
        viewport: scenario.viewport,
        startedAt: new Date().toISOString(),
        steps: [],
        consoleErrors: [],
        pageErrors: [],
        networkErrors: [],
        readOnlyViolations: [],
        screenshots: [],
        finalDigest: null,
      }
      const context = await browser.newContext({
        viewport: scenario.viewport || { width: 390, height: 844 },
        baseURL,
      })
      const page = await context.newPage()
      page.setDefaultTimeout(4000)
      page.setDefaultNavigationTimeout(10000)
      const guard = await installGuard(page, !isLocal)
      page.on('console', (msg) => {
        if (msg.type() === 'error') record.consoleErrors.push(msg.text().slice(0, 400))
      })
      page.on('pageerror', (error) => record.pageErrors.push(String(error).slice(0, 400)))
      try {
        for (const step of scenario.steps) {
          const started = Date.now()
          const entry = {
            action: step.action,
            detail: step.name || step.url || step.label || step.text || '',
            status: 'ok',
            ms: 0,
          }
          try {
            if (step.action === 'screenshot') {
              const label = safe(step.name || `step-${record.steps.length + 1}`)
              const file = `${id}-${label}.png`
              await page.screenshot({ path: path.join(artifactDir, file), fullPage: true })
              record.screenshots.push(file)
            } else {
              await perform(page, step)
            }
            entry.ms = Date.now() - started
            entry.digest = await digest(page)
          } catch (error) {
            entry.status = 'error'
            entry.error = String(error).slice(0, 400)
            entry.ms = Date.now() - started
            try {
              entry.digest = await digest(page)
            } catch {}
          }
          record.steps.push(entry)
        }
      } finally {
        record.networkErrors = guard.networkErrors
        record.readOnlyViolations = guard.readOnlyViolations
        try {
          const finalFile = `${id}-final.png`
          await page.screenshot({ path: path.join(artifactDir, finalFile), fullPage: true })
          record.screenshots.push(finalFile)
        } catch {}
        try {
          record.finalDigest = await digest(page)
        } catch {}
        fs.writeFileSync(
          path.join(artifactDir, `scenario-${id}.json`),
          JSON.stringify(record, null, 2),
          'utf8',
        )
        await context.close()
      }
      const errors =
        record.consoleErrors.length + record.pageErrors.length + record.networkErrors.length
      console.log(
        `user-sim: scenario ${scenario.id} (${scenario.persona}): steps=${record.steps.length} errors=${errors} blocked=${record.readOnlyViolations.length}`,
      )
    }
  } finally {
    await browser.close()
  }
}

main().catch((error) => {
  console.error(`user-sim: runner failed: ${String(error)}`)
  process.exit(2)
})
JS

  local scenarios_dir="$SIM_TMP/scenarios"
  mkdir -p "$scenarios_dir"
  local count
  count="$(python3 - "$scenarios" "$scenarios_dir" <<'PY'
import json
import pathlib
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
out = pathlib.Path(sys.argv[2])
items = data.get("scenarios", [])
for index, scenario in enumerate(items):
    (out / f"scenario-{index}.json").write_text(
        json.dumps({"scenarios": [scenario]}, ensure_ascii=False), encoding="utf-8"
    )
print(len(items))
PY
)"
  start_server "$ROOT/frontend" "$SIM_TMP/vite.log" npm run dev -- --host 127.0.0.1 --port 4173
  VITE_PID="$STARTED_PID"
  if ! wait_for_url "http://127.0.0.1:4173" "Vite dev server"; then
    tail -n 30 "$SIM_TMP/vite.log" >&2 || true
    exit 2
  fi
  local i
  for ((i = 0; i < count; i += 1)); do
    # Restart the seeded backend per scenario so mutations from one task (orders,
    # shift codes, menu/settings edits) never leak into the next scenario.
    start_server "$ROOT" "$SIM_TMP/backend-$i.log" bash scripts/e2e-backend.sh
    BACKEND_PID="$STARTED_PID"
    if ! wait_for_url "http://127.0.0.1:8100/api/health" "seeded API"; then
      tail -n 30 "$SIM_TMP/backend-$i.log" >&2 || true
      stop_backend
      exit 2
    fi
    if ! PLAYWRIGHT_MODULE="${PLAYWRIGHT_MODULE:-$ROOT/frontend/node_modules/playwright}" \
      USER_SIM_BASE_URL="$USER_SIM_BASE_URL" \
      node "$SIM_TMP/runner.cjs" "$scenarios_dir/scenario-$i.json" "$artifacts"; then
      echo "user-sim: scenario runner failed" >&2
      stop_backend
      exit 2
    fi
    stop_backend
  done
}

# 1. Read-only planner proposes concrete task scenarios.
propose_prompt="$(mktemp)"
critic_prompt="$(mktemp)"
render_phase propose "$propose_prompt"
render_phase critic "$critic_prompt"
echo "--- user-sim: proposing task scenarios"
run_json_phase propose parse_scenarios "$propose_prompt" "$scenarios_file"

# 2. Execute scenarios with Playwright against the local seeded demo (or USER_SIM_RUNNER).
echo "--- user-sim: running task scenarios"
rm -rf "$USER_SIM_ARTIFACT_DIR"
mkdir -p "$USER_SIM_ARTIFACT_DIR"
if [ -n "${USER_SIM_RUNNER:-}" ]; then
  "$USER_SIM_RUNNER" "$scenarios_file" "$USER_SIM_ARTIFACT_DIR"
else
  run_playwright_scenarios "$scenarios_file" "$USER_SIM_ARTIFACT_DIR"
fi
if [ -z "$(ls -A "$USER_SIM_ARTIFACT_DIR" 2>/dev/null)" ]; then
  echo "user-sim: scenario runner produced no artifacts" >&2
  exit 2
fi
echo "--- user-sim: artifacts:"
ls -1 "$USER_SIM_ARTIFACT_DIR"

# 3. Read-only critic turns artifacts into validated findings.
echo "--- user-sim: analyzing artifacts with the critic"
run_json_phase critic parse_findings "$critic_prompt" "$findings_file"

# 4. Dedupe and file accepted findings as `idea` + lane + source:user-sim issues.
python3 - "$findings_file" "$GITHUB_REPOSITORY" "$DRY_RUN" "$USER_SIM_ARTIFACT_DIR" <<'PY'
import json
import os
import re
import subprocess
import sys

findings_file, repo, dry_run, artifact_dir = sys.argv[1], sys.argv[2], sys.argv[3] == "1", sys.argv[4]
data = json.load(open(findings_file, encoding="utf-8"))
findings = data.get("findings", [])
source_label = os.environ.get("SOURCE_LABEL", "source:user-sim")
artifact_name = os.environ.get("ARTIFACT_NAME", "user-sim-artifacts")
evidence_title = os.environ.get("EVIDENCE_TITLE", "Evidence (task-based user simulation)")
run_title = os.environ.get("RUN_TITLE", "User simulation")
footer_note = os.environ.get(
    "FOOTER_NOTE",
    "_Proposed by the read-only user-simulation agents. Triage: add `groom` to turn this "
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


if not dry_run:
    subprocess.run(
        ["gh", "label", "create", source_label, "--color", "0E8A16", "--force", "--repo", repo],
        capture_output=True,
        text=True,
    )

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
        "user-sim: failed to list existing issues for dedupe; refusing to file duplicates: "
        + (existing_proc.stderr or existing_proc.stdout or "").strip()[:500],
        file=sys.stderr,
    )
    sys.exit(1)
try:
    existing = json.loads(existing_proc.stdout or "[]")
except json.JSONDecodeError as exc:
    print(f"user-sim: invalid issue list JSON for dedupe: {exc}", file=sys.stderr)
    sys.exit(1)
existing_titles = [(int(item["number"]), item["title"], item.get("state", "")) for item in existing]
sys.path.insert(0, os.environ.get("SCRIPT_DIR", ".github/scripts"))
from backlog_quality import backlog_snapshot, fetch_open_backlog

try:
    open_backlog_issues = fetch_open_backlog(repo)
except (OSError, RuntimeError, json.JSONDecodeError) as exc:
    print(f"user-sim: failed to fetch open backlog for cap check: {exc}", file=sys.stderr)
    sys.exit(1)
backlog = backlog_snapshot(open_backlog_issues)
remaining = backlog["remaining"]
print(
    f"user-sim: backlog pending={backlog['pending']}/{backlog['limit']} "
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
    scenarioline = f"**Scenario:** {finding['scenario']}  " if finding["scenario"] else ""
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
            personaline + scenarioline + f"**Artifacts:** `scenario-*.json` + screenshots uploaded to the `{artifact_name}` workflow artifact ({artifact_dir})",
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
        print(f"user-sim: failed to create '{cand_title}': {proc.stderr.strip()}", file=sys.stderr)
        skipped.append((cand_title, "creation failed"))
        continue
    lines = proc.stdout.strip().splitlines()
    url = lines[-1] if lines else "(no url returned)"
    created.append({"title": cand_title, "url": url})
    print(f"created: {url}")

print(f"user-sim: summary: {data.get('summary', '')}")
for scenario in data.get("scenarios", []):
    print(f"  scenario {scenario.get('id')} ({scenario.get('persona')}): {scenario.get('outcome')} — {scenario.get('impression', '')}")
print(f"user-sim: created={len(created)} skipped={len(skipped)}")
for title, reason in skipped:
    print(f"  skipped '{title}': {reason}")

summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
if summary_path:
    lines = [f"## {run_title}", "", data.get("summary", ""), ""]
    if data.get("scenarios"):
        lines += ["### Scenarios"] + [
            f"- **{s.get('id', '?')}** ({s.get('persona', '?')}): `{s.get('outcome', '?')}` — {s.get('impression', '')}"
            for s in data["scenarios"]
        ]
    lines += ["", "### Findings opened as ideas"]
    lines += [f"- [{c['title']}]({c['url']})" for c in created] or ["_None met the bar this run._"]
    if skipped:
        lines += ["", "### Skipped (dedupe/validation)"] + [f"- {t} — {r}" for t, r in skipped]
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
PY
