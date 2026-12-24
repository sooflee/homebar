"""Tests for batched human-approved production deploys (deploy_gate.py + workflows)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "deploy_gate.py"
WORKFLOWS = ROOT / ".github" / "workflows"
SHA = "a" * 40
OTHER = "b" * 40


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("deploy_gate", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_decide_candidate_waits_for_threshold_at_natural_stop_and_max() -> None:
    dg = _load()
    assert dg.decide_candidate(0, 10, 15, True)[0] is False
    assert dg.decide_candidate(5, 10, 15, True)[0] is False
    # Threshold reached while PRs/builds are still active: wait for a natural stopping point.
    should, reason = dg.decide_candidate(10, 10, 15, False)
    assert should is False and "natural stopping point" in reason
    assert dg.decide_candidate(10, 10, 15, True)[0] is True
    # Max pending forces a deploy even if the pipeline never idles.
    assert dg.decide_candidate(15, 10, 15, False)[0] is True


def test_candidate_body_and_target_sha_round_trip() -> None:
    dg = _load()
    body = dg.render_candidate_body(
        SHA,
        "prev123",
        10,
        [{"sha": "abcdef0", "message": "Implement #1: thing (#1)"}],
        10,
        15,
        "https://example.test/run",
    )
    assert dg.parse_target_sha(body) == SHA
    assert "deploy:approved" in body
    assert "abcdef0" in body
    assert "Implement #1: thing (#1)" in body
    assert "prev123" in body
    assert dg.parse_target_sha("no marker") == ""


def test_validate_approval_issue_requires_trusted_open_ready_issue_on_main() -> None:
    dg = _load()
    issue = {
        "number": 7,
        "state": "OPEN",
        "author": {"login": "github-actions[bot]"},
        "labels": [{"name": "deploy:ready"}, {"name": "deploy:approved"}],
        "body": dg.render_candidate_body(SHA, "prev123", 10, [], 10, 15, "run"),
    }
    # Monkeypatch gh so compare reports main is ahead of the approved SHA.
    original_gh = dg.gh
    dg.gh = lambda *args, check=True: "ahead\n" if "compare" in " ".join(args) else ""
    try:
        sha, reason = dg.validate_approval_issue(issue, "o/r", lambda repo, ref: SHA)
        assert sha == SHA and reason == "approved candidate"

        for mutate, expected in [
            ({"state": "CLOSED"}, "not open"),
            ({"author": {"login": "outsider"}}, "untrusted"),
            ({"labels": [{"name": "deploy:approved"}]}, "deploy:ready"),
            ({"body": "no marker"}, "target SHA"),
        ]:
            bad = {**issue, **mutate}
            got, why = dg.validate_approval_issue(bad, "o/r", lambda repo, ref: SHA)
            assert got is None and expected in why

        dg.gh = lambda *args, check=True: "diverged\n" if "compare" in " ".join(args) else ""
        got, why = dg.validate_approval_issue(issue, "o/r", lambda repo, ref: SHA)
        assert got is None and "not on main" in why
    finally:
        dg.gh = original_gh


def test_workflows_wire_candidate_approval_and_batched_smoke() -> None:
    candidate = (WORKFLOWS / "deploy-candidate.yml").read_text(encoding="utf-8")
    assert "deploy_gate.py --mode candidate" in candidate
    assert "deploy:approved" in candidate
    assert "deploy.yml" not in candidate  # candidate never deploys directly

    deploy = (WORKFLOWS / "deploy.yml").read_text(encoding="utf-8")
    assert "deploy:approved" in deploy
    assert "deploy_gate.py --mode approval" in deploy
    assert "deploy_gate.py --mode manual" in deploy
    assert "ref: ${{ needs.gate.outputs.target_sha }}" in deploy
    assert "RELEASE:${TARGET_SHA:0:7}" in deploy
    assert "name: deploy-release" in deploy
    assert "gh issue close" in deploy
    assert "workflow_dispatch:" in deploy
    assert "push:" not in deploy.split("jobs:")[1]

    smoke = (WORKFLOWS / "live-smoke.yml").read_text(encoding="utf-8")
    assert "workflow_run.conclusion == 'success'" in smoke
    assert "deploy-release" in smoke
    assert "DEPLOYED_SHA" in smoke
    assert "commits/main" not in smoke
