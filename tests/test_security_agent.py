"""Tests for security-agent.sh quality gates and private-advisory routing."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "security-agent.sh"

CLAUDE_STUB = """#!/usr/bin/env bash
cat >/dev/null
cat "$SECURITY_REPLY"
"""

GH_STUB = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$GH_LOG"
if [ "$1" = "issue" ] && [ "$2" = "list" ]; then
  cat "$GH_EXISTING"
  exit 0
fi
if [ "$1" = "issue" ] && [ "$2" = "create" ]; then
  printf 'https://example.test/issues/42\\n'
  exit 0
fi
if [ "$1" = "api" ] && [[ "$*" == *"security-advisories?"* ]]; then
  printf '[]\\n'
  exit 0
fi
if [ "$1" = "api" ] && [[ "$*" == *"security-advisories"* ]] &&
   [[ "$*" == *"--method POST"* ]]; then
  cat > "$ADVISORY_PAYLOAD"
  printf '{"ghsa_id":"GHSA-test","html_url":"https://github.com/x/y/security/advisories/GHSA-test"}\\n'
  exit 0
fi
exit 1
"""


def _write_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def test_private_findings_file_draft_advisories_and_public_findings_issues(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_exec(bin_dir / "claude", CLAUDE_STUB)
    _write_exec(bin_dir / "gh", GH_STUB)
    existing = tmp_path / "existing.json"
    existing.write_text("[]", encoding="utf-8")
    payload = tmp_path / "advisory.json"
    reply = tmp_path / "reply.json"
    findings = {
        "scan_summary": "Reviewed auth and workflows.",
        "findings": [
            {
                "title": "[bug] Auth bypass in internal digest",
                "lane": "bug",
                "severity": "high",
                "confidence": "high",
                "disclosure": "private",
                "cwe": "CWE-287",
                "goal_ids": ["G7"],
                "problem": "Bearer comparison fails open.",
                "evidence": ["src/routes_internal.py:12"],
                "attack_scenario": "An external caller reads private digest.",
                "recommendation": "Fail closed on missing token.",
                "dedupe_checked": "No existing issue or advisory.",
            },
            {
                "title": "[bug] Pin helper action",
                "lane": "refactor",
                "severity": "low",
                "confidence": "med",
                "disclosure": "public",
                "cwe": "",
                "goal_ids": ["G7"],
                "problem": "An action tag is not pinned.",
                "evidence": [".github/workflows/x.yml:5"],
                "attack_scenario": "A compromised tag could run code.",
                "recommendation": "Pin to the release SHA.",
                "dedupe_checked": "Checked open/closed issues; no duplicate.",
            },
            {
                "title": "[bug] Missing confidence finding",
                "lane": "bug",
                "severity": "high",
                "disclosure": "private",
                "goal_ids": ["G7"],
                "problem": "p",
                "evidence": ["src/auth.py:1"],
                "attack_scenario": "a",
                "recommendation": "r",
                "dedupe_checked": "checked",
            },
        ],
    }
    reply.write_text(json.dumps(findings), encoding="utf-8")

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
            "MAX_FINDINGS": "4",
            "GH_LOG": str(tmp_path / "gh.log"),
            "GH_EXISTING": str(existing),
            "SECURITY_REPLY": str(reply),
            "ADVISORY_PAYLOAD": str(payload),
        }
    )
    proc = subprocess.run(
        ["bash", str(SCRIPT)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert "created=1 private_advisories=1" in proc.stdout
    assert "Missing confidence finding" not in proc.stdout
    assert "Auth bypass in internal digest" not in proc.stdout
    advisory = json.loads(payload.read_text(encoding="utf-8"))
    assert "Auth bypass in internal digest" in advisory["summary"]
    assert advisory["severity"] == "high"
    assert "**Confidence:** high" in advisory["description"]
    gh_calls = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert gh_calls.count("issue create") == 1
    assert "Pin helper action" in gh_calls
    assert "Auth bypass in internal digest" not in gh_calls
