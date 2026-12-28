"""Docs/graph guards for the Phase 3 payments readiness runbook (issue #288)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNBOOK = ROOT / "docs" / "kb" / "operations" / "phase3-payments-readiness.md"
README = ROOT / "docs" / "kb" / "README.md"
GRAPH = ROOT / "docs" / "kb" / "graph.json"

DEPENDENCIES = {
    280: "design ADR",
    281: "payments table",
    282: "provider config",
    283: "guest checkout",
    284: "guest pay",
    285: "webhook",
    286: "comp/void",
    287: "payment e2e",
}


def _runbook_text() -> str:
    assert RUNBOOK.is_file(), "docs/kb/operations/phase3-payments-readiness.md must exist"
    return RUNBOOK.read_text(encoding="utf-8")


def test_runbook_exists_and_covers_all_go_live_gates() -> None:
    text = _runbook_text()
    for heading in (
        "# Phase 3 payments — production readiness and exit review",
        "## Status",
        "## Dependency gate",
        "## Go-live gates",
        "## Evidence comment template",
        "## Rollback / kill switch",
        "## Out of scope / never",
    ):
        assert heading in text, f"missing heading: {heading}"

    # Every dependency issue is listed with its role.
    for issue, role in DEPENDENCIES.items():
        assert f"#{issue}" in text, f"missing dependency #{issue}"
        assert role.lower() in text.lower(), f"missing role {role!r} for #{issue}"

    # Every #288 done-when gate has concrete coverage.
    for phrase in (
        "docs/kb/decisions/",
        "Accepted",
        "make db-migrate-remote",
        "test mode",
        "webhook",
        "signature",
        "replay/idempotency",
        "payments_enabled = 0",
        "frontend/e2e/golden-path.spec.ts",
        "frontend/e2e/accessibility.spec.ts",
        "make check",
        ".github/workflows/security.yml",
        "Bandit",
        "npm audit",
        "make graph-check",
        "exit review",
    ):
        assert phrase in text, f"missing go-live gate coverage: {phrase!r}"


def test_runbook_is_indexed_and_referenced_paths_exist() -> None:
    readme = README.read_text(encoding="utf-8")
    assert "operations/phase3-payments-readiness.md" in readme
    assert "#288" in readme
    assert "G5/G7" in readme

    text = _runbook_text()
    cited = (
        "docs/kb/decisions/",
        "docs/GOALS.md",
        "docs/kb/graph.json",
        "frontend/e2e/golden-path.spec.ts",
        "frontend/e2e/accessibility.spec.ts",
        ".github/workflows/security.yml",
    )
    for path in cited:
        assert path in text, f"runbook should cite {path}"
        assert (ROOT / path).exists(), f"cited path does not exist: {path}"


def test_runbook_keeps_payments_off_and_requires_human_approval() -> None:
    text = _runbook_text()
    lower = text.lower()
    assert "payments_enabled = 0" in text
    assert "payment_status = 'not_required'" in text
    assert "no real money" in lower or "no real charges" in lower
    assert "human" in lower and "approv" in lower
    assert "never" in lower and "secret" in lower
    assert "agents never" in lower
    assert "live mode" in lower


def test_graph_tracks_phase3_issue_dependencies_and_goals() -> None:
    graph = json.loads(GRAPH.read_text(encoding="utf-8"))
    nodes = {node["id"]: node for node in graph["nodes"]}
    edges = {(edge["from"], edge["to"], edge["rel"]) for edge in graph["edges"]}

    main = nodes["issue:288"]
    assert main["label"] == "Phase 3 production readiness and exit review (guest payments)"
    assert main["status"] == "in_progress"
    assert main["url"] == "https://github.com/sooflee/homebar/issues/288"
    assert main["doc"] == "docs/kb/operations/phase3-payments-readiness.md"

    for issue in range(280, 288):
        node = nodes[f"issue:{issue}"]
        assert node["status"] == ("done" if issue == 280 else "open")
        assert node["url"] == f"https://github.com/sooflee/homebar/issues/{issue}"
        assert node["label"]
        assert ("issue:288", f"issue:{issue}", "depends_on") in edges

    assert ("issue:288", "goal:payments-ready", "serves") in edges
    assert ("issue:288", "goal:quality-operability", "serves") in edges
    assert ("cap:stripe-payments", "issue:288", "tracked_by") in edges

    result = subprocess.run(
        [sys.executable, "scripts/check_graph.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Graph check OK" in result.stdout
