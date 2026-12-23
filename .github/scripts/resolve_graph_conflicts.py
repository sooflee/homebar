#!/usr/bin/env python3
"""Deterministically resolve a merge conflict in docs/kb/graph.json (issue #154).

Reads the unmerged git index stages (base=:1, ours=:2, theirs=:3), unions ``nodes`` by
``id`` and ``edges`` by ``(from, to, rel)``, writes the resolved file, stages it, and exits
0. Malformed JSON, unsupported shapes, or the same node id with differing content fail
closed with exit 2 and leave the working file untouched (conflict-repair then falls back to
the agent). Run from the repo root.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
from typing import Any

GRAPH_PATH = "docs/kb/graph.json"
_STAGE_NAMES = {1: "base", 2: "ours", 3: "theirs"}


class ResolveError(Exception):
    pass


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, encoding="utf-8", check=False
    )


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _parse_graph(text: str, label: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ResolveError(f"{label} stage is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ResolveError(f"{label} stage must be a JSON object")
    if not isinstance(data.get("nodes"), list) or not isinstance(data.get("edges"), list):
        raise ResolveError(f"{label} stage must contain list fields 'nodes' and 'edges'")
    return data


def _node_entries(graph: dict[str, Any], label: str) -> dict[str, tuple[str, dict]]:
    entries: dict[str, tuple[str, dict]] = {}
    for index, node in enumerate(graph["nodes"]):
        if not isinstance(node, dict):
            raise ResolveError(f"{label} node[{index}] is not an object")
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id:
            raise ResolveError(f"{label} node[{index}] must have a non-empty string id")
        canon = _canonical(node)
        if node_id in entries and entries[node_id][0] != canon:
            raise ResolveError(f"{label} has duplicate node id {node_id!r} with differing content")
        entries.setdefault(node_id, (canon, node))
    return entries


def _edge_key(edge: Any, label: str, index: int) -> tuple[str, str, str]:
    if not isinstance(edge, dict):
        raise ResolveError(f"{label} edge[{index}] is not an object")
    key = (edge.get("from"), edge.get("to"), edge.get("rel"))
    if not all(isinstance(part, str) and part for part in key):
        raise ResolveError(f"{label} edge[{index}] needs string 'from', 'to', and 'rel'")
    return key  # type: ignore[return-value]


def _edge_entries(
    graph: dict[str, Any], label: str
) -> dict[tuple[str, str, str], tuple[str, dict]]:
    entries: dict[tuple[str, str, str], tuple[str, dict]] = {}
    for index, edge in enumerate(graph["edges"]):
        key = _edge_key(edge, label, index)
        canon = _canonical(edge)
        if key in entries and entries[key][0] != canon:
            raise ResolveError(f"{label} has duplicate edge {key!r} with differing content")
        entries.setdefault(key, (canon, edge))
    return entries


def _three_way_merge(
    kind: str,
    base: dict[Any, tuple[str, dict]],
    ours: dict[Any, tuple[str, dict]],
    theirs: dict[Any, tuple[str, dict]],
) -> list[dict]:
    new_keys = sorted((set(ours) | set(theirs)) - set(base))
    merged: dict[Any, tuple[str, dict]] = {}
    for key in (*base, *new_keys):
        b, o, t = base.get(key), ours.get(key), theirs.get(key)
        if o == t:
            chosen = o
        elif o == b:
            chosen = t
        elif t == b:
            chosen = o
        else:
            raise ResolveError(f"{kind} {key!r} differs between ours and theirs")
        if chosen is not None:
            merged[key] = chosen
    return [merged[key][1] for key in (*base, *new_keys) if key in merged]


def _merge_top_level(
    base: dict[str, Any] | None,
    ours: dict[str, Any] | None,
    theirs: dict[str, Any] | None,
) -> dict[str, Any]:
    base_dict = base or {}
    sides = [side for side in (ours, theirs) if side is not None]
    keys: list[str] = []
    for source in (base_dict, *sides):
        for key in source:
            if key not in ("nodes", "edges") and key not in keys:
                keys.append(key)

    merged: dict[str, Any] = {}
    for key in keys:
        values = [side[key] for side in sides if key in side]
        if not values:
            continue
        if all(_canonical(value) == _canonical(values[0]) for value in values):
            merged[key] = values[0]
        elif key in base_dict:
            changed = [v for v in values if _canonical(v) != _canonical(base_dict[key])]
            if len(changed) == 1:
                merged[key] = changed[0]
            elif key == "updated":
                merged[key] = max(changed, key=str)
            else:
                raise ResolveError(f"conflicting values for top-level field {key!r}")
        elif key == "updated":
            merged[key] = max(values, key=str)
        else:
            raise ResolveError(f"conflicting values for top-level field {key!r}")
    return merged


def merge_graphs(
    base: dict[str, Any] | None,
    ours: dict[str, Any] | None,
    theirs: dict[str, Any] | None,
) -> dict[str, Any]:
    def nodes(graph: dict[str, Any] | None, label: str) -> dict[Any, tuple[str, dict]]:
        return _node_entries(graph, label) if graph is not None else {}

    def edges(graph: dict[str, Any] | None, label: str) -> dict[Any, tuple[str, dict]]:
        return _edge_entries(graph, label) if graph is not None else {}

    result = _merge_top_level(base, ours, theirs)
    result["nodes"] = _three_way_merge(
        "node", nodes(base, "base"), nodes(ours, "ours"), nodes(theirs, "theirs")
    )
    result["edges"] = _three_way_merge(
        "edge", edges(base, "base"), edges(ours, "ours"), edges(theirs, "theirs")
    )
    return result


def _unmerged_stages(path: str) -> dict[int, str]:
    result = _git("ls-files", "-u", "--", path)
    if result.returncode != 0:
        raise ResolveError(f"git ls-files -u failed: {result.stderr.strip()}")
    stages: dict[int, str] = {}
    for line in result.stdout.splitlines():
        meta, _, entry_path = line.partition("\t")
        if entry_path != path:
            continue
        parts = meta.split()
        if len(parts) >= 3 and parts[2] in {"1", "2", "3"}:
            stages[int(parts[2])] = parts[1]
    return stages


def _read_stage(stage: int, path: str) -> str:
    result = _git("show", f":{stage}:{path}")
    if result.returncode != 0:
        raise ResolveError(
            f"could not read stage {stage} of {path}: {result.stderr.strip()}"
        )
    return result.stdout


def _write_atomic(path: str, text: str) -> None:
    directory = os.path.dirname(path) or "."
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        mode = 0o644
    fd, tmp_path = tempfile.mkstemp(prefix=".graph.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise


def main() -> int:
    try:
        inside = _git("rev-parse", "--is-inside-work-tree")
        if inside.returncode != 0:
            raise ResolveError("must be run inside a git work tree")
        stages = _unmerged_stages(GRAPH_PATH)
        if not stages:
            raise ResolveError(f"{GRAPH_PATH} has no merge conflict in the git index")

        parsed: dict[int, dict[str, Any]] = {}
        for stage in (1, 2, 3):
            if stage in stages:
                parsed[stage] = _parse_graph(_read_stage(stage, GRAPH_PATH), _STAGE_NAMES[stage])

        base, ours, theirs = parsed.get(1), parsed.get(2), parsed.get(3)
        if base is not None and (ours is None or theirs is None):
            raise ResolveError(
                f"one side deleted {GRAPH_PATH}; cannot resolve deterministically"
            )
        if base is None and ours is None and theirs is None:
            raise ResolveError(f"no base/ours/theirs content for {GRAPH_PATH}")

        merged = merge_graphs(base, ours, theirs)
        text = json.dumps(merged, indent=2, ensure_ascii=False) + "\n"
        _write_atomic(GRAPH_PATH, text)
        added = _git("add", "--", GRAPH_PATH)
        if added.returncode != 0:
            raise ResolveError(f"git add {GRAPH_PATH} failed: {added.stderr.strip()}")
    except (ResolveError, OSError, UnicodeError) as exc:
        print(f"resolve_graph_conflicts: {exc}", file=sys.stderr)
        return 2

    print(f"resolved {GRAPH_PATH}: {len(merged['nodes'])} nodes, {len(merged['edges'])} edges")
    return 0


if __name__ == "__main__":
    sys.exit(main())
