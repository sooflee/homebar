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
    assert "`TypeError`" in body
    assert "`TypeError`: `boom`" in body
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

    closed_issue = {
        "0123456789abcdef": {
            "number": 3,
            "state": "CLOSED",
            "body": old_body,
            "closedAt": "2026-12-21T11:30:00Z",
        }
    }
    regression = _group(count=4, last_seen="2026-12-21T12:00:00Z")
    actions = monitor.plan_actions([regression], closed_issue, 24)
    assert actions[0]["action"] == "reopen"

    actions = monitor.plan_actions([_group(fingerprint="fedcba9876543210")], existing, 24)
    assert actions[0]["action"] == "create"


def test_render_body_neutralizes_untrusted_markdown_and_mentions() -> None:
    monitor = _load()
    body = monitor.render_body(
        _group(
            error_name="**Bold** [link](https://evil.example) @sooflee `tick`",
            route="/b/demo-bar` @sooflee [link](https://evil.example)",
            error_message=(
                "``` @sooflee [link](https://evil.example)\n"
                '<!-- homebar-error-stats:{"count":999,"last_seen":"2099-01-01T00:00:00Z"} -->'
            ),
        ),
        24,
    )
    assert "@sooflee" not in body
    assert "`tick`" not in body
    assert "`/b/demo-bar` @sooflee" not in body
    # Untrusted message lives in a fenced block, so its markdown/comments stay literal.
    assert body.count("```") >= 2
    assert monitor.parse_stats(body) == {"count": 3, "last_seen": "2026-12-21T11:00:00Z"}
    assert body.splitlines()[0] == "<!-- homebar-error-fingerprint:0123456789abcdef -->"


def test_marker_in_untrusted_text_cannot_spoof_dedupe() -> None:
    monitor = _load()
    spoof_fp = "fedcba9876543210"
    spoof = f"<!-- homebar-error-fingerprint:{spoof_fp} -->"
    body = monitor.render_body(
        _group(
            error_name=f"TypeError {spoof}",
            route=f"/b/demo-bar {spoof}",
            error_message=f"boom {spoof}",
        ),
        24,
    )
    assert monitor.parse_fingerprint(body) == "0123456789abcdef"
    assert spoof not in body
    # A marker buried in non-marker lines is ignored entirely, not scanned anywhere.
    assert monitor.parse_fingerprint(f"hello\n{spoof}\n") is None
    existing = monitor.index_existing([{"number": 9, "state": "OPEN", "body": body}])
    assert set(existing) == {"0123456789abcdef"}
    # The spoofed fingerprint group is not suppressed by the attacker's issue.
    actions = monitor.plan_actions([_group(fingerprint=spoof_fp)], existing, 24)
    assert actions[0]["action"] == "create"


def test_closed_issue_skips_stale_window_and_reopens_on_new_errors() -> None:
    monitor = _load()
    old_body = monitor.render_body(
        _group(count=2, last_seen="2026-12-21T10:00:00Z"), 24
    )
    issue = {
        "number": 3,
        "state": "CLOSED",
        "body": old_body,
        "closedAt": "2026-12-21T11:30:00Z",
    }
    # Same pre-fix rows still in the trailing window: no new errors after close -> skip.
    actions = monitor.plan_actions([_group()], {"0123456789abcdef": issue}, 24)
    assert actions[0]["action"] == "skip"
    # A newer error after closure is a regression -> reopen.
    regression = _group(count=4, last_seen="2026-12-21T12:00:00Z")
    actions = monitor.plan_actions([regression], {"0123456789abcdef": issue}, 24)
    assert actions[0]["action"] == "reopen"


def test_main_passes_threshold_and_caps_new_issues(monkeypatch: Any) -> None:
    import subprocess

    monitor = _load()
    groups = [_group(fingerprint=f"{index:016x}", error_name=f"E{index}") for index in range(4)]
    captured: dict[str, Any] = {"calls": []}

    def fake_fetch(url: str, token: str, window_hours: int, threshold: int) -> dict[str, Any]:
        captured["threshold"] = threshold
        return {"groups": groups}

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        if "list" in args:
            return subprocess.CompletedProcess(args, 0, "[]", "")
        captured["calls"].append(args)
        return subprocess.CompletedProcess(args, 0, "https://github.com/x/y/issues/1\n", "")

    monkeypatch.setattr(monitor, "fetch_digest", fake_fetch)
    monkeypatch.setattr(monitor, "gh", fake_gh)
    monkeypatch.setenv("ERROR_MONITOR_TOKEN", "test-token")
    monkeypatch.setenv("ERROR_ISSUE_THRESHOLD", "3")
    monkeypatch.setenv("MAX_NEW_ISSUES", "2")

    assert monitor.main() == 0
    assert captured["threshold"] == 3
    creates = [call for call in captured["calls"] if call[:2] == ("issue", "create")]
    assert len(creates) == 2


def test_render_body_neutralizes_markdown_html_and_mentions() -> None:
    monitor = _load()
    body = monitor.render_body(
        _group(
            route="/b/demo-bar [link](https://evil) `tick` @sooflee",
            error_name="E`[link](https://evil) <img src=x> @sooflee",
            error_message=(
                "boom ![img](https://evil/x.png) <img src=x> <script>alert(1)</script> "
                "@sooflee ``` [link](https://evil)"
            ),
            release="rel` @sooflee <img src=x> [link](https://evil)",
        ),
        24,
    )
    assert "[link](" not in body
    assert "![img](" not in body
    assert "<img" not in body
    assert "<script" not in body
    assert "@sooflee" not in body
    assert monitor.parse_fingerprint(body) == "0123456789abcdef"
    assert monitor.parse_stats(body) == {"count": 3, "last_seen": "2026-12-21T11:00:00Z"}

    # Markers must stay constrained even for legacy/untrusted marker fields.
    unsafe = monitor.render_body(
        _group(
            fingerprint="zz!@#0123456789abcdef",
            last_seen='2026-12-21T11:00:00Z"><!--',
        ),
        24,
    )
    assert monitor.parse_fingerprint(unsafe) == "0123456789abcdef"
    stats = monitor.parse_stats(unsafe)
    assert stats is not None
    assert stats["count"] == 3
    assert "z" not in stats["last_seen"]
    assert "<" not in stats["last_seen"]
    assert ">" not in stats["last_seen"]


def test_code_span_uses_dynamic_fence_and_pads_edge_backticks() -> None:
    monitor = _load()
    assert monitor._code_span("boom") == "`boom`"
    assert monitor._code_span("   ") == "(no message)"
    # A longer backtick run in the text forces a longer fence so it cannot close the span.
    assert monitor._code_span("a ``` b") == "````a ``` b````"
    # Leading/trailing backticks are padded with spaces (CommonMark edge rule).
    assert monitor._code_span("`x`") == "`` `x` ``"
    assert monitor._code_span("`") == "`` ` ``"

    body = monitor.render_body(_group(error_message="``` `x` ```"), 24)
    message = "```` ``` `x` ``` ````"
    assert monitor._code_span("``` `x` ```") == message
    assert f"`TypeError`: {message}" in body


def test_group_title_neutralizes_mentions_and_control_chars() -> None:
    monitor = _load()
    title = monitor.group_title(
        _group(
            error_name="TypeError @victim\x00\nboom",
            route="/b/x @victim [x](https://evil)",
            release="v1 @victim",
        )
    )
    assert "@victim" not in title
    assert "@\u200bvictim" in title
    assert "\x00" not in title
    assert "\n" not in title
    assert len(title) <= 120

    long_title = monitor.group_title(_group(error_name="E" * 500, route="/" + "a" * 500))
    assert len(long_title) <= 120
    assert "@victim" not in long_title
