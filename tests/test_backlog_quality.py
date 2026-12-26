"""Tests for shared backlog capacity guard and finding quality validation."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / ".github" / "scripts" / "backlog_quality.py"
SCRIPTS = ROOT / ".github" / "scripts"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("backlog_quality", MODULE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _issue(number: int, labels: list[str], state: str = "OPEN") -> dict:
    return {"number": number, "state": state, "labels": [{"name": n} for n in labels]}


def test_backlog_snapshot_counts_pending_ideas_and_specs() -> None:
    bq = _load()
    issues = [
        _issue(1, ["idea"]),
        _issue(2, ["idea", "spec:ready-for-review"]),
        _issue(3, ["idea", "spec:ready-for-review", "spec:approved"]),
        _issue(4, ["idea", "spec:ready-for-review", "idea:declined"]),
        _issue(5, ["idea", "spec:ready-for-review"], state="CLOSED"),
        _issue(6, ["bug", "lane:bug"]),
    ]
    snap = bq.backlog_snapshot(issues, env={"BACKLOG_MAX_PENDING": "5"})
    assert snap["pending"] == 2
    assert snap["raw_ideas"] == 1
    assert snap["specs_waiting"] == 1
    assert snap["limit"] == 5
    assert snap["remaining"] == 3
    assert snap["full"] is False


def test_backlog_limit_uses_config_and_marks_full() -> None:
    bq = _load()
    issues = [_issue(i, ["idea"]) for i in range(15)]
    snap = bq.backlog_snapshot(issues, env={})
    assert snap["limit"] == 15
    assert snap["full"] is True
    assert snap["remaining"] == 0
    custom = bq.backlog_snapshot(issues[:2], env={"BACKLOG_MAX_PENDING": "2"})
    assert custom["full"] is True
    assert custom["remaining"] == 0


def test_validate_quality_requires_evidence_confidence_and_optional_fields() -> None:
    bq = _load()
    finding = {
        "title": "[bug] Cart total wrong",
        "goal_ids": ["G1"],
        "evidence": ["scenario-guest.json step 2"],
        "dedupe_checked": "checked open issues",
        "confidence": "high",
        "severity": "med",
    }
    assert bq.validate_quality(finding) == []
    assert any(
        "confidence" in e
        for e in bq.validate_quality({**finding, "confidence": "certain"})
    )
    assert any(
        "dedupe" in e
        for e in bq.validate_quality({**finding, "dedupe_checked": ""})
    )
    ux = {
        **finding,
        "reproduction_steps": ["Open /b/demo-bar", "Tap Add"],
        "route": "/b/demo-bar",
        "viewport": "390x844",
    }
    assert bq.validate_quality(ux, require_reproduction=True, require_route=True) == []
    assert any(
        "reproduction" in e
        for e in bq.validate_quality(
            {**ux, "reproduction_steps": []},
            require_reproduction=True,
            require_route=True,
        )
    )
    security = {**finding, "disclosure": "private"}
    assert bq.validate_quality(security, require_disclosure=True) == []
    assert any(
        "disclosure" in e
        for e in bq.validate_quality(
            {**security, "disclosure": "maybe"}, require_disclosure=True
        )
    )


def test_generators_use_backlog_guard_and_security_uses_private_advisories() -> None:
    for name in ("idea-scout.sh", "ux-sim.sh", "user-sim.sh", "security-agent.sh"):
        text = (SCRIPTS / name).read_text(encoding="utf-8")
        assert "backlog_quality" in text, f"{name} must use the shared backlog guard"
        assert "remaining" in text and "backlog" in text.lower(), name
    ux = (SCRIPTS / "ux-sim.sh").read_text(encoding="utf-8")
    for field in ("reproduction_steps", "confidence", "viewport", "route", "dedupe_checked"):
        assert field in ux
    for prompt in ("ux-critic-prompt.md", "prod-critic-prompt.md", "user-sim-prompt.md"):
        text = (ROOT / ".github" / "agent" / prompt).read_text(encoding="utf-8")
        assert "confidence" in text, prompt
    security = (SCRIPTS / "security-agent.sh").read_text(encoding="utf-8")
    assert "security-advisories" in security
    assert "disclosure" in security
    workflow = (ROOT / ".github" / "workflows" / "security-audit.yml").read_text(
        encoding="utf-8"
    )
    assert "security-events: write" in workflow
