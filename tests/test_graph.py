from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
PRODUCT_DOCS = (ROOT / "docs/PRD.md", ROOT / "docs/kb/product/overview.md",
    ROOT / "docs/kb/product/glossary.md", ROOT / "docs/kb/architecture/data-model.md")
STALE_DOCS = PRODUCT_DOCS + (ROOT / "docs/kb/README.md",
    ROOT / "docs/kb/architecture/system-overview.md",
    ROOT / "docs/kb/architecture/auth-model.md",
    ROOT / "docs/kb/operations/phase3-payments-readiness.md")
STALE_RE = re.compile(r"Remaining slices.*#283|guest checkout API remains #283|later slice"
    r"|still pending in #339|admin payment UI remains|remaining #283|\(later\) pay"
    r"|payment-review UI is under issue #339|live mode blocked by #283|— \*\*open\*\*")

def test_knowledge_graph_is_valid() -> None:
    result = subprocess.run([sys.executable, "scripts/check_graph.py"], cwd=ROOT,
        capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert "Graph check OK" in result.stdout
def test_product_docs_links_and_phase3_claims_are_current() -> None:
    for doc in STALE_DOCS:
        assert not STALE_RE.search(doc.read_text(encoding="utf-8")), (
            f"{doc.relative_to(ROOT)}: stale Phase 3 claim still present")
    for doc in PRODUCT_DOCS:
        for match in LINK_RE.finditer(doc.read_text(encoding="utf-8")):
            raw = match.group(1).strip().split()[0].strip("<>")
            target = raw.split("#", 1)[0]
            if target and not raw.startswith(("http://", "https://", "mailto:", "#")):
                assert (doc.parent / target).exists(), (
                    f"{doc.relative_to(ROOT)}: broken local link {target!r}")
    prd = PRODUCT_DOCS[0].read_text(encoding="utf-8").replace("\n", " ")
    overview = PRODUCT_DOCS[1].read_text(encoding="utf-8").replace("\n", " ")
    assert "/t/{qr_token}" in prd and "Table-scoped orders follow" in prd
    assert "implemented, gated off" in prd and "All Phase 3 payment slices are shipped" in prd
    assert "All Phase 3 payment slices are shipped" in overview
    assert "Table-scoped orders share" in PRODUCT_DOCS[3].read_text(encoding="utf-8")
def test_graph_tracks_table_order_compatibility_docs() -> None:
    graph = json.loads((ROOT / "docs/kb/graph.json").read_text(encoding="utf-8"))
    nodes = {node["id"]: node for node in graph["nodes"]}
    edges = {(edge["from"], edge["to"], edge["rel"]) for edge in graph["edges"]}
    cap = nodes["cap:table-order-compatibility"]
    assert cap["type"] == "capability" and cap["status"] == "done"
    for path in cap["paths"]:
        assert (ROOT / path).exists(), f"missing capability path: {path}"
    expected = {("cap:table-order-compatibility", "issue:356", "tracked_by"),
        ("cap:table-qr-ordering", "issue:356", "tracked_by"),
        ("goal:restaurant-table-ordering", "cap:table-order-compatibility", "requires"),
        ("issue:356", "goal:payments-ready", "serves")}
    assert expected <= edges
