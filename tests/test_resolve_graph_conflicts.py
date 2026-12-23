"""Tests for deterministic docs/kb/graph.json conflict resolution (issue #154)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESOLVER = ROOT / ".github" / "scripts" / "resolve_graph_conflicts.py"
CONFLICT_REPAIR = ROOT / ".github" / "scripts" / "conflict-repair.sh"
MERGE_GATE = ROOT / ".github" / "workflows" / "merge-gate.yml"


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
    )
    return subprocess.run(
        ["git", *args], cwd=repo, text=True, capture_output=True, env=env, check=check
    )


def _issue(node_id: int, label: str | None = None) -> dict:
    return {
        "id": f"issue:{node_id}",
        "type": "issue",
        "label": label or f"Issue {node_id}",
        "status": "in_progress",
        "url": f"https://github.com/sooflee/homebar/issues/{node_id}",
    }


def _graph(
    *,
    nodes: list[dict] | None = None,
    edges: list[dict] | None = None,
) -> dict:
    base_nodes = [
        {
            "id": "goal:alpha",
            "type": "goal",
            "goal_id": "G1",
            "label": "Alpha",
            "doc": "docs/GOALS.md",
        },
        {
            "id": "goal:beta",
            "type": "goal",
            "goal_id": "G2",
            "label": "Beta",
            "doc": "docs/GOALS.md",
        },
    ]
    return {
        "version": 1,
        "updated": "2026-12-23",
        "nodes": base_nodes + (nodes or []),
        "edges": list(edges or []),
    }


def _write_graph(repo: Path, graph: dict | str | bytes) -> None:
    path = repo / "docs" / "kb" / "graph.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(graph, bytes):
        path.write_bytes(graph)
    elif isinstance(graph, str):
        path.write_text(graph, encoding="utf-8")
    else:
        path.write_text(json.dumps(graph, indent=2) + "\n", encoding="utf-8")


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "docs" / "kb").mkdir(parents=True)
    (repo / "docs" / "GOALS.md").write_text("### G1\n\n### G2\n", encoding="utf-8")
    shutil.copytree(ROOT / "scripts", repo / "scripts")
    _git(repo, "init", "-q")
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    return repo


def _commit_conflict(
    repo: Path,
    ours_graph: dict | str | bytes,
    theirs_graph: dict | str | bytes,
    base_graph: dict | str | bytes | None,
) -> subprocess.CompletedProcess[str]:
    if base_graph is not None:
        _write_graph(repo, base_graph)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "-b", "ours")
    _write_graph(repo, ours_graph)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "ours")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "theirs")
    _write_graph(repo, theirs_graph)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "theirs")
    _git(repo, "checkout", "-q", "ours")
    merge = _git(repo, "merge", "--no-edit", "theirs", check=False)
    assert merge.returncode != 0, "expected a merge conflict"
    return merge


def _run_resolver(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(RESOLVER)],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )


def test_resolves_distinct_nodes_and_edges_deterministically(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    shared_edge = {"from": "goal:beta", "to": "goal:alpha", "rel": "supports"}
    base = _graph(edges=[{"from": "goal:alpha", "to": "goal:beta", "rel": "requires"}])
    ours = _graph(
        nodes=[_issue(1)],
        edges=[
            {"from": "issue:1", "to": "goal:alpha", "rel": "serves"},
            shared_edge,
        ],
    )
    theirs = _graph(
        nodes=[_issue(2)],
        edges=[
            {"from": "issue:2", "to": "goal:alpha", "rel": "serves"},
            shared_edge,
        ],
    )
    _commit_conflict(repo, ours, theirs, base)

    result = _run_resolver(repo)
    assert result.returncode == 0, result.stderr
    assert "resolved docs/kb/graph.json: 4 nodes, 3 edges" in result.stdout

    graph_path = repo / "docs" / "kb" / "graph.json"
    text = graph_path.read_text(encoding="utf-8")
    assert "<<<<<<<" not in text and ">>>>>>>" not in text
    assert text.endswith("\n")
    merged = json.loads(text)
    assert [node["id"] for node in merged["nodes"]] == [
        "goal:alpha",
        "goal:beta",
        "issue:1",
        "issue:2",
    ]
    edge_keys = [(e["from"], e["to"], e["rel"]) for e in merged["edges"]]
    assert edge_keys == [
        ("goal:beta", "goal:alpha", "supports"),
        ("issue:1", "goal:alpha", "serves"),
        ("issue:2", "goal:alpha", "serves"),
    ]
    assert _git(repo, "ls-files", "-u", "--", "docs/kb/graph.json").stdout == ""
    assert "docs/kb/graph.json" in _git(repo, "diff", "--cached", "--name-only").stdout
    check = subprocess.run(
        [sys.executable, "scripts/check_graph.py"],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )
    assert check.returncode == 0, check.stderr


def test_add_add_conflict_without_base_stage(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    ours = _graph(
        nodes=[_issue(1)],
        edges=[{"from": "issue:1", "to": "goal:alpha", "rel": "serves"}],
    )
    theirs = _graph(
        nodes=[_issue(2)],
        edges=[{"from": "issue:2", "to": "goal:alpha", "rel": "serves"}],
    )
    _commit_conflict(repo, ours, theirs, base_graph=None)

    result = _run_resolver(repo)
    assert result.returncode == 0, result.stderr
    merged = json.loads((repo / "docs" / "kb" / "graph.json").read_text(encoding="utf-8"))
    assert {node["id"] for node in merged["nodes"]} == {
        "goal:alpha",
        "goal:beta",
        "issue:1",
        "issue:2",
    }
    assert len(merged["edges"]) == 2
    assert _git(repo, "ls-files", "-u", "--", "docs/kb/graph.json").stdout == ""


def test_same_id_with_differing_content_fails_closed(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    ours = _graph(nodes=[_issue(9, "Ours label")])
    theirs = _graph(nodes=[_issue(9, "Theirs label")])
    _commit_conflict(repo, ours, theirs, _graph())
    graph_path = repo / "docs" / "kb" / "graph.json"
    before = graph_path.read_text(encoding="utf-8")

    result = _run_resolver(repo)
    assert result.returncode == 2
    assert "issue:9" in result.stderr
    assert graph_path.read_text(encoding="utf-8") == before
    assert "<<<<<<<" in before
    assert _git(repo, "ls-files", "-u", "--", "docs/kb/graph.json").stdout != ""


def test_malformed_json_fails_closed(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    base = _graph()
    ours = _graph(nodes=[_issue(1)])
    bad = "{ this is not valid json\n"
    _commit_conflict(repo, ours, bad, base)
    graph_path = repo / "docs" / "kb" / "graph.json"
    before = graph_path.read_text(encoding="utf-8")

    result = _run_resolver(repo)
    assert result.returncode == 2
    assert "resolve_graph_conflicts: theirs stage is not valid JSON" in result.stderr
    assert graph_path.read_text(encoding="utf-8") == before


def test_unsupported_json_shape_fails_closed(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    base = _graph()
    ours = _graph(nodes=[_issue(1)])
    bad = {"version": 1, "nodes": "not-a-list", "edges": []}
    _commit_conflict(repo, ours, bad, base)
    graph_path = repo / "docs" / "kb" / "graph.json"
    before = graph_path.read_text(encoding="utf-8")

    result = _run_resolver(repo)
    assert result.returncode == 2
    assert "must contain list fields 'nodes' and 'edges'" in result.stderr
    assert graph_path.read_text(encoding="utf-8") == before


def test_non_utf8_stage_fails_closed_without_truncating(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    base = _graph()
    ours = _graph(nodes=[_issue(1)])
    bad = b'{"version": 1, "nodes": [], "edges": [], "x": "\xff\xfe"}\n'
    _commit_conflict(repo, ours, bad, base)
    graph_path = repo / "docs" / "kb" / "graph.json"
    before = graph_path.read_bytes()

    result = _run_resolver(repo)
    assert result.returncode == 2
    assert "resolve_graph_conflicts:" in result.stderr
    assert graph_path.read_bytes() == before


def test_three_way_merge_handles_deletions_and_one_sided_edits(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    base_edge = {"from": "issue:5", "to": "goal:alpha", "rel": "serves"}
    base = _graph(nodes=[_issue(5, "Base label")], edges=[base_edge])
    ours = _graph(nodes=[_issue(5, "Ours edited"), _issue(7)], edges=[])
    theirs = _graph(
        nodes=[_issue(5, "Base label"), _issue(6)],
        edges=[base_edge],
    )
    _commit_conflict(repo, ours, theirs, base)

    result = _run_resolver(repo)
    assert result.returncode == 0, result.stderr
    merged = json.loads((repo / "docs" / "kb" / "graph.json").read_text(encoding="utf-8"))
    by_id = {node["id"]: node for node in merged["nodes"]}
    assert by_id["issue:5"]["label"] == "Ours edited"
    assert by_id["issue:6"]["label"] == "Issue 6"
    assert by_id["issue:7"]["label"] == "Issue 7"
    assert merged["edges"] == []


def test_merge_gate_uses_single_global_concurrency_group() -> None:
    text = MERGE_GATE.read_text(encoding="utf-8")
    assert "concurrency:\n  group: merge-gate\n  cancel-in-progress: false\n" in text


def _conflict_repair_repo(tmp_path: Path, *, extra_conflict: bool) -> tuple[Path, Path, dict]:
    origin = tmp_path / "origin.git"
    origin.mkdir()
    _git(origin, "init", "-q", "--bare")

    work = tmp_path / "work"
    work.mkdir()
    scripts = work / ".github" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy2(CONFLICT_REPAIR, scripts / "conflict-repair.sh")
    shutil.copy2(RESOLVER, scripts / "resolve_graph_conflicts.py")
    (work / ".github" / "agent").mkdir(parents=True)
    (work / ".github" / "agent" / "conflict-prompt.md").write_text(
        "resolve conflicts\n", encoding="utf-8"
    )
    agent_marker = tmp_path / "agent-called"
    agent_run = scripts / "agent-run.sh"
    agent_run.write_text(
        "#!/usr/bin/env bash\n"
        f'touch "{agent_marker}"\n'
        "for f in $(git diff --name-only --diff-filter=U); do\n"
        '  printf "resolved %s\\n" "$f" > "$f"\n'
        "done\n"
        "echo 'agent resolved remaining conflicts'\n",
        encoding="utf-8",
    )
    agent_run.chmod(0o755)

    (work / "docs" / "GOALS.md").parent.mkdir(parents=True, exist_ok=True)
    (work / "docs" / "GOALS.md").write_text("### G1\n\n### G2\n", encoding="utf-8")
    base = _graph()
    _write_graph(work, base)
    if extra_conflict:
        (work / "notes.txt").write_text("base\n", encoding="utf-8")

    _git(work, "init", "-q")
    _git(work, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(work, "config", "user.name", "Test")
    _git(work, "config", "user.email", "test@example.com")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "base")

    branch = "agent/issue-154"
    _git(work, "checkout", "-q", "-b", branch)
    _write_graph(
        work,
        _graph(
            nodes=[_issue(1)],
            edges=[{"from": "issue:1", "to": "goal:alpha", "rel": "serves"}],
        ),
    )
    if extra_conflict:
        (work / "notes.txt").write_text("ours\n", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "feature")

    _git(work, "checkout", "-q", "main")
    _write_graph(
        work,
        _graph(
            nodes=[_issue(2)],
            edges=[{"from": "issue:2", "to": "goal:alpha", "rel": "serves"}],
        ),
    )
    if extra_conflict:
        (work / "notes.txt").write_text("theirs\n", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "main advance")

    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-q", "origin", "main", branch)
    _git(work, "fetch", "-q", "origin")
    _git(work, "config", "url." + origin.as_uri() + ".insteadOf", "https://github.com/test/repo.git")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    comment_log = tmp_path / "comments.log"
    gh = bin_dir / "gh"
    gh.write_text(
        f"""#!/usr/bin/env bash
case "${{1:-}}" in
  pr)
    case "${{2:-}}" in
      view)
        printf '%s\\n' '{json.dumps({
            "state": "OPEN",
            "headRefName": "agent/issue-154",
            "isCrossRepository": False,
            "isDraft": False,
            "mergeable": "CONFLICTING",
            "mergeStateStatus": "DIRTY",
            "labels": [],
            "body": "Closes #154",
            "title": "PR title",
        })}'
        ;;
      comment)
        prev=""
        body=""
        for arg in "$@"; do
          if [ "$prev" = "--body-file" ]; then body="$(cat "$arg")"; fi
          prev="$arg"
        done
        if [ -n "$body" ]; then
          printf '%s\\n' "$body" >> "{comment_log}"
        else
          printf '%s\\n' "$*" >> "{comment_log}"
        fi
        ;;
      *) exit 0 ;;
    esac
    ;;
  api) printf '[]\\n' ;;
  *) exit 0 ;;
esac
""",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    for tool in ("make", "npm"):
        stub = bin_dir / tool
        stub.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        stub.chmod(0o755)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env.update(
        {
            "GITHUB_REPOSITORY": "test/repo",
            "GH_TOKEN": "test-read-token",
            "PUSH_TOKEN": "test-push-token",
            "PR_NUMBERS": "7",
            "MAX_CONFLICT_ATTEMPTS": "2",
        }
    )
    return work, agent_marker, env


def test_conflict_repair_skips_agent_when_graph_resolver_clears_all(
    tmp_path: Path,
) -> None:
    work, agent_marker, env = _conflict_repair_repo(tmp_path, extra_conflict=False)
    result = subprocess.run(
        ["bash", ".github/scripts/conflict-repair.sh"],
        cwd=work,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "resolved conflicts and pushed" in result.stdout
    assert not agent_marker.exists(), "LLM conflict agent should be skipped"
    comments = (tmp_path / "comments.log").read_text(encoding="utf-8")
    assert "Resolved docs/kb/graph.json deterministically" in comments
    merged = json.loads((work / "docs" / "kb" / "graph.json").read_text(encoding="utf-8"))
    assert {node["id"] for node in merged["nodes"]} >= {"issue:1", "issue:2"}
    log = _git(work, "log", "-1", "--pretty=%s").stdout
    assert "Merge main into agent/issue-154" in log


def test_conflict_repair_still_uses_agent_for_other_conflicted_files(
    tmp_path: Path,
) -> None:
    work, agent_marker, env = _conflict_repair_repo(tmp_path, extra_conflict=True)
    result = subprocess.run(
        ["bash", ".github/scripts/conflict-repair.sh"],
        cwd=work,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert agent_marker.exists(), "agent should handle remaining conflicted files"
    assert (work / "notes.txt").read_text(encoding="utf-8") == "resolved notes.txt\n"
    merged = json.loads((work / "docs" / "kb" / "graph.json").read_text(encoding="utf-8"))
    assert {node["id"] for node in merged["nodes"]} >= {"issue:1", "issue:2"}
    assert "docs/kb/graph.json" in result.stdout and "notes.txt" in result.stdout
