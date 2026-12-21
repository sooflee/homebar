"""Validate docs/kb/graph.json (the Homebar knowledge graph).

Checks (offline, fast):
- JSON structure, unique node ids of the form ``type:slug``, allowed node types;
- required fields per node type (goal_id + doc for goals, url for issues, doc for decisions);
- every ``doc`` path exists in the repo;
- goal nodes match a ``### <GOAL_ID>`` heading in docs/GOALS.md;
- every edge endpoint exists and uses an allowed relation.

Run: uv run python scripts/check_graph.py  (also part of `make check` and CI)
Exit code 0 = OK, 1 = validation errors printed to stderr.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GRAPH_PATH = ROOT / "docs" / "kb" / "graph.json"
GOALS_PATH = ROOT / "docs" / "GOALS.md"

ALLOWED_TYPES = {"goal", "capability", "issue", "component", "decision", "constraint"}
PREFIX_BY_TYPE = {
    "goal": "goal",
    "capability": "cap",
    "issue": "issue",
    "component": "comp",
    "decision": "decision",
    "constraint": "constraint",
}
ALLOWED_RELS = {
    "requires",
    "tracked_by",
    "implemented_in",
    "serves",
    "documents",
    "constrains",
    "affects",
    "limits",
    "supports",
    "depends_on",
}
ID_RE = re.compile(r"^[a-z]+:[a-z0-9][a-z0-9-]*$")
ISSUE_URL_RE = re.compile(r"^https://github\.com/sooflee/homebar/issues/\d+$")


def validate(graph: dict, goals_text: str, root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    if not isinstance(graph, dict):
        return ["graph.json must be a JSON object with 'nodes' and 'edges'"]

    nodes = graph.get("nodes")
    edges = graph.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return ["graph.json must contain list fields 'nodes' and 'edges'"]

    ids: set[str] = set()
    for i, node in enumerate(nodes):
        if not isinstance(node, dict):
            errors.append(f"node[{i}] is not an object")
            continue
        node_id = node.get("id", "")
        if not isinstance(node_id, str) or not ID_RE.match(node_id):
            errors.append(f"node[{i}] has invalid id {node_id!r} (expected 'type:slug')")
            continue
        if node_id in ids:
            errors.append(f"duplicate node id: {node_id}")
        ids.add(node_id)

        node_type = node.get("type")
        if node_type not in ALLOWED_TYPES:
            errors.append(f"{node_id}: unknown type {node_type!r}")
            continue
        expected_prefix = PREFIX_BY_TYPE[node_type]
        if node_id.split(":", 1)[0] != expected_prefix:
            errors.append(
                f"{node_id}: id prefix must be '{expected_prefix}:' for type {node_type!r}"
            )
        if not node.get("label"):
            errors.append(f"{node_id}: missing label")

        doc = node.get("doc")
        if doc is not None and (not isinstance(doc, str) or not (root / doc).is_file()):
            errors.append(f"{node_id}: doc path does not exist: {doc!r}")

        if node_type == "goal":
            goal_id = node.get("goal_id")
            if not goal_id:
                errors.append(f"{node_id}: goal nodes need goal_id (e.g. 'G1')")
            elif not re.search(rf"^###\s+{re.escape(goal_id)}\b", goals_text, re.MULTILINE):
                errors.append(
                    f"{node_id}: goal_id {goal_id} has no '### {goal_id}' heading in GOALS.md"
                )
            if not doc:
                errors.append(f"{node_id}: goal nodes need doc: docs/GOALS.md")
        elif node_type == "issue":
            url = node.get("url")
            if not isinstance(url, str) or not ISSUE_URL_RE.match(url):
                errors.append(f"{node_id}: issue nodes need a valid GitHub issue url")
        elif node_type == "decision":
            if not doc:
                errors.append(f"{node_id}: decision nodes need a doc path")
        elif node_type == "capability":
            paths = node.get("paths", [])
            if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
                errors.append(f"{node_id}: paths must be a list of strings")

    deps: dict[str, set[str]] = {}
    for i, edge in enumerate(edges):
        if not isinstance(edge, dict):
            errors.append(f"edge[{i}] is not an object")
            continue
        src, dst, rel = edge.get("from"), edge.get("to"), edge.get("rel")
        if src not in ids:
            errors.append(f"edge[{i}]: unknown 'from' node {src!r}")
        if dst not in ids:
            errors.append(f"edge[{i}]: unknown 'to' node {dst!r}")
        if rel not in ALLOWED_RELS:
            errors.append(f"edge[{i}]: unknown rel {rel!r}")
        if rel == "depends_on":
            if not (str(src).startswith("issue:") and str(dst).startswith("issue:")):
                errors.append(f"edge[{i}]: depends_on must connect issue -> issue")
            deps.setdefault(str(src), set()).add(str(dst))

    # depends_on must be acyclic (a ring would deadlock the scheduler forever).
    state: dict[str, int] = {}

    def visit(node: str, trail: list[str]) -> None:
        if state.get(node) == 2:
            return
        if state.get(node) == 1:
            cycle = " -> ".join(trail + [node])
            errors.append(f"depends_on cycle: {cycle}")
            return
        state[node] = 1
        for nxt in sorted(deps.get(node, set())):
            visit(nxt, trail + [node])
        state[node] = 2

    for node_id in sorted(deps):
        visit(node_id, [])

    return errors


def main() -> int:
    graph = json.loads(GRAPH_PATH.read_text(encoding="utf-8"))
    goals_text = GOALS_PATH.read_text(encoding="utf-8")
    errors = validate(graph, goals_text)
    if errors:
        print(f"Graph check FAILED with {len(errors)} error(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    counts = Counter(node["type"] for node in graph["nodes"])
    plural = {"capability": "capabilities", "component": "components"}
    summary = ", ".join(
        f"{count} {plural.get(kind, kind + 's') if count != 1 else kind}"
        for kind, count in sorted(counts.items())
    )
    print(f"Graph check OK: {len(graph['nodes'])} nodes ({summary}), {len(graph['edges'])} edges")
    return 0


if __name__ == "__main__":
    sys.exit(main())
