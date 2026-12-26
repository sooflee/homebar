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
  if [ "${GH_ADVISORY_LIST_FAIL:-}" = "1" ]; then exit 1; fi
  cat "$GH_ADVISORIES"
  exit 0
fi
if [ "$1" = "api" ] && [[ "$*" == *"security-advisories"* ]] &&
   [[ "$*" == *"--method POST"* ]]; then
  if [ "${GH_ADVISORY_POST_FAIL:-}" = "1" ]; then exit 1; fi
  cat > "$ADVISORY_PAYLOAD"
  printf '{"ghsa_id":"GHSA-test","html_url":"https://github.com/x/y/security/advisories/GHSA-test"}\\n'
  exit 0
fi
exit 1
"""


def _write_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def _private_finding(title: str = "[bug] Auth bypass in internal digest") -> dict:
    return {
        "title": title,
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
    }


def _public_finding(title: str = "[bug] Pin helper action") -> dict:
    return {
        "title": title,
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
    }


def _run(
    tmp_path: Path,
    findings: dict,
    *,
    advisories: list | None = None,
    extra: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], Path, Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_exec(bin_dir / "claude", CLAUDE_STUB)
    _write_exec(bin_dir / "gh", GH_STUB)
    existing = tmp_path / "existing.json"
    existing.write_text("[]", encoding="utf-8")
    advisory_file = tmp_path / "advisories.json"
    advisory_file.write_text(json.dumps([advisories or []]), encoding="utf-8")
    payload = tmp_path / "advisory.json"
    reply = tmp_path / "reply.json"
    reply.write_text(json.dumps(findings), encoding="utf-8")
    summary = tmp_path / "summary.md"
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
            "GH_ADVISORIES": str(advisory_file),
            "SECURITY_REPLY": str(reply),
            "ADVISORY_PAYLOAD": str(payload),
            "GITHUB_STEP_SUMMARY": str(summary),
            **(extra or {}),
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
    return proc, payload, summary, tmp_path / "gh.log"


def test_private_findings_file_draft_advisories_and_public_findings_issues(
    tmp_path: Path,
) -> None:
    findings = {
        "scan_summary": "Reviewed auth and workflows; Auth bypass in internal digest is live.",
        "findings": [
            _private_finding(),
            _public_finding(),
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
    proc, payload, summary, gh_log = _run(tmp_path, findings)
    assert proc.returncode == 0, proc.stderr
    assert "created=1 private_advisories=1" in proc.stdout
    assert "Auth bypass in internal digest" not in proc.stdout
    assert "Auth bypass in internal digest" not in proc.stderr
    assert "Auth bypass in internal digest" not in summary.read_text(encoding="utf-8")
    assert "Missing confidence finding" not in proc.stdout
    advisory = json.loads(payload.read_text(encoding="utf-8"))
    assert "Auth bypass in internal digest" in advisory["summary"]
    assert advisory["severity"] == "high"
    assert "**Confidence:** high" in advisory["description"]
    calls = gh_log.read_text(encoding="utf-8")
    assert calls.count("issue create") == 1
    assert "Pin helper action" in calls
    assert "Auth bypass in internal digest" not in calls
    body_has_one_goal = calls.count("Goal(s)")
    assert body_has_one_goal == 1


def test_private_finding_duplicate_is_redacted_from_logs(tmp_path: Path) -> None:
    findings = {"scan_summary": "ok", "findings": [_private_finding()]}
    advisories = [
        {
            "summary": "[bug] Auth bypass in internal digest",
            "ghsa_id": "GHSA-old",
            "state": "draft",
        }
    ]
    proc, payload, summary, gh_log = _run(tmp_path, findings, advisories=advisories)
    assert proc.returncode == 0, proc.stderr
    assert "private_advisories=0" in proc.stdout
    assert "skipped=1" in proc.stdout
    for text in (proc.stdout, proc.stderr, summary.read_text(encoding="utf-8")):
        assert "Auth bypass in internal digest" not in text
    assert "private finding" in proc.stdout
    assert not payload.exists()
    assert "issue create" not in gh_log.read_text(encoding="utf-8")


def test_private_listing_failure_fails_closed_without_leaking_title(tmp_path: Path) -> None:
    findings = {"scan_summary": "ok", "findings": [_private_finding()]}
    proc, payload, summary, _ = _run(
        tmp_path, findings, extra={"GH_ADVISORY_LIST_FAIL": "1"}
    )
    assert proc.returncode != 0
    assert "private advisory filing failed" in proc.stderr
    for text in (proc.stdout, proc.stderr, summary.read_text(encoding="utf-8")):
        assert "Auth bypass in internal digest" not in text
    assert not payload.exists()


def test_private_advisory_post_failure_fails_closed(tmp_path: Path) -> None:
    findings = {"scan_summary": "ok", "findings": [_private_finding()]}
    proc, _, summary, _ = _run(
        tmp_path, findings, extra={"GH_ADVISORY_POST_FAIL": "1"}
    )
    assert proc.returncode != 0
    assert "private_failed=1" in proc.stdout
    assert "private advisory filing failed" in proc.stderr
    assert "Auth bypass in internal digest" not in summary.read_text(encoding="utf-8")
