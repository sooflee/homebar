"""Pure-function tests for the error monitor script (issue #54)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "error_monitor.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("error_monitor", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _group(**overrides: Any) -> dict[str, Any]:
    group = {
        "fingerprint": "0123456789abcdef",
        "source": "client_error",
        "route": "/b/demo-bar",
        "error_name": "TypeError",
        "error_message": "boom",
        "release": "abc1234",
        "count": 3,
        "first_seen": "2026-12-21T10:00:00Z",
        "last_seen": "2026-12-21T11:00:00Z",
    }
    group.update(overrides)
    return group


def test_render_body_includes_markers_stats_and_details() -> None:
    monitor = _load()
    body = monitor.render_body(_group(), 24)
    assert "<!-- homebar-error-fingerprint:0123456789abcdef -->" in body
    assert '<!-- homebar-error-stats:{"count":3,"last_seen":"2026-12-21T11:00:00Z"} -->' in body
    assert "`client_error`" in body
    assert "`/b/demo-bar`" in body
    assert "`TypeError`: boom" in body
    assert "`abc1234`" in body
    assert "3 in the last 24h" in body
    assert monitor.parse_fingerprint(body) == "0123456789abcdef"
    assert monitor.parse_stats(body) == {"count": 3, "last_seen": "2026-12-21T11:00:00Z"}


def test_group_title_and_labels() -> None:
    monitor = _load()
    assert (
        monitor.group_title(_group())
        == "[bug] Frontend TypeError on /b/demo-bar (release abc1234)"
    )
    assert monitor.group_title(_group(source="server_error", error_name="RuntimeError")).startswith(
        "[bug] Server RuntimeError"
    )
    assert monitor.group_labels(_group()) == ["bug", "lane:bug", "source:error-monitor"]
    labels = monitor.group_labels(_group(source="server_error", count=1))
    assert "priority:p1" in labels
    labels = monitor.group_labels(_group(count=5))
    assert "priority:p1" in labels


def test_plan_actions_creates_updates_reopens_and_skips() -> None:
    monitor = _load()
    old_body = monitor.render_body(
        _group(count=2, last_seen="2026-12-21T10:00:00Z"), 24
    )
    same_body = monitor.render_body(_group(), 24)
    newer_body = monitor.render_body(
        _group(count=4, last_seen="2026-12-21T12:00:00Z"), 24
    )
    existing = monitor.index_existing(
        [
            {"number": 1, "state": "OPEN", "body": same_body},
            {"number": 4, "state": "OPEN", "body": "no marker"},
        ]
    )
    assert set(existing) == {"0123456789abcdef"}

    actions = monitor.plan_actions([_group()], existing, 24)
    assert actions[0]["action"] == "skip"

    open_issue = {"0123456789abcdef": {"number": 2, "state": "OPEN", "body": old_body}}
    actions = monitor.plan_actions([_group()], open_issue, 24)
    assert actions[0]["action"] == "update"

    closed_issue = {"0123456789abcdef": {"number": 3, "state": "CLOSED", "body": newer_body}}
    actions = monitor.plan_actions([_group()], closed_issue, 24)
    assert actions[0]["action"] == "reopen"

    actions = monitor.plan_actions([_group(fingerprint="fedcba9876543210")], existing, 24)
    assert actions[0]["action"] == "create"
