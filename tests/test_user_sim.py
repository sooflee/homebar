"""Tests for the task-based user simulation workflow (issue #173).

Covers the prompt contract, bounded scenario/findings JSON validation, dedupe, and the
closed-loop issue filing path using a fake agent CLI, fake Playwright runner, and fake gh.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "user-sim.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "user-sim.yml"
PROMPT = ROOT / ".github" / "agent" / "user-sim-prompt.md"
GRAPH = ROOT / "docs" / "kb" / "graph.json"

CLAUDE_STUB = """#!/usr/bin/env bash
prompt="$(cat)"
printf '%s\\n---CALL---\\n' "$prompt" >> "$CLAUDE_LOG"
case "$prompt" in
  *"scenario planner"*)
    if [[ "$prompt" == *"previous reply was not valid JSON"* ]]; then
      cat "$SCENARIO_REPAIR_REPLY"
    else
      cat "$SCENARIO_REPLY"
    fi
    ;;
  *)
    if [[ "$prompt" == *"previous reply was not valid JSON"* ]]; then
      cat "$FINDINGS_REPAIR_REPLY"
    else
      cat "$FINDINGS_REPLY"
    fi
    ;;
esac
"""

RUNNER_STUB = """#!/usr/bin/env bash
cp "$1" "$RUNNER_CAPTURE"
cp "$FAKE_ARTIFACT" "$2/scenario-captured.json"
"""

GH_STUB = """#!/usr/bin/env bash
printf '%s\\n' "$(printf '%s' "$*" | tr '\\n' ' ')" >> "$GH_LOG"
case "${1:-}" in
  label) exit 0 ;;
  issue)
    case "${2:-}" in
      list) cat "$GH_EXISTING" ;;
      create) printf 'https://example.test/issues/99\\n' ;;
      *) exit 1 ;;
    esac ;;
  api)
    case "$*" in
      *"issues?state=open"*) printf '[%s]\\n' "$(cat "$GH_EXISTING")" ;;
      *) exit 1 ;;
    esac ;;
  *) exit 1 ;;
esac
"""


def _write_executable(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _scenario(
    scenario_id: str,
    persona: str = "guest",
    *,
    steps: list[dict] | None = None,
    goal: str = "Complete a realistic task in the app",
) -> dict:
    return {
        "id": scenario_id,
        "persona": persona,
        "goal": goal,
        "constraints": ["use only the seeded demo bar"],
        "viewport": {"width": 390, "height": 844},
        "steps": steps
        or [
            {"action": "goto", "url": "/b/demo-bar"},
            {"action": "click", "role": "button", "name": "Add Negroni"},
            {"action": "screenshot", "name": "menu"},
        ],
    }


def _default_scenarios() -> list[dict]:
    return [
        _scenario("guest-orders"),
        _scenario("staff-serves", "staff"),
        _scenario("host-sets-up", "host"),
    ]


def _finding(title: str, **overrides: object) -> dict:
    finding = {
        "title": title,
        "lane": "bug",
        "severity": "high",
        "confidence": "high",
        "persona": "guest",
        "scenario": "guest-orders",
        "goal_ids": ["G1"],
        "problem": "The cart total does not match the menu prices.",
        "reproduction_steps": ["Open /b/demo-bar", "Add Negroni", "Open the cart and read total"],
        "evidence": ["scenario-guest-orders.json step 2: total shows $0.00"],
        "recommendation": "Compute the cart total from item prices.",
        "dedupe_checked": "Checked open and closed issues; no match.",
    }
    finding.update(overrides)
    return finding


def _setup(
    tmp_path: Path,
    *,
    scenarios: dict | str | None = None,
    findings: dict | str | None = None,
    scenario_repair: dict | str | None = None,
    findings_repair: dict | str | None = None,
    existing: list[dict] | None = None,
    runner: bool = True,
    **extra: str,
) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_executable(bin_dir / "claude", CLAUDE_STUB)
    _write_executable(bin_dir / "gh", GH_STUB)

    def _text(value: dict | str | None, default: dict) -> str:
        chosen = default if value is None else value
        return chosen if isinstance(chosen, str) else json.dumps(chosen)

    scenarios_text = _text(scenarios, {"scenarios": _default_scenarios()})
    (tmp_path / "scenario.json").write_text(scenarios_text, encoding="utf-8")
    (tmp_path / "scenario-repair.json").write_text(
        _text(scenario_repair, {"scenarios": _default_scenarios()}), encoding="utf-8"
    )
    findings_default = {
        "summary": "ok",
        "scenarios": [],
        "findings": [_finding("[bug] Cart total wrong")],
    }
    (tmp_path / "findings.json").write_text(
        _text(findings, findings_default), encoding="utf-8"
    )
    (tmp_path / "findings-repair.json").write_text(
        _text(findings_repair, json.loads(_text(findings, findings_default))), encoding="utf-8"
    )
    (tmp_path / "existing.json").write_text(json.dumps(existing or []), encoding="utf-8")
    (tmp_path / "artifact.json").write_text(
        json.dumps({"scenario": "guest-orders", "steps": [], "consoleErrors": ["TypeError: boom"]}),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    for key in (
        "AGENT",
        "AGENT_MODE",
        "AGENT_MODEL",
        "GITHUB_TOKEN",
        "PUSH_TOKEN",
        "DEEPSEEK_API_KEY",
        "GITHUB_STEP_SUMMARY",
        "USER_SIM_RUNNER",
        "SOURCE_LABEL",
        "ARTIFACT_NAME",
        "FOOTER_NOTE",
        "DRY_RUN",
        "MAX_SCENARIOS",
        "MAX_FINDINGS",
    ):
        env.pop(key, None)
    env.update(
        {
            "AGENT": "claude",
            "ANTHROPIC_API_KEY": "dummy",
            "GH_TOKEN": "dummy",
            "GITHUB_REPOSITORY": "sooflee/homebar",
            "ISSUE_ASSIGNEE": "sooflee",
            "USER_SIM_ARTIFACT_DIR": str(tmp_path / "artifacts"),
            "MAX_SCENARIOS": "5",
            "MAX_FINDINGS": "4",
            "CLAUDE_LOG": str(tmp_path / "claude.log"),
            "GH_LOG": str(tmp_path / "gh.log"),
            "GH_EXISTING": str(tmp_path / "existing.json"),
            "SCENARIO_REPLY": str(tmp_path / "scenario.json"),
            "SCENARIO_REPAIR_REPLY": str(tmp_path / "scenario-repair.json"),
            "FINDINGS_REPLY": str(tmp_path / "findings.json"),
            "FINDINGS_REPAIR_REPLY": str(tmp_path / "findings-repair.json"),
            "RUNNER_CAPTURE": str(tmp_path / "captured-scenarios.json"),
            "FAKE_ARTIFACT": str(tmp_path / "artifact.json"),
        }
    )
    if runner:
        _write_executable(bin_dir / "fake-runner", RUNNER_STUB)
        env["USER_SIM_RUNNER"] = str(bin_dir / "fake-runner")
    env.update(extra)
    return env


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
        env=env,
    )


def test_prompt_defines_both_phases_and_required_contract() -> None:
    text = PROMPT.read_text(encoding="utf-8")
    assert "phase:propose" in text and "phase:critic" in text
    lowered = text.lower()
    for persona in ("host", "guest", "staff", "admin"):
        assert persona in lowered
    fields = (
        "goal",
        "constraints",
        "steps",
        "goal_ids",
        "reproduction_steps",
        "evidence",
        "severity",
        "confidence",
    )
    for field in fields:
        assert field in text
    assert "3-5" in text
    assert "dom" in lowered and "console" in lowered and "network" in lowered
    assert "read-only" in lowered


def test_workflow_runs_daily_and_manually_against_local_seeded_demo() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "schedule:" in text and "cron:" in text
    assert "workflow_dispatch:" in text
    assert "max_scenarios:" in text and "max_findings:" in text
    assert ".github/scripts/user-sim.sh" in text
    assert "source:user-sim" in text
    assert "USER_SIM_BASE_URL: http://127.0.0.1:4173" in text
    assert "homebar-8d5.pages.dev" not in text
    assert "user-sim-artifacts" in text
    assert "npm ci" in text
    assert "playwright install" in text and "chromium" in text
    assert "uv sync --frozen" in text
    assert "AGENT_USER_SIM" in text


def test_script_agents_are_read_only_and_guard_production_mutations() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert "AGENT_MODE=read" in text
    assert "AGENT_MODE=write" not in text
    assert "read-only production guard" in text
    assert "scripts/e2e-backend.sh" in text
    assert "playwright" in text
    assert "source:user-sim" in text


def test_graph_tracks_user_sim_capability() -> None:
    graph = json.loads(GRAPH.read_text(encoding="utf-8"))
    nodes = {node["id"]: node for node in graph["nodes"]}
    assert "cap:user-sim" in nodes
    paths = set(nodes["cap:user-sim"].get("paths", []))
    assert {
        ".github/workflows/user-sim.yml",
        ".github/scripts/user-sim.sh",
        ".github/agent/user-sim-prompt.md",
        "tests/test_user_sim.py",
    } <= paths
    edges = {(edge["from"], edge["to"], edge["rel"]) for edge in graph["edges"]}
    assert ("cap:user-sim", "issue:173", "tracked_by") in edges


def test_closed_loop_files_deduped_issue_with_reproduction_and_evidence(tmp_path: Path) -> None:
    existing = [{"number": 41, "title": "[bug] Guest cart total wrong amount", "state": "OPEN"}]
    findings = {
        "summary": "Guests hit a wrong total; staff queue looked fine.",
        "scenarios": [
            {
                "id": "guest-orders",
                "persona": "guest",
                "outcome": "partial",
                "impression": "Total was wrong.",
            }
        ],
        "findings": [
            _finding(
                "[bug] Guest cart total wrong",
                evidence=[
                    "scenario-captured.json step 2: total shows $0.00",
                    "console: TypeError: boom",
                ],
            ),
            _finding(
                "[bug] Staff queue hides served order",
                persona="staff",
                scenario="staff-serves",
                goal_ids=["G2"],
            ),
            _finding(
                "[bug] Staff queue hides served orders",
                persona="staff",
                scenario="staff-serves",
                goal_ids=["G2"],
            ),
        ],
    }
    env = _setup(tmp_path, findings=findings, existing=existing)
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert "created=1 skipped=2" in result.stdout

    gh_calls = (tmp_path / "gh.log").read_text(encoding="utf-8")
    create_calls = [line for line in gh_calls.splitlines() if "issue create" in line]
    assert len(create_calls) == 1
    create = create_calls[0]
    assert "--label idea" in create
    assert "--label lane:bug" in create
    assert "--label source:user-sim" in create
    assert "--assignee sooflee" in create
    assert "Staff queue hides served order" in create

    captured = json.loads((tmp_path / "captured-scenarios.json").read_text(encoding="utf-8"))
    assert [item["id"] for item in captured["scenarios"]] == [
        "guest-orders",
        "staff-serves",
        "host-sets-up",
    ]
    assert (tmp_path / "artifacts" / "scenario-captured.json").is_file()
    assert (tmp_path / "claude.log").read_text(encoding="utf-8").count("---CALL---") == 2


def test_issue_body_includes_reproduction_steps_severity_and_evidence(tmp_path: Path) -> None:
    findings = {
        "summary": "One bug.",
        "scenarios": [],
        "findings": [_finding("[bug] Staff queue stale after serve")],
    }
    env = _setup(tmp_path, findings=findings)
    # Capture the body by making gh log the full argument list via a dedicated stub.
    body_file = tmp_path / "body.txt"
    gh_body_stub = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$GH_LOG"
if [ "${1:-}" = "issue" ] && [ "${2:-}" = "create" ]; then
  while [ "$#" -gt 0 ]; do
    if [ "$1" = "--body" ]; then printf '%s' "$2" > "$BODY_FILE"; fi
    shift
  done
  printf 'https://example.test/issues/100\\n'
fi
"""
    _write_executable(tmp_path / "bin" / "gh", gh_body_stub)
    env["BODY_FILE"] = str(body_file)
    result = _run(env)
    assert result.returncode == 0, result.stderr
    body = body_file.read_text(encoding="utf-8")
    assert "**Reproduction steps**" in body
    assert "1. Open /b/demo-bar" in body
    assert "**Evidence" in body
    assert "scenario-guest-orders.json step 2" in body
    assert "**Severity:** high" in body
    assert "**Confidence:** high" in body
    assert "G1" in body


def test_zero_findings_is_valid_and_creates_nothing(tmp_path: Path) -> None:
    findings = {"summary": "Everything worked.", "scenarios": [], "findings": []}
    env = _setup(tmp_path, findings=findings)
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert "created=0 skipped=0" in result.stdout
    gh_calls = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "issue create" not in gh_calls


def test_invalid_scenario_json_retries_once_then_succeeds(tmp_path: Path) -> None:
    env = _setup(
        tmp_path,
        scenarios='{"scenarios": [',
        scenario_repair={"scenarios": _default_scenarios()},
    )
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert "retrying once" in result.stderr
    log = (tmp_path / "claude.log").read_text(encoding="utf-8")
    assert log.count("---CALL---") == 3
    assert "previous reply was not valid JSON" in log
    assert (tmp_path / "captured-scenarios.json").is_file()


def test_invalid_scenario_json_fails_after_retry(tmp_path: Path) -> None:
    env = _setup(tmp_path, scenarios='{"scenarios": [', scenario_repair='{"scenarios": [')
    result = _run(env)
    assert result.returncode == 2
    assert "propose" in result.stderr.lower()
    assert "valid JSON" in result.stderr
    assert not (tmp_path / "captured-scenarios.json").exists()


def test_fewer_than_three_valid_scenarios_fails_after_retry(tmp_path: Path) -> None:
    scenarios = {"scenarios": [_scenario("s1"), _scenario("s2", "staff")]}
    env = _setup(tmp_path, scenarios=scenarios, scenario_repair=scenarios)
    result = _run(env)
    assert result.returncode == 2
    assert "3-5 valid scenarios" in result.stderr
    assert not (tmp_path / "captured-scenarios.json").exists()


def test_invalid_findings_json_fails_after_retry(tmp_path: Path) -> None:
    env = _setup(tmp_path, findings='{"summary": "missing findings"}')
    result = _run(env)
    assert result.returncode == 2
    assert "critic" in result.stderr.lower()
    assert "valid JSON" in result.stderr


def test_scenarios_are_validated_bounded_and_capture_is_used(tmp_path: Path) -> None:
    scenarios = {
        "scenarios": [
            _scenario("s1"),
            _scenario("s2", "staff"),
            _scenario("s3", "robot"),
            _scenario(
                "s4",
                steps=[{"action": "goto", "url": "https://example.com/phish"}],
            ),
            _scenario("s5", "admin"),
            _scenario("s6", "host"),
            _scenario("s7"),
            _scenario("s8", steps=[{"action": "goto", "url": "/\t/evil.com"}]),
            _scenario("s9", steps=[{"action": "goto", "url": "/\n/evil.com"}]),
            _scenario("s10", steps=[{"action": "goto", "url": "/\r/evil.com"}]),
            _scenario("s11", steps=[{"action": "goto", "url": "//evil.com"}]),
            _scenario("s12", steps=[{"action": "goto", "url": "/\\evil.com"}]),
        ]
    }
    env = _setup(tmp_path, scenarios=scenarios, MAX_SCENARIOS="3")
    result = _run(env)
    assert result.returncode == 0, result.stderr
    captured = json.loads((tmp_path / "captured-scenarios.json").read_text(encoding="utf-8"))
    assert [item["id"] for item in captured["scenarios"]] == ["s1", "s2", "s5"]
    assert "dropped scenario" in result.stderr.lower()
    for scenario in captured["scenarios"]:
        for step in scenario["steps"]:
            if step["action"] == "goto":
                assert step["url"].startswith("/") and not step["url"].startswith("//")
                assert not any(ch.isspace() or ord(ch) < 0x20 for ch in step["url"])


def test_scenario_ids_are_sanitized_and_bounded(tmp_path: Path) -> None:
    scenarios = {
        "scenarios": [
            _scenario("a" * 200),
            _scenario("../bad id/"),
            _scenario("staff-serves", "staff"),
        ]
    }
    env = _setup(tmp_path, scenarios=scenarios, MAX_SCENARIOS="3")
    result = _run(env)
    assert result.returncode == 0, result.stderr
    captured = json.loads((tmp_path / "captured-scenarios.json").read_text(encoding="utf-8"))
    ids = [item["id"] for item in captured["scenarios"]]
    assert ids == ["a" * 48, "bad-id", "staff-serves"]
    assert all(re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", sid) for sid in ids)


def test_findings_are_validated_and_clamped(tmp_path: Path) -> None:
    findings = {
        "summary": "Several candidates.",
        "scenarios": [],
        "findings": [
            _finding("[bug] Invalid lane", lane="docs"),
            _finding("[bug] Missing evidence", evidence=[]),
            _finding("[bug] Missing goals", goal_ids=[]),
            _finding("[bug] Missing repro", reproduction_steps=[]),
            _finding("[bug] Missing confidence", confidence=""),
            _finding("[bug] Missing dedupe", dedupe_checked=""),
            _finding("[bug] Alpha widget crash", evidence=["a.json"]),
            _finding("[bug] Beta checkout spinner", evidence=["b.json"]),
            _finding("[bug] Gamma receipt blank", evidence=["c.json"]),
        ],
    }
    env = _setup(tmp_path, findings=findings, MAX_FINDINGS="2")
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert "created=2" in result.stdout
    assert "dropped finding" in result.stderr
    gh_calls = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert gh_calls.count("issue create") == 2
    assert "Alpha widget crash" in gh_calls
    assert "Beta checkout spinner" in gh_calls
    assert "Missing confidence" not in gh_calls
    assert "Missing dedupe" not in gh_calls


def test_confidence_and_dedupe_gates_drop_all_findings(tmp_path: Path) -> None:
    findings = {
        "summary": "Invalid findings only.",
        "scenarios": [],
        "findings": [
            _finding("[bug] Missing confidence", confidence=""),
            _finding("[bug] Missing dedupe", dedupe_checked=""),
        ],
    }
    env = _setup(tmp_path, findings=findings)
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert "created=0" in result.stdout
    gh_calls = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "issue create" not in gh_calls


def test_dry_run_dedupes_existing_and_in_run_duplicates(tmp_path: Path) -> None:
    existing = [{"number": 12, "title": "[bug] Alpha widget crash on load", "state": "CLOSED"}]
    findings = {
        "summary": "Dry run.",
        "scenarios": [],
        "findings": [
            _finding("[bug] Alpha widget crash"),
            _finding("[bug] Beta checkout spinner"),
            _finding("[bug] Beta checkout spinner hangs"),
        ],
    }
    env = _setup(tmp_path, findings=findings, existing=existing)
    result = _run(env, "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "[dry-run] would create: [bug] Beta checkout spinner" in result.stdout
    assert result.stdout.count("[dry-run] would create:") == 1
    gh_calls = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "issue create" not in gh_calls


def test_script_requires_gh_token_and_repository(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    env.pop("GH_TOKEN")
    result = _run(env)
    assert result.returncode != 0
    assert "GH_TOKEN" in result.stderr


FAKE_PLAYWRIGHT = r"""
const fs = require('node:fs')

const state = {
  baseURL: '',
  gotoCalls: [],
  actions: [],
  routePatterns: [],
  routeResults: [],
  expectTextResolved: [],
  emitErrors: process.env.FAKE_EMIT_ERRORS === '1',
  emitAbort: process.env.FAKE_EMIT_ABORT === '1',
  failRole: process.env.FAKE_FAIL_ROLE || '',
}

class FakeRoute {
  constructor(method, url) {
    this.method = method
    this.url = url
    this.continued = false
    this.fulfilled = null
  }
  request() {
    return { method: () => this.method, url: () => this.url }
  }
  async continue() {
    this.continued = true
  }
  async fulfill(response) {
    this.fulfilled = response
  }
}

class FakePage {
  constructor() {
    this.routes = []
    this.handlers = {}
    this.keyboard = { press: async (key) => { state.actions.push(`press:${key}`) } }
  }
  on(event, callback) {
    ;(this.handlers[event] ||= []).push(callback)
  }
  async route(pattern, handler) {
    state.routePatterns.push(pattern)
    this.routes.push(handler)
  }
  setDefaultTimeout() {}
  setDefaultNavigationTimeout() {}
  async goto(url) {
    state.gotoCalls.push(url)
    const probes = [
      ['GET', '/api/bars/demo-bar'],
      ['HEAD', '/api/bars/demo-bar'],
      ['OPTIONS', '/api/bars/demo-bar'],
      ['POST', '/api/bars/demo-bar/orders'],
      ['PUT', '/api/admin/bar'],
      ['PATCH', '/api/admin/bar'],
      ['DELETE', '/api/admin/drinks/d1'],
    ]
    for (const handler of this.routes) {
      for (const [method, pathname] of probes) {
        const route = new FakeRoute(method, state.baseURL.replace(/\/$/, '') + pathname)
        await handler(route)
        state.routeResults.push({
          method,
          pathname,
          continued: route.continued,
          status: route.fulfilled ? route.fulfilled.status : null,
          body: route.fulfilled ? route.fulfilled.body : null,
        })
      }
    }
    if (state.emitErrors) {
      for (const callback of this.handlers.response || []) {
        callback({
          status: () => 500,
          url: () => `${state.baseURL.replace(/\/$/, '')}/api/broken`,
          request: () => ({ method: () => 'GET' }),
        })
      }
      for (const callback of this.handlers.requestfailed || []) {
        callback({
          method: () => 'POST',
          url: () => `${state.baseURL.replace(/\/$/, '')}/api/fail`,
          failure: () => ({ errorText: 'net::ERR_FAILED' }),
        })
      }
      for (const callback of this.handlers.console || []) {
        callback({ type: () => 'error', text: () => 'console boom' })
      }
      for (const callback of this.handlers.pageerror || []) {
        callback(new Error('page boom'))
      }
    }
    if (state.emitAbort) {
      for (const callback of this.handlers.requestfailed || []) {
        callback({
          method: () => 'GET',
          url: () => `${state.baseURL.replace(/\/$/, '')}/api/staff/me`,
          failure: () => ({ errorText: 'net::ERR_ABORTED' }),
        })
      }
    }
    return { status: () => 200 }
  }
  async waitForTimeout() {}
  getByRole(role, options = {}) {
    const name = options.name || ''
    return {
      first: () => ({
        click: async () => {
          if (state.failRole === role) throw new Error('click failed')
          state.actions.push(`click:${role}:${name}`)
        },
        waitFor: async () => { state.actions.push(`expect_role:${role}:${name}`) },
      }),
    }
  }
  getByLabel(label) {
    return {
      first: () => ({
        fill: async (value) => { state.actions.push(`fill:${label}:${value}`) },
      }),
    }
  }
  getByText(text) {
    const all =
      text === 'Served'
        ? [
            {
              visible: false,
              tag: 'hidden <option value="served">Served</option>',
              kind: 'option',
            },
            { visible: true, tag: 'visible <span>Served</span>', kind: 'span' },
          ]
        : text === 'HiddenOnly'
          ? [{ visible: false, tag: 'hidden <option>HiddenOnly</option>', kind: 'option' }]
          : [{ visible: true, tag: `visible <span>${text}</span>`, kind: 'span' }]
    const makeLocator = (matches) => ({
      filter: (options = {}) =>
        makeLocator(options.visible ? matches.filter((item) => item.visible) : matches),
      first: () => {
        const item = matches[0]
        return {
          waitFor: async ({ state: wantState = 'visible' } = {}) => {
            if (!item) {
              const hidden = all.find((entry) => !entry.visible)
              throw new Error(
                `TimeoutError: locator.waitFor: Timeout 4000ms exceeded. ` +
                  `locator resolved to ${hidden ? hidden.tag : 'hidden element'}`
              )
            }
            if (wantState === 'visible' && !item.visible) {
              throw new Error(
                `TimeoutError: locator.waitFor: Timeout 4000ms exceeded. ` +
                  `locator resolved to ${item.tag}`
              )
            }
            state.actions.push(`expect_text:${text}`)
            state.expectTextResolved.push(`${text}:${item.kind}`)
          },
        }
      },
    })
    return makeLocator(all)
  }
  async evaluate() {
    return {
      url: '/b/demo-bar',
      title: 'Homebar',
      lang: 'en',
      headings: ['h1: The Home Bar'],
      buttons: [],
      links: [],
      text: 'ok',
      horizontalOverflow: false,
    }
  }
  async screenshot({ path }) {
    fs.writeFileSync(path, 'png')
  }
}

function saveState() {
  if (process.env.FAKE_STATE_FILE) {
    fs.writeFileSync(process.env.FAKE_STATE_FILE, JSON.stringify(state))
  }
}

exports.chromium = {
  launch: async () => ({
    newContext: async (options) => {
      state.baseURL = options.baseURL
      const page = new FakePage()
      return {
        newPage: async () => page,
        close: async () => { saveState() },
      }
    },
    close: async () => { saveState() },
  }),
}
"""


def _run_embedded_runner(
    tmp_path: Path,
    scenarios: list[dict],
    *,
    base_url: str,
    extra_env: dict[str, str] | None = None,
) -> tuple[dict, dict]:
    text = SCRIPT.read_text(encoding="utf-8")
    match = re.search(
        r"cat > \"\$SIM_TMP/runner\.cjs\" <<'JS'\n(.*?)\nJS\n",
        text,
        re.DOTALL,
    )
    assert match, "embedded Playwright runner not found in user-sim.sh"
    runner = tmp_path / "runner.cjs"
    runner.write_text(match.group(1) + "\n", encoding="utf-8")
    fake = tmp_path / "fake-playwright.cjs"
    fake.write_text(FAKE_PLAYWRIGHT, encoding="utf-8")
    scenarios_file = tmp_path / "runner-scenarios.json"
    scenarios_file.write_text(json.dumps({"scenarios": scenarios}), encoding="utf-8")
    artifacts = tmp_path / "runner-artifacts"
    artifacts.mkdir()
    state_file = tmp_path / "runner-state.json"
    env = os.environ.copy()
    for key in ("FAKE_EMIT_ERRORS", "FAKE_EMIT_ABORT", "FAKE_FAIL_ROLE"):
        env.pop(key, None)
    env.update(
        {
            "PLAYWRIGHT_MODULE": str(fake),
            "USER_SIM_BASE_URL": base_url,
            "FAKE_STATE_FILE": str(state_file),
        }
    )
    env.update(extra_env or {})
    result = subprocess.run(
        ["node", str(runner), str(scenarios_file), str(artifacts)],
        cwd=ROOT,
        text=True,
        capture_output=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    artifact = json.loads(
        (artifacts / f"scenario-{scenarios[0]['id']}.json").read_text(encoding="utf-8")
    )
    state = json.loads(state_file.read_text(encoding="utf-8"))
    return artifact, state


def test_playwright_runner_executes_steps_and_records_errors(tmp_path: Path) -> None:
    scenario = _scenario(
        "guest-local",
        steps=[
            {"action": "goto", "url": "/b/demo-bar"},
            {"action": "click", "role": "button", "name": "Add Negroni"},
            {"action": "fill", "label": "Guest name", "value": "Alex"},
            {"action": "press", "key": "Enter"},
            {"action": "expect_text", "text": "Order placed"},
            {"action": "expect_role", "role": "heading", "name": "Order queue"},
            {"action": "wait", "ms": 5},
            {"action": "screenshot", "name": "cart"},
        ],
    )
    artifact, state = _run_embedded_runner(
        tmp_path,
        [scenario],
        base_url="http://127.0.0.1:4173",
        extra_env={"FAKE_EMIT_ERRORS": "1", "FAKE_FAIL_ROLE": "button"},
    )
    assert artifact["id"] == "guest-local"
    assert artifact["screenshots"] == ["guest-local-cart.png", "guest-local-final.png"]
    assert all(
        (tmp_path / "runner-artifacts" / name).is_file() for name in artifact["screenshots"]
    )
    assert [step["status"] for step in artifact["steps"]] == [
        "ok", "error", "ok", "ok", "ok", "ok", "ok", "ok"
    ]
    assert "click failed" in artifact["steps"][1]["error"]
    assert artifact["steps"][0]["digest"]["url"] == "/b/demo-bar"
    assert artifact["consoleErrors"] == ["console boom"]
    assert artifact["pageErrors"] == ["Error: page boom"]
    assert artifact["networkErrors"] == [
        "500 GET /api/broken",
        "FAILED POST /api/fail net::ERR_FAILED",
    ]
    assert artifact["readOnlyViolations"] == []
    assert state["routePatterns"] == []
    assert state["gotoCalls"] == ["/b/demo-bar"]
    assert "fill:Guest name:Alex" in state["actions"]
    assert "press:Enter" in state["actions"]
    assert "expect_text:Order placed" in state["actions"]
    assert "expect_role:heading:Order queue" in state["actions"]


def test_playwright_runner_ignores_aborted_requests(tmp_path: Path) -> None:
    scenario = _scenario(
        "staff-walk-up-order",
        steps=[{"action": "goto", "url": "/staff"}],
    )
    artifact, _state = _run_embedded_runner(
        tmp_path,
        [scenario],
        base_url="http://127.0.0.1:4173",
        extra_env={"FAKE_EMIT_ERRORS": "1", "FAKE_EMIT_ABORT": "1"},
    )
    assert artifact["networkErrors"] == [
        "500 GET /api/broken",
        "FAILED POST /api/fail net::ERR_FAILED",
    ]


def test_playwright_runner_expect_text_ignores_hidden_option_before_visible_text(
    tmp_path: Path,
) -> None:
    scenario = _scenario(
        "admin-orders",
        persona="admin",
        steps=[
            {"action": "goto", "url": "/admin/orders"},
            {"action": "expect_text", "text": "Served"},
            {"action": "expect_text", "text": "HiddenOnly"},
        ],
    )
    artifact, state = _run_embedded_runner(
        tmp_path, [scenario], base_url="http://127.0.0.1:4173"
    )
    assert [step["status"] for step in artifact["steps"]] == ["ok", "ok", "error"]
    assert "hidden <option" in artifact["steps"][2]["error"]
    assert "Served:span" in state["expectTextResolved"]
    assert artifact["screenshots"] == ["admin-orders-final.png"]
    assert all(
        (tmp_path / "runner-artifacts" / name).is_file() for name in artifact["screenshots"]
    )


def test_playwright_runner_blocks_mutations_on_non_local_targets(tmp_path: Path) -> None:
    scenario = _scenario("guest-prod", steps=[{"action": "goto", "url": "/b/demo-bar"}])
    artifact, state = _run_embedded_runner(
        tmp_path, [scenario], base_url="https://homebar-8d5.pages.dev"
    )
    assert artifact["steps"][0]["status"] == "ok"
    assert state["routePatterns"] == ["**/api/**"]
    by_method = {item["method"]: item for item in state["routeResults"]}
    for method in ("GET", "HEAD", "OPTIONS"):
        assert by_method[method]["continued"] is True
        assert by_method[method]["status"] is None
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        item = by_method[method]
        assert item["continued"] is False
        assert item["status"] == 403
        assert "user-sim read-only production guard" in item["body"]
    assert artifact["readOnlyViolations"] == [
        "POST /api/bars/demo-bar/orders",
        "PUT /api/admin/bar",
        "PATCH /api/admin/bar",
        "DELETE /api/admin/drinks/d1",
    ]


def test_playwright_runner_rejects_unsafe_goto_bypass(tmp_path: Path) -> None:
    scenario = _scenario(
        "bypass",
        steps=[
            {"action": "goto", "url": "/\t/evil.com"},
            {"action": "goto", "url": "/b/demo-bar"},
        ],
    )
    artifact, state = _run_embedded_runner(
        tmp_path, [scenario], base_url="http://127.0.0.1:4173"
    )
    assert artifact["steps"][0]["status"] == "error"
    assert "blocked unsafe goto url" in artifact["steps"][0]["error"]
    assert state["gotoCalls"] == ["/b/demo-bar"]


def test_backlog_capacity_guard_skips_filing_when_full(tmp_path: Path) -> None:
    full_backlog = [
        {
            "number": i,
            "title": f"[idea] Pending idea {i}",
            "state": "OPEN",
            "labels": [{"name": "idea"}],
        }
        for i in range(1, 16)
    ]
    findings = {
        "summary": "One bug.",
        "scenarios": [],
        "findings": [_finding("[bug] New finding beyond backlog cap")],
    }
    env = _setup(
        tmp_path,
        findings=findings,
        existing=full_backlog,
        BACKLOG_MAX_PENDING="15",
    )
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert "backlog pending=15/15" in result.stdout
    assert "created=0" in result.stdout
    assert "backlog cap reached" in result.stdout
    gh_calls = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "issue create" not in gh_calls
