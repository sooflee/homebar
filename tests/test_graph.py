from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
PRODUCT_DOCS = (
    ROOT / "docs" / "PRD.md",
    ROOT / "docs" / "kb" / "product" / "overview.md",
    ROOT / "docs" / "kb" / "product" / "glossary.md",
    ROOT / "docs" / "kb" / "architecture" / "data-model.md",
)
STALE_DOCS = PRODUCT_DOCS + (
    ROOT / "docs" / "kb" / "README.md",
    ROOT / "docs" / "kb" / "architecture" / "system-overview.md",
    ROOT / "docs" / "kb" / "architecture" / "auth-model.md",
    ROOT / "docs" / "kb" / "operations" / "phase3-payments-readiness.md",
)
STALE_RE = re.compile(
    r"Remaining slices.*#283|guest checkout API remains #283|later slice|still pending in #339"
    r"|admin payment UI remains|remaining #283|\(later\) pay|payment-review UI is under issue #339"
    r"|live mode blocked by #283|— \*\*open\*\*"
)


def _local_links(path: Path) -> list[str]:
    links = []
    for match in LINK_RE.finditer(path.read_text(encoding="utf-8")):
        raw = match.group(1).strip().split()[0].strip("<>")
        target = raw.split("#", 1)[0]
        if target and not raw.startswith(("http://", "https://", "mailto:", "#")):
            links.append(target)
    return links


def test_knowledge_graph_is_valid() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/check_graph.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Graph check OK" in result.stdout


def test_product_docs_links_resolve_and_restaurant_phase3_copy_is_current() -> None:
    for doc in PRODUCT_DOCS:
        for target in _local_links(doc):
            assert (doc.parent / target).exists(), (
                f"{doc.relative_to(ROOT)}: broken local link {target!r}"
            )
    prd = PRODUCT_DOCS[0].read_text(encoding="utf-8")
    overview = PRODUCT_DOCS[1].read_text(encoding="utf-8")
    glossary = PRODUCT_DOCS[2].read_text(encoding="utf-8")
    data_model = PRODUCT_DOCS[3].read_text(encoding="utf-8")
    for text in (prd, overview):
        lower = text.lower()
        assert "opentap" in lower and "restaurant-first" in lower
        assert "compatibility" in lower and "bar_id" in text
        assert "/t/{qr_token}" in text and "payments_enabled = 0" in text
        assert "not_required" in text and "acceptance" in lower and "comp/void" in lower
    assert "Phase 3 scope/non-goals" in prd
    assert "Table-scoped orders share" in data_model
    assert "Restaurant-first compatibility" in data_model
    assert "bar_id" in glossary and "Table QR token" in glossary
    for doc in STALE_DOCS:
        assert not STALE_RE.search(doc.read_text(encoding="utf-8")), (
            f"{doc.relative_to(ROOT)}: stale Phase 3 claim still present"
        )


def test_graph_tracks_table_order_compatibility_docs() -> None:
    graph = json.loads((ROOT / "docs" / "kb" / "graph.json").read_text(encoding="utf-8"))
    nodes = {node["id"]: node for node in graph["nodes"]}
    edges = {(edge["from"], edge["to"], edge["rel"]) for edge in graph["edges"]}
    capability = nodes["cap:table-order-compatibility"]
    assert capability["type"] == "capability" and capability["status"] == "done"
    assert capability["label"]
    for path in capability["paths"]:
        assert (ROOT / path).exists(), f"missing capability path: {path}"
    expected = {
        ("cap:table-order-compatibility", "issue:356", "tracked_by"),
        ("cap:table-qr-ordering", "issue:356", "tracked_by"),
        ("goal:restaurant-table-ordering", "cap:table-order-compatibility", "requires"),
        ("issue:356", "goal:payments-ready", "serves"),
        ("issue:356", "goal:staff-operations", "serves"),
        ("issue:356", "goal:quality-operability", "serves"),
        ("constraint:bar-isolation", "cap:table-order-compatibility", "constrains"),
        ("constraint:no-live-payments", "cap:table-order-compatibility", "constrains"),
        ("cap:table-order-compatibility", "comp:docs", "implemented_in"),
    }
    assert expected <= edges
