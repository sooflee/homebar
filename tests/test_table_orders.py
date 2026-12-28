"""Opentap restaurant pivot docs and knowledge-graph guards (issue #356)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRD = ROOT / "docs" / "PRD.md"
OVERVIEW = ROOT / "docs" / "kb" / "product" / "overview.md"
GLOSSARY = ROOT / "docs" / "kb" / "product" / "glossary.md"
DATA_MODEL = ROOT / "docs" / "kb" / "architecture" / "data-model.md"
GRAPH = ROOT / "docs" / "kb" / "graph.json"
DOCS = (PRD, OVERVIEW, GLOSSARY, DATA_MODEL)
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")


def test_restaurant_table_ordering_docs_and_links() -> None:
    texts = {path: path.read_text(encoding="utf-8") for path in DOCS}
    for path in (PRD, OVERVIEW, DATA_MODEL):
        assert "Opentap" in texts[path], f"{path} should describe Opentap"
    for path, text in texts.items():
        assert "restaurant" in text.lower(), f"{path} should describe restaurant ordering"

    prd = texts[PRD].lower()
    assert "planned" in prd and "phase 3" in prd and "table qr" in prd
    assert "not yet shipped" in prd
    for token in ("`bars`", "`drinks`", "/b/{slug}"):
        assert token in texts[PRD], f"PRD missing compatibility token {token}"
    assert "oldest first" in prd

    overview = texts[OVERVIEW].lower()
    assert "planned" in overview and "not yet shipped" in overview
    assert "phase 3" in overview and "table qr" in overview

    data_model = texts[DATA_MODEL].lower()
    assert "planned phase 3" in data_model and "not yet migrated" in data_model

    glossary = texts[GLOSSARY].lower()
    assert "planned phase 3" in glossary and "**table**" in glossary

    for path, text in texts.items():
        body = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
        for raw in LINK_RE.findall(body):
            target = raw.strip().strip("<>").split()[0]
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            link_path = target.split("#", 1)[0]
            if link_path:
                assert (path.parent / link_path).resolve().exists(), (
                    f"{path.relative_to(ROOT)} links to missing {target!r}"
                )


def test_knowledge_graph_tracks_restaurant_phase3_issues_and_capability() -> None:
    graph = json.loads(GRAPH.read_text(encoding="utf-8"))
    nodes = {node["id"]: node for node in graph["nodes"]}
    edges = {(edge["from"], edge["to"], edge["rel"]) for edge in graph["edges"]}

    cap = nodes["cap:restaurant-table-ordering"]
    assert cap["type"] == "capability" and cap["status"] == "in_progress"
    assert "restaurant" in cap["label"].lower() and "table" in cap["label"].lower()
    assert {"docs/PRD.md", "tests/test_table_orders.py"} <= set(cap["paths"])
    for issue in range(347, 357):
        node = nodes[f"issue:{issue}"]
        assert node["url"] == f"https://github.com/sooflee/opentap/issues/{issue}"
        assert node["label"]
    for edge in (
        ("goal:party-ready-ordering", "cap:restaurant-table-ordering", "requires"),
        ("goal:staff-operations", "cap:restaurant-table-ordering", "requires"),
        ("goal:host-control", "cap:restaurant-table-ordering", "requires"),
        ("constraint:bar-isolation", "cap:restaurant-table-ordering", "constrains"),
        ("constraint:no-live-payments", "cap:restaurant-table-ordering", "constrains"),
        ("cap:restaurant-table-ordering", "issue:347", "tracked_by"),
        ("cap:restaurant-table-ordering", "issue:356", "tracked_by"),
        ("issue:356", "goal:payments-ready", "serves"),
        ("issue:356", "goal:quality-operability", "serves"),
    ):
        assert edge in edges, f"missing graph edge {edge}"
    # A child slice must not depend_on its parent epic: the scheduler treats depends_on
    # as a hard closure gate, so that edge would hold #356 until #347 closes.
    assert ("issue:356", "issue:347", "depends_on") not in edges
    result = subprocess.run(
        [sys.executable, "scripts/check_graph.py"], cwd=ROOT,
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Graph check OK" in result.stdout
