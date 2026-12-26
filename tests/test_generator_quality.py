"""Runtime quality/backlog-cap tests for ux-sim.sh and idea-scout.sh."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UX_SCRIPT = ROOT / ".github" / "scripts" / "ux-sim.sh"
SCOUT_SCRIPT = ROOT / ".github" / "scripts" / "idea-scout.sh"

CLAUDE_STUB = """#!/usr/bin/env bash
cat >/dev/null
cat "$REPLY_FILE"
"""

GH_STUB = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$GH_LOG"
if [ "$1" = "issue" ] && [ "$2" = "list" ]; then
  cat "$EXISTING_FILE"
  exit 0
fi
if [ "$1" = "label" ]; then exit 0; fi
if [ "$1" = "api" ] && [[ "$*" == *"issues?state=open"* ]]; then
  printf '[%s]\\n' "$(cat "$EXISTING_FILE")"
  exit 0
fi
if [ "$1" = "issue" ] && [ "$2" = "create" ]; then
  printf 'https://example.test/issues/9\\n'
  exit 0
fi
printf '[]\\n'
"""

NPX_STUB = """#!/usr/bin/env bash
mkdir -p "$UX_ARTIFACT_DIR"
printf '{}\\n' > "$UX_ARTIFACT_DIR/persona-test.json"
exit 0
"""


def _write_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def _run(
    script: Path,
    tmp_path: Path,
    reply: dict,
    *,
    existing: list | None = None,
    extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    _write_exec(bin_dir / "claude", CLAUDE_STUB)
    _write_exec(bin_dir / "gh", GH_STUB)
    _write_exec(bin_dir / "npx", NPX_STUB)
    existing_file = tmp_path / "existing.json"
    existing_file.write_text(json.dumps(existing or []), encoding="utf-8")
    reply_file = tmp_path / "reply.json"
    reply_file.write_text(json.dumps(reply), encoding="utf-8")
    env = os.environ.copy()
    for key in (
        "AGENT",
        "AGENT_MODE",
        "AGENT_MODEL",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "PUSH_TOKEN",
        "DEEPSEEK_API_KEY",
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "GITHUB_STEP_SUMMARY",
        "DRY_RUN",
    ):
        env.pop(key, None)
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "AGENT": "claude",
            "ANTHROPIC_API_KEY": "dummy",
            "GH_TOKEN": "dummy",
            "GITHUB_REPOSITORY": "sooflee/homebar",
            "ISSUE_ASSIGNEE": "sooflee",
            "GH_LOG": str(tmp_path / "gh.log"),
            "EXISTING_FILE": str(existing_file),
            "REPLY_FILE": str(reply_file),
            "UX_ARTIFACT_DIR": str(tmp_path / "artifacts"),
            **(extra or {}),
        }
    )
    return subprocess.run(
        ["bash", str(script), "--dry-run"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _ux_finding(**overrides: object) -> dict:
    finding = {
        "title": "[bug] Guest cart CTA clipped",
        "lane": "bug",
        "severity": "med",
        "confidence": "high",
        "persona": "guest",
        "route": "/b/demo-bar",
        "viewport": "390x844",
        "goal_ids": ["G1"],
        "problem": "CTA is clipped.",
        "reproduction_steps": ["Open /b/demo-bar", "Open the cart"],
        "evidence": ["persona-test.json step 2"],
        "recommendation": "Keep CTA visible.",
        "dedupe_checked": "checked open issues",
    }
    finding.update(overrides)
    return finding


def test_ux_sim_quality_gate_and_backlog_cap(tmp_path: Path) -> None:
    valid = {"summary": "ok", "personas": [], "findings": [_ux_finding()]}
    proc = _run(UX_SCRIPT, tmp_path, valid)
    assert proc.returncode == 0, proc.stderr
    assert "[dry-run] would create: [bug] Guest cart CTA clipped" in proc.stdout
    assert "backlog pending=0/15" in proc.stdout

    missing = {
        "summary": "ok",
        "personas": [],
        "findings": [
            _ux_finding(confidence=""),
            _ux_finding(route="", title="[bug] Missing route"),
            _ux_finding(reproduction_steps=[], title="[bug] Missing steps"),
            _ux_finding(dedupe_checked="", title="[bug] Missing dedupe"),
        ],
    }
    proc = _run(UX_SCRIPT, tmp_path / "missing", missing)
    assert proc.returncode == 0, proc.stderr
    assert "created=0" in proc.stdout
    assert "would create" not in proc.stdout

    full = [
        {
            "number": i,
            "title": f"[idea] Pending {i}",
            "state": "OPEN",
            "labels": [{"name": "idea"}],
        }
        for i in range(15)
    ]
    proc = _run(UX_SCRIPT, tmp_path / "full", valid, existing=full)
    assert proc.returncode == 0, proc.stderr
    assert "backlog pending=15/15" in proc.stdout
    assert "created=0" in proc.stdout
    assert "backlog cap reached" in proc.stdout


def test_idea_scout_quality_gate_and_backlog_cap(tmp_path: Path) -> None:
    idea = {
        "title": "[feature] Add queue shortcut",
        "lane": "feature",
        "goal_ids": ["G2"],
        "priority_hint": "p2",
        "problem": "Staff need a shortcut.",
        "evidence": ["docs/PRD.md:1"],
        "proposed_outcome": "Shortcut exists.",
        "if_we_do_nothing": "Slow staff.",
        "rough_size": "S",
        "confidence": "med",
        "dedupe_checked": "checked open issues",
    }
    valid = {"ideas": [idea], "goal_questions": []}
    proc = _run(SCOUT_SCRIPT, tmp_path, valid, extra={"MAX_IDEAS_PER_RUN": "2"})
    assert proc.returncode == 0, proc.stderr
    assert "[dry-run] would create: [feature] Add queue shortcut" in proc.stdout
    assert "backlog pending=0/15" in proc.stdout

    missing = {"ideas": [{**idea, "dedupe_checked": ""}], "goal_questions": []}
    proc = _run(SCOUT_SCRIPT, tmp_path / "missing", missing)
    assert proc.returncode == 0, proc.stderr
    assert "created=0" in proc.stdout
    assert "would create" not in proc.stdout

    full = [
        {
            "number": i,
            "title": f"[idea] Pending {i}",
            "state": "OPEN",
            "labels": [{"name": "idea"}],
        }
        for i in range(15)
    ]
    proc = _run(SCOUT_SCRIPT, tmp_path / "full", valid, existing=full)
    assert proc.returncode == 0, proc.stderr
    assert "backlog pending=15/15" in proc.stdout
    assert "created=0" in proc.stdout
    assert "backlog cap reached" in proc.stdout
