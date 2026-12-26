"""Tests for the workflow health digest and Actions budget guard (issue #153)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "workflow_metrics.py"
WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ops-metrics.yml"
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("workflow_metrics", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run(
    created: datetime | None,
    minutes: float = 10.0,
    *,
    status: str = "completed",
    conclusion: str = "success",
) -> dict[str, Any]:
    run: dict[str, Any] = {
        "databaseId": 1,
        "workflowName": "CI",
        "status": status,
        "conclusion": conclusion,
        "event": "push",
    }
    if created is not None:
        run["createdAt"] = _iso(created)
        run["updatedAt"] = _iso(created + timedelta(minutes=minutes))
    return run


def _config() -> dict[str, Any]:
    return {
        "actions_monthly_cap": 2000.0,
        "actions_warn_pct": 75.0,
        "actions_freeze_pct": 90.0,
        "failure_rate_alert_pct": 40.0,
        "min_runs": 5,
        "stale_needs_human_hours": 24.0,
    }


def test_parse_ts_handles_utc_z_missing_and_invalid() -> None:
    wm = _load()
    parsed = wm.parse_ts("2026-12-23T12:00:00Z")
    assert parsed == datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    assert wm.parse_ts("2026-12-23T12:00:00") == datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    assert wm.parse_ts(None) is None
    assert wm.parse_ts("") is None
    assert wm.parse_ts("not-a-date") is None


def test_run_minutes_sums_completed_non_skipped_and_handles_missing_timestamps() -> None:
    wm = _load()
    created = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
    assert wm.run_minutes(_run(created, 12.5)) == 12.5
    assert wm.run_minutes(_run(created, conclusion="skipped")) == 0.0
    assert wm.run_minutes(_run(created, status="in_progress")) == 0.0
    assert wm.run_minutes(_run(None)) == 0.0
    # updatedAt missing or before createdAt must not raise or produce negative minutes.
    missing_updated = {"status": "completed", "conclusion": "success", "createdAt": _iso(created)}
    assert wm.run_minutes(missing_updated) == 0.0
    backwards = {
        "status": "completed",
        "conclusion": "success",
        "createdAt": _iso(created),
        "updatedAt": _iso(created - timedelta(minutes=5)),
    }
    assert wm.run_minutes(backwards) == 0.0


def test_summarize_windows_date_boundaries_success_rate_and_minutes() -> None:
    wm = _load()
    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    runs = [
        _run(now - timedelta(hours=23), 10.0),
        _run(now - timedelta(hours=25), 5.0, conclusion="failure"),
        _run(now - timedelta(hours=2), 10.0, conclusion="skipped"),
        _run(now - timedelta(days=10), 20.0),
        _run(None, 30.0),
    ]

    day = wm.summarize_window(runs, now, 24)
    assert day["completed_runs"] == 2  # success + skipped inside 24h
    assert day["counted_runs"] == 1
    assert day["failed_runs"] == 0
    assert day["success_rate_pct"] == 100.0
    assert day["actions_minutes"] == 10.0

    week = wm.summarize_window(runs, now, 24 * 7)
    assert week["completed_runs"] == 3
    assert week["counted_runs"] == 2
    assert week["failed_runs"] == 1
    assert week["success_rate_pct"] == 50.0
    assert week["failure_rate_pct"] == 50.0
    assert week["actions_minutes"] == 15.0


def test_summarize_month_uses_utc_calendar_month() -> None:
    wm = _load()
    now = datetime(2027, 1, 2, 8, 0, tzinfo=UTC)
    runs = [
        _run(datetime(2027, 1, 1, 10, 0, tzinfo=UTC), 5.0),
        _run(datetime(2027, 1, 1, 11, 0, tzinfo=UTC), 0.0, conclusion="skipped"),
        _run(datetime(2026, 12, 31, 23, 30, tzinfo=UTC), 15.0),
        _run(None, 40.0),
    ]
    month = wm.summarize_month(runs, now)
    # completed_runs matches summarize_window (includes skipped); counted_runs excludes it.
    assert month["completed_runs"] == 2
    assert month["counted_runs"] == 1
    assert month["actions_minutes"] == 5.0


def test_needs_human_stale_age_and_boundaries() -> None:
    wm = _load()
    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    issues = [
        {"number": 1, "title": "old", "createdAt": _iso(now - timedelta(hours=30))},
        {"number": 2, "title": "fresh", "createdAt": _iso(now - timedelta(hours=10))},
        {"number": 3, "title": "boundary", "createdAt": _iso(now - timedelta(hours=24))},
        {"number": 4, "title": "missing"},
    ]
    summary = wm.summarize_needs_human(issues, now, 24)
    assert summary["count"] == 4
    assert summary["oldest_age_hours"] == 30.0
    stale_numbers = [item["number"] for item in summary["stale"]]
    assert stale_numbers == [1]
    assert wm.issue_age_hours({"createdAt": "bad"}, now) is None


def test_pr_summary_counts_blocking_labels() -> None:
    wm = _load()
    prs = [
        {"number": 1, "labels": [{"name": "risk:low"}]},
        {"number": 2, "labels": [{"name": "needs-revision"}]},
        {"number": 3, "labels": [{"name": "blocked:conflict"}, {"name": "x"}]},
    ]
    summary = wm.summarize_prs(prs)
    assert summary == {"open": 3, "blocking": 2}


def test_budget_status_boundaries() -> None:
    wm = _load()
    assert wm.budget_status(1499.9, 2000, 75, 90) == "ok"
    assert wm.budget_status(1500, 2000, 75, 90) == "warn"
    assert wm.budget_status(1799.9, 2000, 75, 90) == "warn"
    assert wm.budget_status(1800, 2000, 75, 90) == "freeze"
    assert wm.budget_status(2000, 2000, 75, 90) == "freeze"
    assert wm.budget_status(10, 0, 75, 90) == "ok"


def test_build_report_alerts_on_failure_rate_stale_items_and_budget() -> None:
    wm = _load()
    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    # 5 completed runs, 2 failed => 40% failure rate (at threshold), 1800 minutes (90% freeze).
    runs = [
        _run(now - timedelta(hours=1), 360.0, conclusion="failure"),
        _run(now - timedelta(hours=2), 360.0, conclusion="failure"),
        _run(now - timedelta(hours=3), 360.0),
        _run(now - timedelta(hours=4), 360.0),
        _run(now - timedelta(hours=5), 360.0),
    ]
    issues = [{"number": 9, "title": "stuck", "createdAt": _iso(now - timedelta(hours=30))}]
    prs = [{"number": 4, "labels": [{"name": "needs-revision"}]}]
    report = wm.build_report(runs, issues, prs, now, _config())
    assert report["last_24h"]["failure_rate_pct"] == 40.0
    assert report["month_to_date"]["budget_status"] == "freeze"
    assert report["month_to_date"]["usage_pct"] == 90.0
    assert any("failure rate" in alert.lower() for alert in report["alerts"])
    assert any("freeze" in alert.lower() for alert in report["alerts"])
    assert any("#9" in alert for alert in report["alerts"])

    body = wm.render_digest_body(report)
    assert report["generated_at"] in body
    assert "| Last 24h completed runs | 5 |" in body
    assert "| Last 24h failed runs | 2 |" in body
    assert "| Last 24h success rate | 60.0% |" in body
    assert "| Month-to-date Actions minutes | 1800.0 / 2000 (90.0%) |" in body
    assert "### Alerts" in body
    assert "failure rate" in body.lower()
    assert "#9" in body


def test_build_report_threshold_gating_and_no_alert_rendering() -> None:
    wm = _load()
    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    # 4 runs (below MIN_RUNS=5) all failed => no failure-rate alert.
    runs = [_run(now - timedelta(hours=1), 10, conclusion="failure") for _ in range(4)]
    report = wm.build_report(runs, [], [], now, _config())
    assert report["last_24h"]["failure_rate_pct"] == 100.0
    assert not any("failure rate" in alert.lower() for alert in report["alerts"])
    body = wm.render_digest_body(report)
    assert "No alerts." in body

    # Warning band (75%-90%) produces a warning alert, not a freeze alert.
    warn_runs = [_run(now - timedelta(hours=1), 1520.0)]
    warn_report = wm.build_report(warn_runs, [], [], now, _config())
    assert warn_report["month_to_date"]["budget_status"] == "warn"
    assert any("warning" in alert.lower() for alert in warn_report["alerts"])
    assert not any("freeze" in alert.lower() for alert in warn_report["alerts"])


def test_failure_rate_alert_uses_counted_runs_denominator() -> None:
    wm = _load()
    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    # 4 failures + 1 skipped: completed_runs=5 but the counted denominator is 4, below
    # MIN_RUNS=5, so no alert fires even though completed_runs >= MIN_RUNS.
    runs = [_run(now - timedelta(hours=1), 10, conclusion="failure") for _ in range(4)]
    runs.append(_run(now - timedelta(hours=2), 10, conclusion="skipped"))
    report = wm.build_report(runs, [], [], now, _config())
    day = report["last_24h"]
    assert day["completed_runs"] == 5
    assert day["counted_runs"] == 4
    assert day["failure_rate_pct"] == 100.0
    assert not any("failure rate" in alert.lower() for alert in report["alerts"])

    # 5 failures + 1 skipped: counted denominator is 5, so the alert text matches the rate.
    alert_runs = [_run(now - timedelta(hours=1), 10, conclusion="failure") for _ in range(5)]
    alert_runs.append(_run(now - timedelta(hours=2), 10, conclusion="skipped"))
    alert_report = wm.build_report(alert_runs, [], [], now, _config())
    failure_alerts = [
        alert for alert in alert_report["alerts"] if "failure rate" in alert.lower()
    ]
    assert len(failure_alerts) == 1
    assert "5 failed / 5 counted runs" in failure_alerts[0]

    # Neutral runs are excluded from the denominator too.
    neutral_runs = [_run(now - timedelta(hours=1), 10, conclusion="failure") for _ in range(4)]
    neutral_runs.append(_run(now - timedelta(hours=2), 10, conclusion="neutral"))
    neutral_report = wm.build_report(neutral_runs, [], [], now, _config())
    assert neutral_report["last_24h"]["counted_runs"] == 4
    assert not any("failure rate" in alert.lower() for alert in neutral_report["alerts"])


def test_digest_and_freeze_dedupe_selection_and_plans() -> None:
    wm = _load()
    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    runs = [_run(now - timedelta(hours=1), 1900.0)]
    report = wm.build_report(runs, [], [], now, _config())

    digest_issues = [
        {"number": 12, "title": wm.DIGEST_TITLE, "body": "old"},
        {"number": 5, "title": wm.DIGEST_TITLE, "body": "older"},
        {"number": 3, "title": "other", "body": ""},
    ]
    selected = wm.select_digest_issue(digest_issues)
    assert selected is not None and selected["number"] == 5

    update_plan = wm.digest_plan(report, selected)
    assert update_plan["action"] == "update"
    assert update_plan["issue"]["number"] == 5
    assert report["generated_at"] in update_plan["body"]
    create_plan = wm.digest_plan(report, None)
    assert create_plan["action"] == "create"
    assert create_plan["body"] == update_plan["body"]

    freeze_issues = [
        {"number": 20, "title": wm.FREEZE_TITLE, "body": "old"},
        {"number": 21, "title": "something else", "body": ""},
    ]
    assert wm.select_freeze_issue(freeze_issues)["number"] == 20
    # Never fall back to an unrelated issue that happens to carry the ops:freeze label.
    assert wm.select_freeze_issue([freeze_issues[1]]) is None
    freeze_create = wm.freeze_plan(report, None)
    assert freeze_create["action"] == "create"
    freeze_update = wm.freeze_plan(report, freeze_issues[0])
    assert freeze_update["action"] == "update"

    # 89.95% is below the freeze threshold but above warn: no guard, existing guard unfreezes.
    below = wm.build_report([_run(now - timedelta(hours=1), 1799.0)], [], [], now, _config())
    assert below["month_to_date"]["budget_status"] == "warn"
    assert wm.freeze_plan(below, None)["action"] == "none"
    assert wm.freeze_plan(below, freeze_issues[0])["action"] == "unfreeze"


def test_main_dry_run_performs_no_mutations(monkeypatch: Any, capsys: Any) -> None:
    wm = _load()
    now = datetime.now(UTC)
    runs = [_run(now - timedelta(hours=1), 60.0)]
    calls: list[tuple[str, ...]] = []

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[:1] == ("api",) and "actions/runs" in args[1]:
            return subprocess.CompletedProcess(
                args, 0, json.dumps([{"workflow_runs": runs}]), ""
            )
        return subprocess.CompletedProcess(args, 0, "[]", "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.delenv("DRY_RUN", raising=False)

    assert wm.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "[dry-run]" in out
    assert "24h completed=1" in out
    for args in calls:
        assert args[:2] not in {
            ("issue", "create"),
            ("issue", "edit"),
            ("issue", "close"),
            ("workflow", "run"),
        }, f"dry-run performed a mutation: {args}"


def test_main_creates_digest_and_freeze_guard_and_nudges_scheduler(
    monkeypatch: Any,
) -> None:
    wm = _load()
    now = datetime.now(UTC)
    # 1800 minutes in the current UTC month => 90% freeze threshold.
    runs = [_run(now - timedelta(minutes=1), 1800.0)]
    calls: list[tuple[str, ...]] = []

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[:1] == ("api",) and "actions/runs" in args[1]:
            return subprocess.CompletedProcess(
                args, 0, json.dumps([{"workflow_runs": runs}]), ""
            )
        if args[:2] == ("issue", "create"):
            return subprocess.CompletedProcess(args, 0, "https://github.com/x/y/issues/99\n", "")
        return subprocess.CompletedProcess(args, 0, "[]", "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("ISSUE_ASSIGNEE", raising=False)

    assert wm.main([]) == 0
    creates = [args for args in calls if args[:2] == ("issue", "create")]
    assert len(creates) == 2
    digest_create = next(args for args in creates if wm.DIGEST_TITLE in args)
    freeze_create = next(args for args in creates if wm.FREEZE_TITLE in args)
    assert "--label" in digest_create and wm.DIGEST_LABEL in digest_create
    assert wm.FREEZE_LABEL in freeze_create and "priority:p0" in freeze_create
    for create in (digest_create, freeze_create):
        assignee_index = create.index("--assignee")
        assert create[assignee_index + 1] == "sooflee"
    assert ("workflow", "run", "scheduler.yml") in calls


def test_main_updates_existing_issues_and_unfreezes_when_below_threshold(
    monkeypatch: Any,
) -> None:
    wm = _load()
    now = datetime.now(UTC)
    runs = [_run(now - timedelta(hours=1), 5.0)]
    existing_digest = [
        {
            "number": 30,
            "title": wm.DIGEST_TITLE,
            "body": "old",
            "url": "u",
            "author_association": "OWNER",
        }
    ]
    existing_freeze = [
        {
            "number": 31,
            "title": wm.FREEZE_TITLE,
            "body": "old",
            "url": "u",
            "author_association": "OWNER",
        }
    ]
    calls: list[tuple[str, ...]] = []

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[:1] == ("api",):
            if "actions/runs" in args[1]:
                return subprocess.CompletedProcess(
                    args, 0, json.dumps([{"workflow_runs": runs}]), ""
                )
            return subprocess.CompletedProcess(
                args, 0, json.dumps([existing_digest + existing_freeze]), ""
            )
        return subprocess.CompletedProcess(args, 0, "[]", "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.delenv("DRY_RUN", raising=False)

    assert wm.main([]) == 0
    assert not [a for a in calls if a[:2] == ("issue", "create")]
    digest_edit = next(a for a in calls if a[:3] == ("issue", "edit", "30"))
    assert "--add-label" in digest_edit and wm.DIGEST_LABEL in digest_edit
    assert any(a[:3] == ("issue", "edit", "31") for a in calls)
    unfreeze_edit = next(
        a for a in calls if a[:3] == ("issue", "edit", "31") and "--remove-label" in a
    )
    assert wm.FREEZE_LABEL in unfreeze_edit
    assert any(a[:3] == ("issue", "close", "31") for a in calls)
    assert ("workflow", "run", "scheduler.yml") in calls


def test_main_ignores_unrelated_ops_freeze_issue_below_threshold(
    monkeypatch: Any,
) -> None:
    wm = _load()
    now = datetime.now(UTC)
    runs = [_run(now - timedelta(hours=1), 5.0)]
    unrelated = [
        {
            "number": 42,
            "title": "Human pause for maintenance",
            "body": "do not touch",
            "url": "u",
            "labels": [{"name": wm.FREEZE_LABEL}],
            "author_association": "OWNER",
        }
    ]
    calls: list[tuple[str, ...]] = []

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[:1] == ("api",):
            if "actions/runs" in args[1]:
                return subprocess.CompletedProcess(
                    args, 0, json.dumps([{"workflow_runs": runs}]), ""
                )
            return subprocess.CompletedProcess(args, 0, json.dumps([unrelated]), "")
        return subprocess.CompletedProcess(args, 0, "[]", "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.delenv("DRY_RUN", raising=False)

    assert wm.main([]) == 0
    # The unrelated ops:freeze issue must never be edited or closed; only the digest is made.
    assert not any(
        "42" in a and a[:2] in {("issue", "edit"), ("issue", "close")} for a in calls
    )
    assert not any(
        a[:2] == ("issue", "edit") and "--remove-label" in a for a in calls
    )
    creates = [a for a in calls if a[:2] == ("issue", "create")]
    assert len(creates) == 1 and wm.DIGEST_TITLE in creates[0]


def test_main_reuses_open_guard_after_ops_freeze_label_removed(
    monkeypatch: Any,
) -> None:
    wm = _load()
    now = datetime.now(UTC)
    runs = [_run(now - timedelta(hours=1), 5.0)]
    existing_guard = {
        "number": 31,
        "title": wm.FREEZE_TITLE,
        "body": "old",
        "url": "u",
        "labels": [],
        "author_association": "OWNER",
    }
    digest_no_label = {
        "number": 30,
        "title": wm.DIGEST_TITLE,
        "body": "old",
        "url": "u",
        "labels": [],
        "author_association": "OWNER",
    }
    calls: list[tuple[str, ...]] = []

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[:1] == ("api",):
            if "actions/runs" in args[1]:
                return subprocess.CompletedProcess(
                    args, 0, json.dumps([{"workflow_runs": runs}]), ""
                )
            return subprocess.CompletedProcess(
                args, 0, json.dumps([[existing_guard, digest_no_label]]), ""
            )
        return subprocess.CompletedProcess(args, 0, "[]", "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.delenv("DRY_RUN", raising=False)

    assert wm.main([]) == 0
    assert not [a for a in calls if a[:2] == ("issue", "create")]
    assert any(
        a[:3] == ("issue", "edit", "31") and "--remove-label" in a for a in calls
    )
    assert any(a[:3] == ("issue", "close", "31") for a in calls)
    # The digest with its label removed is still found by title and relabeled, not duplicated.
    digest_edit = next(a for a in calls if a[:3] == ("issue", "edit", "30"))
    assert "--add-label" in digest_edit and wm.DIGEST_LABEL in digest_edit


def test_main_updates_existing_guard_when_above_threshold(monkeypatch: Any) -> None:
    wm = _load()
    now = datetime.now(UTC)
    runs = [_run(now - timedelta(minutes=1), 1800.0)]
    existing_guard = {
        "number": 31,
        "title": wm.FREEZE_TITLE,
        "body": "old",
        "url": "u",
        "labels": [{"name": wm.FREEZE_LABEL}],
        "author_association": "OWNER",
    }
    existing_digest = {
        "number": 30,
        "title": wm.DIGEST_TITLE,
        "body": "old",
        "url": "u",
        "labels": [{"name": wm.DIGEST_LABEL}],
        "author_association": "OWNER",
    }
    calls: list[tuple[str, ...]] = []

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[:1] == ("api",):
            if "actions/runs" in args[1]:
                return subprocess.CompletedProcess(
                    args, 0, json.dumps([{"workflow_runs": runs}]), ""
                )
            return subprocess.CompletedProcess(
                args, 0, json.dumps([[existing_guard, existing_digest]]), ""
            )
        return subprocess.CompletedProcess(args, 0, "[]", "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.delenv("DRY_RUN", raising=False)

    assert wm.main([]) == 0
    assert not [a for a in calls if a[:2] == ("issue", "create")]
    guard_edits = [a for a in calls if a[:3] == ("issue", "edit", "31")]
    assert len(guard_edits) == 1
    guard_edit = guard_edits[0]
    assert "--body-file" in guard_edit
    assert guard_edit.count("--add-label") == 2
    assert wm.FREEZE_LABEL in guard_edit and "priority:p0" in guard_edit
    assert any(a[:3] == ("issue", "edit", "30") for a in calls)
    assert ("workflow", "run", "scheduler.yml") in calls


def test_digest_write_failure_does_not_block_freeze_guard(
    monkeypatch: Any, capsys: Any
) -> None:
    wm = _load()
    now = datetime.now(UTC)
    runs = [_run(now - timedelta(minutes=1), 1800.0)]
    calls: list[tuple[str, ...]] = []

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[:1] == ("api",) and "actions/runs" in args[1]:
            return subprocess.CompletedProcess(
                args, 0, json.dumps([{"workflow_runs": runs}]), ""
            )
        if args[:2] == ("issue", "create") and wm.DIGEST_TITLE in args:
            raise RuntimeError("digest create failed")
        if args[:2] == ("issue", "create"):
            return subprocess.CompletedProcess(args, 0, "https://github.com/x/y/issues/99\n", "")
        return subprocess.CompletedProcess(args, 0, "[]", "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.delenv("DRY_RUN", raising=False)

    assert wm.main([]) == 0
    assert any(a[:2] == ("issue", "create") and wm.FREEZE_TITLE in a for a in calls)
    assert ("workflow", "run", "scheduler.yml") in calls
    assert "digest update failed" in capsys.readouterr().err


def test_main_ignores_untrusted_issues_matching_titles(monkeypatch: Any) -> None:
    wm = _load()
    now = datetime.now(UTC)
    runs = [_run(now - timedelta(hours=1), 5.0)]
    # External issues retitled to match must never be edited/labeled/closed or shadow the
    # bot-authored digest / owner-authored guard with higher numbers.
    external_digest = {
        "number": 1,
        "title": wm.DIGEST_TITLE,
        "body": "spoof",
        "url": "u",
        "author_association": "NONE",
        "user": {"login": "mallory"},
    }
    external_guard = {
        "number": 2,
        "title": wm.FREEZE_TITLE,
        "body": "spoof",
        "url": "u",
        "author_association": "NONE",
        "user": {"login": "mallory"},
    }
    bot_digest = {
        "number": 30,
        "title": wm.DIGEST_TITLE,
        "body": "old",
        "url": "u",
        "labels": [],
        "author_association": "NONE",
        "user": {"login": "github-actions[bot]"},
    }
    trusted_guard = {
        "number": 31,
        "title": wm.FREEZE_TITLE,
        "body": "old",
        "url": "u",
        "labels": [],
        "author_association": "OWNER",
    }
    calls: list[tuple[str, ...]] = []

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[:1] == ("api",):
            if "actions/runs" in args[1]:
                return subprocess.CompletedProcess(
                    args, 0, json.dumps([{"workflow_runs": runs}]), ""
                )
            return subprocess.CompletedProcess(
                args,
                0,
                json.dumps([[external_digest, external_guard, bot_digest, trusted_guard]]),
                "",
            )
        return subprocess.CompletedProcess(args, 0, "[]", "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.delenv("DRY_RUN", raising=False)

    assert wm.main([]) == 0
    mutated = {a[:3] for a in calls if a[:2] in {("issue", "edit"), ("issue", "close")}}
    assert ("issue", "edit", "1") not in mutated
    assert ("issue", "edit", "2") not in mutated
    assert ("issue", "close", "2") not in mutated
    assert not [a for a in calls if a[:2] == ("issue", "create")]
    assert any(
        a[:3] == ("issue", "edit", "30") and "--add-label" in a for a in calls
    )
    assert any(a[:3] == ("issue", "edit", "31") for a in calls)
    assert any(a[:3] == ("issue", "close", "31") for a in calls)


def test_unfreeze_continues_when_remove_label_fails(monkeypatch: Any) -> None:
    wm = _load()
    now = datetime.now(UTC)
    runs = [_run(now - timedelta(hours=1), 5.0)]
    trusted_guard = {
        "number": 31,
        "title": wm.FREEZE_TITLE,
        "body": "old",
        "url": "u",
        "labels": [],
        "author_association": "OWNER",
    }
    calls: list[tuple[str, ...]] = []

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[:1] == ("api",):
            if "actions/runs" in args[1]:
                return subprocess.CompletedProcess(
                    args, 0, json.dumps([{"workflow_runs": runs}]), ""
                )
            return subprocess.CompletedProcess(
                args, 0, json.dumps([[trusted_guard]]), ""
            )
        if args[:3] == ("issue", "edit", "31") and "--remove-label" in args:
            # Removing an already-absent label returns non-zero in gh; must be best-effort.
            assert check is False
            return subprocess.CompletedProcess(args, 1, "", "label not found")
        return subprocess.CompletedProcess(args, 0, "[]", "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.delenv("DRY_RUN", raising=False)

    assert wm.main([]) == 0
    assert any(a[:3] == ("issue", "close", "31") for a in calls)
    assert ("workflow", "run", "scheduler.yml") in calls


def test_fetch_runs_paginates_full_month_and_7d_windows(monkeypatch: Any) -> None:
    wm = _load()
    calls: list[tuple[str, ...]] = []
    pages = [
        {
            "workflow_runs": [
                {
                    "id": 11,
                    "name": "Scheduler",
                    "status": "completed",
                    "conclusion": "success",
                    "created_at": "2026-12-20T00:00:00Z",
                    "updated_at": "2026-12-20T00:01:00Z",
                    "event": "schedule",
                }
            ]
        },
        {
            "workflow_runs": [
                {
                    "id": 12,
                    "name": "CI",
                    "status": "completed",
                    "conclusion": "failure",
                    "created_at": "2026-12-01T00:00:00Z",
                    "updated_at": "2026-12-01T00:02:00Z",
                    "event": "push",
                }
            ]
        },
    ]

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, json.dumps(pages), "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    runs = wm.fetch_runs("sooflee/homebar", datetime(2026, 12, 23, 12, 0, tzinfo=UTC))
    assert len(runs) == 2
    assert runs[0]["databaseId"] == 11 and runs[0]["workflowName"] == "Scheduler"
    assert runs[1]["createdAt"] == "2026-12-01T00:00:00Z"
    assert runs[1]["updatedAt"] == "2026-12-01T00:02:00Z"
    args = calls[0]
    assert args[0] == "api"
    assert "repos/sooflee/homebar/actions/runs" in args[1]
    assert "per_page=100" in args[1]
    assert "created=>=2026-12-01" in args[1]
    assert "--paginate" in args and "--slurp" in args

    # Early in a month, the 7d window starts before month start.
    calls.clear()
    wm.fetch_runs("sooflee/homebar", datetime(2027, 1, 2, 8, 0, tzinfo=UTC))
    assert "created=>=2026-12-26" in calls[0][1]


def test_nudge_scheduler_failure_is_non_fatal(monkeypatch: Any, capsys: Any) -> None:
    wm = _load()

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1, "", "HTTP 403")

    monkeypatch.setattr(wm, "gh", fake_gh)
    wm._nudge_scheduler("sooflee/homebar", dry_run=False)
    assert "scheduler nudge failed" in capsys.readouterr().err


def test_ops_metrics_workflow_definition() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert 'cron: "45 6 * * *"' in text
    assert "workflow_dispatch:" in text
    assert "group: ops-metrics" in text
    assert "cancel-in-progress: false" in text
    assert "contents: read" in text
    assert "issues: write" in text
    assert "pull-requests: read" in text
    assert "actions: write" in text
    assert "gh label create source:ops-metrics --color 0E8A16 --force || true" in text
    assert "gh label create ops:freeze --color B60205 --force || true" in text
    assert "python3 .github/scripts/workflow_metrics.py" in text
    assert "GH_TOKEN: ${{ github.token }}" in text
    assert "GITHUB_REPOSITORY: ${{ github.repository }}" in text
    assert "ISSUE_ASSIGNEE: ${{ vars.ISSUE_ASSIGNEE || 'sooflee' }}" in text
    for var in (
        "ACTIONS_MONTHLY_CAP",
        "ACTIONS_WARN_PCT",
        "ACTIONS_FREEZE_PCT",
        "FAILURE_RATE_ALERT_PCT",
        "MIN_RUNS",
        "STALE_NEEDS_HUMAN_HOURS",
        "BACKLOG_MAX_PENDING",
    ):
        assert f"{var}: ${{{{ vars.{var} }}}}" in text


def test_load_config_reads_threshold_env_overrides(monkeypatch: Any) -> None:
    wm = _load()
    monkeypatch.setenv("ACTIONS_MONTHLY_CAP", "1000")
    monkeypatch.setenv("ACTIONS_WARN_PCT", "70")
    monkeypatch.setenv("ACTIONS_FREEZE_PCT", "85")
    monkeypatch.setenv("FAILURE_RATE_ALERT_PCT", "25")
    monkeypatch.setenv("MIN_RUNS", "3")
    monkeypatch.setenv("STALE_NEEDS_HUMAN_HOURS", "12")
    monkeypatch.setenv("BACKLOG_MAX_PENDING", "9")
    config = wm.load_config()
    assert config["actions_monthly_cap"] == 1000.0
    assert config["actions_warn_pct"] == 70.0
    assert config["actions_freeze_pct"] == 85.0
    assert config["failure_rate_alert_pct"] == 25.0
    assert config["min_runs"] == 3
    assert config["stale_needs_human_hours"] == 12.0
    assert config["backlog_max_pending"] == 9

    # Invalid values fall back to defaults instead of crashing the daily job.
    monkeypatch.setenv("MIN_RUNS", "nope")
    assert wm.load_config()["min_runs"] == 5


def test_digest_includes_backlog_yield_generator_health_and_failures() -> None:
    wm = _load()
    now = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
    runs = [
        {
            "workflowName": "Idea scout",
            "status": "completed",
            "conclusion": "failure",
            "createdAt": _iso(now - timedelta(hours=2)),
            "updatedAt": _iso(now - timedelta(hours=2) + timedelta(minutes=2)),
        },
        {
            "workflowName": "Idea scout",
            "status": "completed",
            "conclusion": "success",
            "createdAt": _iso(now - timedelta(days=2)),
            "updatedAt": _iso(now - timedelta(days=2) + timedelta(minutes=2)),
        },
        {
            "workflowName": "UX simulation",
            "status": "completed",
            "conclusion": "success",
            "createdAt": _iso(now - timedelta(hours=3)),
            "updatedAt": _iso(now - timedelta(hours=3) + timedelta(minutes=5)),
        },
        {
            "workflowName": "CI",
            "status": "completed",
            "conclusion": "failure",
            "createdAt": _iso(now - timedelta(hours=1)),
            "updatedAt": _iso(now - timedelta(hours=1) + timedelta(minutes=1)),
        },
    ]
    issues = [
        {
            "number": 1,
            "state": "OPEN",
            "labels": [{"name": "idea"}, {"name": "source:scout"}],
            "createdAt": _iso(now - timedelta(hours=30)),
        },
        {
            "number": 2,
            "state": "OPEN",
            "labels": [{"name": "idea"}, {"name": "source:ux-sim"}],
            "createdAt": _iso(now - timedelta(hours=2)),
        },
        {
            "number": 3,
            "state": "CLOSED",
            "labels": [
                {"name": "idea"},
                {"name": "spec:approved"},
                {"name": "source:ux-sim"},
            ],
            "createdAt": _iso(now - timedelta(days=2)),
        },
        {
            "number": 4,
            "state": "CLOSED",
            "labels": [{"name": "idea"}, {"name": "idea:declined"}, {"name": "source:scout"}],
            "createdAt": _iso(now - timedelta(days=3)),
        },
    ]
    config = {**_config(), "backlog_max_pending": 2}
    report = wm.build_report(runs, [], [], now, config, all_issues=issues)
    assert report["backlog"]["pending"] == 2
    assert report["backlog"]["full"] is True
    assert report["backlog"]["oldest_pending_age_hours"] == 30.0
    assert any("Backlog review queue at cap" in alert for alert in report["alerts"])
    by_source = {row["source"]: row for row in report["generator_yield"]}
    assert by_source["source:scout"]["total"] == 2
    assert by_source["source:scout"]["declined"] == 1
    assert by_source["source:ux-sim"]["approved"] == 1
    assert by_source["source:ux-sim"]["closed_after_approval"] == 1
    health = {row["workflow"]: row for row in report["generators"]["generators"]}
    assert health["Idea scout"]["last_conclusion"] == "failure"
    assert health["Idea scout"]["failures_7d"] == 1
    assert health["UX simulation"]["last_conclusion"] == "success"
    failing = {row["workflow"]: row for row in report["generators"]["top_failing_workflows"]}
    assert failing["Idea scout"]["failures"] == 1
    assert failing["CI"]["failures"] == 1
    assert any("Generator `Idea scout`" in alert for alert in report["alerts"])

    body = wm.render_digest_body(report)
    assert "| Backlog pending / cap | 2 / 2" in body
    assert "### Generator yield (all time)" in body
    assert "| `source:ux-sim` |" in body
    assert "### Generator health" in body
    assert "### Top failing workflows (7d)" in body
    assert "Idea scout: 1 failed / 2 completed" in body


def test_fetch_all_issues_unwraps_pages_filters_prs_and_normalizes(monkeypatch: Any) -> None:
    wm = _load()
    calls: list[tuple[str, ...]] = []
    pages = [
        [
            {
                "number": 1,
                "title": "Idea",
                "state": "open",
                "labels": [{"name": "idea"}],
                "created_at": "2026-12-26T00:00:00Z",
                "closed_at": None,
                "html_url": "https://example.test/issues/1",
            },
            {"number": 2, "title": "PR", "pull_request": {}, "state": "open"},
        ],
        [
            {
                "number": 3,
                "title": "Closed spec",
                "state": "closed",
                "labels": [{"name": "spec:approved"}],
                "created_at": "2026-12-25T00:00:00Z",
                "closed_at": "2026-12-25T01:00:00Z",
                "html_url": "https://example.test/issues/3",
            }
        ],
    ]

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, json.dumps(pages), "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    issues = wm.fetch_all_issues("sooflee/homebar")
    assert [item["number"] for item in issues] == [1, 3]
    assert issues[0]["state"] == "OPEN"
    assert issues[1]["state"] == "CLOSED"
    assert issues[1]["closedAt"] == "2026-12-25T01:00:00Z"
    args = calls[0]
    assert args[0] == "api"
    assert "repos/sooflee/homebar/issues?state=all&per_page=100" in args[1]
    assert "--paginate" in args and "--slurp" in args


def test_all_issues_fetch_failure_does_not_block_freeze_guard(monkeypatch: Any) -> None:
    wm = _load()
    now = datetime.now(UTC)
    runs = [_run(now - timedelta(minutes=1), 1800.0)]
    calls: list[tuple[str, ...]] = []

    def fake_gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        if args[:1] == ("api",) and "actions/runs" in args[1]:
            return subprocess.CompletedProcess(args, 0, json.dumps([{"workflow_runs": runs}]), "")
        if args[:1] == ("api",) and "issues?state=all" in args[1]:
            return subprocess.CompletedProcess(args, 1, "", "HTTP 500")
        if args[:2] == ("issue", "create"):
            return subprocess.CompletedProcess(args, 0, "https://x/y/issues/99\n", "")
        return subprocess.CompletedProcess(args, 0, "[]", "")

    monkeypatch.setattr(wm, "gh", fake_gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "sooflee/homebar")
    monkeypatch.delenv("DRY_RUN", raising=False)
    assert wm.main([]) == 0
    creates = [args for args in calls if args[:2] == ("issue", "create")]
    assert any(wm.FREEZE_TITLE in args for args in creates)
