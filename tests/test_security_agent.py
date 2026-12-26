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
if [ "${CLAUDE_FAIL:-}" = "1" ]; then
  cat "$SECURITY_REPLY" >&2
  exit 1
fi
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
if [ "$1" = "api" ] && [[ "$*" == *"issues?state=open"* ]]; then
  printf '[%s]\\n' "$(cat "$GH_EXISTING")"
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
    bin_dir.mkdir(parents=True, exist_ok=True)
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
    summary_text = summary.read_text(encoding="utf-8")
    assert "failed closed" in summary_text
    for text in (proc.stdout, proc.stderr, summary_text):
        assert "Auth bypass in internal digest" not in text
    assert not payload.exists()


def test_public_finding_matching_existing_advisory_is_not_filed_publicly(
    tmp_path: Path,
) -> None:
    advisories = [
        {
            "summary": "[bug] Auth bypass in internal digest",
            "ghsa_id": "GHSA-old",
            "state": "draft",
        }
    ]
    findings = {
        "scan_summary": "ok",
        "findings": [_public_finding("[bug] Auth bypass in internal digest")],
    }
    proc, _, summary, gh_log = _run(tmp_path, findings, advisories=advisories)
    assert proc.returncode == 0, proc.stderr
    assert "created=0" in proc.stdout
    assert "skipped=1" in proc.stdout
    for text in (proc.stdout, proc.stderr, summary.read_text(encoding="utf-8")):
        assert "Auth bypass in internal digest" not in text
    assert "issue create" not in gh_log.read_text(encoding="utf-8")


def test_private_advisory_post_failure_fails_closed(tmp_path: Path) -> None:
    findings = {"scan_summary": "ok", "findings": [_private_finding()]}
    proc, _, summary, _ = _run(
        tmp_path, findings, extra={"GH_ADVISORY_POST_FAIL": "1"}
    )
    assert proc.returncode != 0
    assert "private_failed=1" in proc.stdout
    assert "private advisory filing failed" in proc.stderr
    assert "Auth bypass in internal digest" not in summary.read_text(encoding="utf-8")


def test_dropped_private_finding_withholds_scan_summary(tmp_path: Path) -> None:
    findings = {
        "scan_summary": "Found Auth bypass in internal digest; details withheld check.",
        "findings": [
            {
                "title": "[bug] Auth bypass in internal digest",
                "lane": "bug",
                "severity": "high",
                "disclosure": "private",
                "goal_ids": ["G7"],
                "problem": "p",
                "evidence": ["src/auth.py:1"],
                "attack_scenario": "a",
                "recommendation": "r",
                "dedupe_checked": "checked",
            }
        ],
    }
    proc, payload, summary, gh_log = _run(tmp_path, findings)
    assert proc.returncode == 0, proc.stderr
    assert "private_findings_were_filed" not in proc.stdout
    for text in (proc.stdout, proc.stderr, summary.read_text(encoding="utf-8")):
        assert "Auth bypass in internal digest" not in text
        assert "Found Auth bypass" not in text
    assert not payload.exists()
    assert "issue create" not in gh_log.read_text(encoding="utf-8")


def test_missing_disclosure_defaults_to_private(tmp_path: Path) -> None:
    finding = _private_finding()
    finding.pop("disclosure")
    proc, payload, _, gh_log = _run(
        tmp_path, {"scan_summary": "ok", "findings": [finding]}
    )
    assert proc.returncode == 0, proc.stderr
    assert "private_advisories=1" in proc.stdout
    assert payload.is_file()
    assert "issue create" not in gh_log.read_text(encoding="utf-8")


def test_public_finding_stops_at_backlog_cap(tmp_path: Path) -> None:
    existing = [
        {
            "number": i,
            "title": f"[idea] Pending {i}",
            "state": "OPEN",
            "labels": [{"name": "idea"}],
        }
        for i in range(1, 16)
    ]
    one = existing[:1]
    cap_dir = tmp_path / "cap"
    bin_dir = cap_dir / "bin"
    bin_dir.mkdir(parents=True)
    _write_exec(bin_dir / "claude", CLAUDE_STUB)
    _write_exec(bin_dir / "gh", GH_STUB)
    (cap_dir / "existing.json").write_text(json.dumps(one), encoding="utf-8")
    (cap_dir / "advisories.json").write_text("[[]]", encoding="utf-8")
    (cap_dir / "reply.json").write_text(
        json.dumps({"scan_summary": "ok", "findings": [_public_finding()]}), encoding="utf-8"
    )
    env = os.environ.copy()
    for key in (
        "AGENT_MODE",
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
            "BACKLOG_MAX_PENDING": "1",
            "GH_LOG": str(cap_dir / "gh.log"),
            "GH_EXISTING": str(cap_dir / "existing.json"),
            "GH_ADVISORIES": str(cap_dir / "advisories.json"),
            "SECURITY_REPLY": str(cap_dir / "reply.json"),
            "ADVISORY_PAYLOAD": str(cap_dir / "advisory.json"),
        }
    )
    proc = subprocess.run(
        ["bash", str(SCRIPT)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    assert "backlog=1/1" in proc.stdout
    assert "created=0" in proc.stdout
    assert "backlog cap reached" in proc.stdout
    assert "issue create" not in (cap_dir / "gh.log").read_text(encoding="utf-8")


def test_agent_failure_does_not_echo_private_reply(tmp_path: Path) -> None:
    findings = {"scan_summary": "ok", "findings": [_private_finding()]}
    proc, _, summary, _ = _run(tmp_path, findings, extra={"CLAUDE_FAIL": "1"})
    assert proc.returncode != 0
    assert "details withheld" in proc.stderr
    summary_text = summary.read_text(encoding="utf-8") if summary.exists() else ""
    for text in (proc.stdout, proc.stderr, summary_text):
        assert "Auth bypass in internal digest" not in text
        assert "Bearer comparison fails open" not in text


def test_cap_skipped_public_finding_does_not_suppress_matching_private_advisory(
    tmp_path: Path,
) -> None:
    cap_dir = tmp_path / "cap"
    bin_dir = cap_dir / "bin"
    bin_dir.mkdir(parents=True)
    _write_exec(bin_dir / "claude", CLAUDE_STUB)
    _write_exec(bin_dir / "gh", GH_STUB)
    existing = [
        {
            "number": i,
            "title": f"[idea] Pending {i}",
            "state": "OPEN",
            "labels": [{"name": "idea"}],
        }
        for i in range(1, 16)
    ]
    (cap_dir / "existing.json").write_text(json.dumps(existing), encoding="utf-8")
    (cap_dir / "advisories.json").write_text("[[]]", encoding="utf-8")
    title = "[bug] Same finding reclassified private"
    private = {**_private_finding(title), "disclosure": "private"}
    public = {**_public_finding(title), "disclosure": "public"}
    (cap_dir / "reply.json").write_text(
        json.dumps({"scan_summary": "ok", "findings": [public, private]}), encoding="utf-8"
    )
    env = os.environ.copy()
    for key in (
        "AGENT_MODE",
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
            "BACKLOG_MAX_PENDING": "15",
            "GH_LOG": str(cap_dir / "gh.log"),
            "GH_EXISTING": str(cap_dir / "existing.json"),
            "GH_ADVISORIES": str(cap_dir / "advisories.json"),
            "SECURITY_REPLY": str(cap_dir / "reply.json"),
            "ADVISORY_PAYLOAD": str(cap_dir / "advisory.json"),
        }
    )
    proc = subprocess.run(
        ["bash", str(SCRIPT)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    assert "created=0" in proc.stdout
    assert "private_advisories=1" in proc.stdout
    assert (cap_dir / "advisory.json").is_file()
    assert "issue create" not in (cap_dir / "gh.log").read_text(encoding="utf-8")


def test_high_severity_public_classification_is_forced_private(tmp_path: Path) -> None:
    finding = _public_finding("[bug] High severity supposed public")
    finding["severity"] = "high"
    finding["disclosure"] = "public"
    proc, payload, _, gh_log = _run(
        tmp_path, {"scan_summary": "ok", "findings": [finding]}
    )
    assert proc.returncode == 0, proc.stderr
    assert "created=0" in proc.stdout
    assert "private_advisories=1" in proc.stdout
    assert payload.is_file()
    assert "issue create" not in gh_log.read_text(encoding="utf-8")


def test_prompt_and_agent_config_use_prefetched_issue_dedupe_context() -> None:
    prompt = (ROOT / ".github" / "agent" / "security-prompt.md").read_text(encoding="utf-8")
    assert "prefetched dedupe" in " ".join(prompt.split())
    assert "Do not run `gh`" in prompt
    agent_run = (ROOT / ".github" / "scripts" / "agent-run.sh").read_text(encoding="utf-8")
    assert 'ALLOWED_TOOLS="Read,Grep,Glob"' in agent_run
    script = (ROOT / ".github" / "scripts" / "security-agent.sh").read_text(encoding="utf-8")
    assert "issues_context" in script
    assert "env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN" in script
