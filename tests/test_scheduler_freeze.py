"""Tests for the scheduler ops:freeze pause gate (issue #153)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "scheduler.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scheduler", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _proc(args: tuple[str, ...], out: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args, 0, out, "")


def test_scheduler_pauses_when_ops_freeze_issue_is_open(
    monkeypatch: Any, capsys: Any
) -> None:
    scheduler = _load()
    freeze_calls: list[tuple[str, ...]] = []
    mutations: list[tuple[str, ...]] = []

    def fake_gh_json(*args: str) -> Any:
        freeze_calls.append(args)
        if "--label" in args and "ops:freeze" in args:
            return [
                {
                    "number": 77,
                    "title": "[ops] Actions budget guard — builds paused",
                    "url": "https://github.com/sooflee/homebar/issues/77",
                }
            ]
        raise AssertionError(f"scheduler should stop after freeze check, got {args}")

    def fake_gh(*args: str, check: bool = True) -> str:
        mutations.append(args)
        return ""

    monkeypatch.setattr(scheduler, "gh_json", fake_gh_json)
    monkeypatch.setattr(scheduler, "gh", fake_gh)
    monkeypatch.setattr(scheduler, "list_trusted_open_issues", lambda: [])
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.setattr(sys, "argv", ["scheduler.py"])

    assert scheduler.main() == 0
    out = capsys.readouterr().out
    assert "scheduler: PAUSED — ops:freeze active (#77)" in out
    assert mutations == []
    assert len(freeze_calls) == 1
    args = freeze_calls[0]
    assert args[:2] == ("issue", "list")
    assert "--state" in args and "open" in args
    assert "--label" in args and "ops:freeze" in args
    assert "--limit" in args and "1" in args
    assert "--json" in args and "number,title,url" in args


def test_scheduler_pause_is_respected_in_dry_run(monkeypatch: Any, capsys: Any) -> None:
    scheduler = _load()
    mutations: list[tuple[str, ...]] = []

    monkeypatch.setattr(
        scheduler,
        "gh_json",
        lambda *args: [{"number": 5, "title": "guard", "url": "u"}],
    )
    monkeypatch.setattr(
        scheduler,
        "gh",
        lambda *args, check=True: mutations.append(args) or "",
    )
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.setattr(sys, "argv", ["scheduler.py", "--dry-run"])

    assert scheduler.main() == 0
    out = capsys.readouterr().out
    assert "scheduler: PAUSED — ops:freeze active (#5)" in out
    assert mutations == []


def test_scheduler_normal_path_still_dispatches_when_no_freeze(
    monkeypatch: Any, capsys: Any
) -> None:
    scheduler = _load()
    spec_comment = "<!-- homebar-agent:spec -->\n- Touches: `src/menu.py`"
    open_issue = {
        "number": 999,
        "title": "[feature] normal work",
        "labels": [{"name": "spec:approved"}],
        "createdAt": "2026-12-20T00:00:00Z",
        "author_association": "OWNER",
        "author": {"login": "sooflee"},
    }
    calls: list[tuple[str, ...]] = []
    json_calls: list[tuple[str, ...]] = []

    def fake_gh(*args: str, check: bool = True) -> str:
        calls.append(args)
        return ""

    def fake_gh_json(*args: str) -> Any:
        json_calls.append(args)
        if args[:2] == ("issue", "list") and "ops:freeze" in args:
            return []
        if args[:2] == ("pr", "list"):
            return []
        if args[:2] == ("run", "list"):
            return []
        if args[:2] == ("issue", "list") and "all" in args:
            return [{"number": 999, "state": "OPEN"}]
        if args[:2] == ("issue", "view"):
            return {"comments": [{"body": spec_comment}]}
        return []

    monkeypatch.setattr(scheduler, "gh", fake_gh)
    monkeypatch.setattr(scheduler, "gh_json", fake_gh_json)
    monkeypatch.setattr(scheduler, "list_trusted_open_issues", lambda: [open_issue])
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.setattr(sys, "argv", ["scheduler.py"])

    assert scheduler.main() == 0
    out = capsys.readouterr().out
    assert "PAUSED" not in out
    assert "#999: DISPATCH" in out
    assert json_calls[0][:2] == ("issue", "list")
    assert "ops:freeze" in json_calls[0]
    assert any(a[:3] == ("workflow", "run", "build.yml") for a in calls)
    assert any(
        a[:2] == ("workflow", "run") and "build.yml" in a for a in calls
    ), calls
