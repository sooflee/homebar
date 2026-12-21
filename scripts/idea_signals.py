"""Systematic idea signals for the Idea Scout (read-only).

Collects deterministic, evidence-backed signals that are appended to the Idea Scout prompt:
- goal/capability gap audit from ``docs/kb/graph.json`` (backlog/in-progress capabilities
  with no open ``tracked_by`` issue);
- out-of-scope bullets harvested from recently closed issue specs and merged PR bodies;
- TODO/FIXME/HACK ledger in source;
- recent failed workflow runs (when ``gh`` is available).

Usage:
    python3 scripts/idea_signals.py [--root DIR] [--repo OWNER/NAME] [--no-github]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SELF_PATH = Path(__file__).resolve()
TODO_RE = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b")
BULLET_RE = re.compile(r"^\s*[-*]\s+(.*\S)\s*$")
SCAN_DIRS = ("src", "frontend/src", "scripts", ".github/scripts")
SCAN_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".mjs", ".sh", ".css", ".sql"}


def _is_out_of_scope_header(line: str) -> bool:
    cleaned = line.strip().lstrip("#").strip().strip("*").strip()
    return cleaned.lower() in {"out of scope", "out of scope:"}


def extract_out_of_scope(text: str) -> list[str]:
    """Return the bullet items under an 'Out of scope' heading, deduped in order."""
    if not text:
        return []
    items: list[str] = []
    in_section = False
    for line in text.splitlines():
        if not in_section:
            if _is_out_of_scope_header(line):
                in_section = True
            continue
        if not line.strip():
            if items:
                break
            continue
        match = BULLET_RE.match(line)
        if match:
            item = match.group(1).strip()
            if item and item.lower() not in {"—", "-", "n/a", "none"}:
                items.append(item)
            continue
        if line.startswith((" ", "\t")) and items:
            items[-1] = f"{items[-1]} {line.strip()}"
            continue
        break
    return list(dict.fromkeys(items))


def capability_gaps(graph: dict[str, Any]) -> list[dict[str, Any]]:
    """Backlog/in-progress capabilities with no open tracked_by issue in the graph."""
    nodes = {
        str(node["id"]): node
        for node in graph.get("nodes", [])
        if isinstance(node, dict) and node.get("id")
    }
    tracked: dict[str, list[str]] = {}
    for edge in graph.get("edges", []):
        if not isinstance(edge, dict) or edge.get("rel") != "tracked_by":
            continue
        tracked.setdefault(str(edge.get("from")), []).append(str(edge.get("to")))
    gaps: list[dict[str, Any]] = []
    for node_id, node in nodes.items():
        if node.get("type") != "capability":
            continue
        status = str(node.get("status", ""))
        if status not in {"backlog", "in_progress"}:
            continue
        issues = [issue_id for issue_id in tracked.get(node_id, []) if issue_id in nodes]
        open_issues = [issue_id for issue_id in issues if nodes[issue_id].get("status") != "done"]
        if not open_issues:
            gaps.append(
                {
                    "id": node_id,
                    "label": str(node.get("label", "")),
                    "status": status,
                    "tracked": [
                        f"{issue_id} ({nodes[issue_id].get('status', '?')})"
                        for issue_id in issues
                    ],
                }
            )
    return gaps


def todo_ledger(root: Path, limit: int = 25) -> list[str]:
    """Return up to ``limit`` TODO/FIXME/HACK/XXX hits in scanned source files."""
    hits: list[str] = []
    for rel in SCAN_DIRS:
        base = root / rel
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in SCAN_SUFFIXES:
                continue
            if "node_modules" in path.parts or "dist" in path.parts:
                continue
            if path.resolve() == SELF_PATH:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if TODO_RE.search(line):
                    relpath = path.relative_to(root).as_posix()
                    hits.append(f"{relpath}:{lineno}: {line.strip()[:160]}")
                    if len(hits) >= limit:
                        return hits
    return hits


def _gh_json(args: list[str], timeout: int = 25) -> Any | None:
    try:
        proc = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout or "null")
    except json.JSONDecodeError:
        return None


def harvest_out_of_scope(
    repo: str, limit_closed: int = 20, limit_prs: int = 10
) -> list[tuple[str, str]]:
    """Harvest unique Out-of-scope bullets from closed issues and merged PR bodies."""
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(source: str, text: str) -> None:
        for item in extract_out_of_scope(text):
            key = item.lower()
            if key in seen:
                continue
            seen.add(key)
            entries.append((source, item))

    issues = _gh_json(
        [
            "issue",
            "list",
            "--repo",
            repo,
            "--state",
            "closed",
            "--limit",
            str(limit_closed),
            "--json",
            "number,title,body,comments",
        ]
    )
    for issue in issues if isinstance(issues, list) else []:
        if not isinstance(issue, dict):
            continue
        source = f"#{issue.get('number')}"
        add(source, str(issue.get("body") or ""))
        for comment in issue.get("comments") or []:
            if isinstance(comment, dict):
                add(source, str(comment.get("body") or ""))

    prs = _gh_json(
        [
            "pr",
            "list",
            "--repo",
            repo,
            "--state",
            "merged",
            "--limit",
            str(limit_prs),
            "--json",
            "number,title,body",
        ]
    )
    for pr in prs if isinstance(prs, list) else []:
        if isinstance(pr, dict):
            add(f"PR #{pr.get('number')}", str(pr.get("body") or ""))
    return entries[:40]


def recent_failures(repo: str, limit: int = 8) -> list[str]:
    """Summarize recent failed workflow runs as telemetry signals."""
    runs = _gh_json(
        [
            "run",
            "list",
            "--repo",
            repo,
            "--status",
            "failure",
            "--limit",
            str(limit),
            "--json",
            "workflowName,displayTitle,conclusion,url",
        ]
    )
    failures: list[str] = []
    for run in runs if isinstance(runs, list) else []:
        if not isinstance(run, dict):
            continue
        workflow = run.get("workflowName") or "?"
        title = run.get("displayTitle") or "(untitled run)"
        url = run.get("url") or ""
        failures.append(f"- {workflow}: {title} — {url}")
    return failures


def render_markdown(root: Path, repo: str | None, use_github: bool) -> str:
    """Render the systematic signals report appended to the Idea Scout prompt."""
    graph_path = root / "docs" / "kb" / "graph.json"
    graph: dict[str, Any] = {}
    if graph_path.is_file():
        try:
            loaded = json.loads(graph_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                graph = loaded
        except (OSError, json.JSONDecodeError):
            graph = {}

    lines = ["## Systematic signals (read-only, generated by `scripts/idea_signals.py`)", ""]
    lines.append("### Goal / capability gap audit")
    gaps = capability_gaps(graph)
    if gaps:
        lines.append(
            "Capabilities in `backlog`/`in_progress` with no open `tracked_by` issue in "
            "`docs/kb/graph.json`:"
        )
        for gap in gaps:
            tracked = ", ".join(gap["tracked"]) or "none"
            lines.append(
                f"- `{gap['id']}` ({gap['status']}): {gap['label']} — tracked issues: {tracked}"
            )
    else:
        lines.append("No untracked backlog/in-progress capability gaps found.")
    lines.append("")

    scoped = harvest_out_of_scope(repo) if (use_github and repo) else []
    lines.append("### Out-of-scope harvest from recently closed specs / merged PRs")
    if scoped:
        for source, item in scoped[:30]:
            lines.append(f"- {source}: {item}")
        if len(scoped) > 30:
            lines.append(f"- … and {len(scoped) - 30} more")
    else:
        lines.append("No out-of-scope bullets found (or GitHub access unavailable).")
    lines.append("")

    todos = todo_ledger(root)
    lines.append("### TODO / FIXME / HACK ledger")
    if todos:
        lines.extend(f"- `{hit}`" for hit in todos)
    else:
        lines.append("No TODO/FIXME/HACK markers found in scanned sources.")
    lines.append("")

    lines.append("### Recent failed workflow runs")
    failures = recent_failures(repo) if (use_github and repo) else []
    if failures:
        lines.extend(failures)
    else:
        lines.append("No recent failed runs (or GitHub access unavailable).")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT), help="Repository root (default: repo root)")
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY", "sooflee/homebar"),
        help="GitHub repository owner/name for gh lookups",
    )
    parser.add_argument(
        "--no-github", action="store_true", help="Skip gh-based signals (offline run)"
    )
    args = parser.parse_args()
    print(render_markdown(Path(args.root), args.repo, not args.no_github))
    return 0


if __name__ == "__main__":
    sys.exit(main())
