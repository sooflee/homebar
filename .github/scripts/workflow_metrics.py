#!/usr/bin/env python3
"""Daily ops metrics: workflow health digest, stale-work alerts, and Actions budget guard.

Reads completed workflow runs plus open issues/PRs via the ``gh`` CLI and:
  * summarizes the last 24h (and 7d) completed/failed runs, success rate, and Actions
    minutes,
  * summarizes month-to-date (UTC calendar month) run count and Actions minutes against
    ``ACTIONS_MONTHLY_CAP`` (default 2000) with warning (``ACTIONS_WARN_PCT``, default 75)
    and freeze (``ACTIONS_FREEZE_PCT``, default 90) thresholds,
  * reports open ``agent:needs-human`` issues (flagging any older than
    ``STALE_NEEDS_HUMAN_HOURS``, default 24) and open PRs with blocking labels,
  * upserts one open digest issue titled ``[ops] Workflow health digest`` labeled
    ``source:ops-metrics`` (never duplicates),
  * opens/updates one ``ops:freeze`` + ``priority:p0`` guard issue at/above the freeze
    threshold and nudges ``scheduler.yml``; removes ``ops:freeze``, closes the guard with a
    recovery comment, and nudges the scheduler again once usage drops below the threshold.

Usage:
  python3 .github/scripts/workflow_metrics.py [--dry-run]
Env: GH_TOKEN, GITHUB_REPOSITORY; optional ACTIONS_MONTHLY_CAP, ACTIONS_WARN_PCT,
     ACTIONS_FREEZE_PCT, FAILURE_RATE_ALERT_PCT (default 40), MIN_RUNS (default 5),
     STALE_NEEDS_HUMAN_HOURS (default 24), DRY_RUN=1.
``--dry-run`` prints the summary and planned actions and performs no GitHub mutations.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
from backlog_quality import backlog_limit as _backlog_limit  # noqa: E402
from backlog_quality import backlog_snapshot  # noqa: E402

DIGEST_TITLE = "[ops] Workflow health digest"
DIGEST_LABEL = "source:ops-metrics"
FREEZE_TITLE = "[ops] Actions budget guard — builds paused"
FREEZE_LABEL = "ops:freeze"
FREEZE_PRIORITY_LABEL = "priority:p0"
BLOCKING_PR_LABELS = {
    "needs-revision",
    "needs-goal-confirmation",
    "blocked:conflict",
    "blocked:dependency",
}
# Trusted-author guard for public repos: only issues from the owner, members,
# collaborators, or repo automation may be edited/labeled/closed by title.
TRUSTED_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}
TRUSTED_AUTOMATION_LOGINS = {"github-actions[bot]"}
DEFAULT_ACTIONS_MONTHLY_CAP = 2000.0
DEFAULT_ACTIONS_WARN_PCT = 75.0
DEFAULT_ACTIONS_FREEZE_PCT = 90.0
DEFAULT_FAILURE_RATE_ALERT_PCT = 40.0
DEFAULT_MIN_RUNS = 5
DEFAULT_STALE_NEEDS_HUMAN_HOURS = 24.0
DEFAULT_BACKLOG_MAX_PENDING = 15
GENERATOR_WORKFLOWS = (
    "Idea scout",
    "UX simulation",
    "User simulation",
    "Production persona audit",
    "Security audit",
    "Error monitor",
    "Security scan",
    "Live smoke",
    "Flake check",
    "Scoped red team",
)


def _norm_now(now: datetime) -> datetime:
    return now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)


def parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _conclusion(run: dict[str, Any]) -> str:
    return str(run.get("conclusion") or "").strip().lower()


def run_minutes(run: dict[str, Any]) -> float:
    """Actions minutes for a completed non-skipped run (updatedAt - createdAt)."""
    if str(run.get("status") or "").strip().lower() != "completed":
        return 0.0
    if _conclusion(run) == "skipped":
        return 0.0
    created = parse_ts(run.get("createdAt"))
    updated = parse_ts(run.get("updatedAt"))
    if created is None or updated is None or updated < created:
        return 0.0
    return (updated - created).total_seconds() / 60.0


def _run_ts(run: dict[str, Any]) -> datetime | None:
    return parse_ts(run.get("createdAt")) or parse_ts(run.get("updatedAt"))


def _completed_runs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        run
        for run in runs
        if isinstance(run, dict) and str(run.get("status") or "").strip().lower() == "completed"
    ]


def _completed_between(
    runs: list[dict[str, Any]], start: datetime, end: datetime
) -> list[dict[str, Any]]:
    return [
        run
        for run in _completed_runs(runs)
        if (ts := _run_ts(run)) is not None and start <= ts <= end
    ]


def summarize_window(runs: list[dict[str, Any]], now: datetime, hours: int) -> dict[str, Any]:
    """Metrics for completed runs whose start falls in the trailing UTC window."""
    now = _norm_now(now)
    in_window = _completed_between(runs, now - timedelta(hours=hours), now)
    counted = [run for run in in_window if _conclusion(run) != "skipped"]
    success = sum(1 for run in counted if _conclusion(run) == "success")
    failed = sum(1 for run in counted if _conclusion(run) not in {"success", "neutral"})
    denominator = success + failed
    minutes = sum(run_minutes(run) for run in in_window)
    return {
        "completed_runs": len(in_window),
        # Denominator of the success/failure rates: skipped and neutral runs are excluded.
        "counted_runs": denominator,
        "failed_runs": failed,
        "success_rate_pct": round(success / denominator * 100.0, 1) if denominator else 0.0,
        "failure_rate_pct": round(failed / denominator * 100.0, 1) if denominator else 0.0,
        "actions_minutes": round(minutes, 1),
    }


def summarize_month(runs: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """Completed run count and Actions minutes for the current UTC calendar month."""
    now = _norm_now(now)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    in_month = _completed_between(runs, month_start, now)
    counted = [run for run in in_month if _conclusion(run) != "skipped"]
    minutes = sum(run_minutes(run) for run in in_month)
    # Same definition as summarize_window(): completed_runs counts all completed runs
    # (including skipped); counted_runs excludes skipped/neutral for rate denominators.
    return {
        "completed_runs": len(in_month),
        "counted_runs": len(counted),
        "actions_minutes": round(minutes, 1),
    }


def issue_age_hours(issue: dict[str, Any], now: datetime) -> float | None:
    created = parse_ts(issue.get("createdAt") or issue.get("created_at"))
    if created is None:
        return None
    return max(0.0, (_norm_now(now) - created).total_seconds() / 3600.0)


def summarize_needs_human(
    issues: list[dict[str, Any]], now: datetime, stale_hours: float
) -> dict[str, Any]:
    ages: list[float] = []
    stale: list[dict[str, Any]] = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        age = issue_age_hours(issue, now)
        if age is not None:
            ages.append(age)
        if age is not None and age > stale_hours:
            stale.append(
                {
                    "number": issue.get("number"),
                    "title": issue.get("title") or "",
                    "age_hours": round(age, 1),
                }
            )
    stale.sort(key=lambda item: (-item["age_hours"], int(item.get("number") or 0)))
    return {
        "count": len(issues),
        "oldest_age_hours": round(max(ages), 1) if ages else None,
        "stale": stale,
    }


def _label_names(labels: Any) -> set[str]:
    names: set[str] = set()
    for label in labels or []:
        name = label.get("name") if isinstance(label, dict) else label
        if name:
            names.add(str(name))
    return names


def summarize_prs(prs: list[dict[str, Any]]) -> dict[str, int]:
    blocking = sum(
        1
        for pr in prs
        if isinstance(pr, dict) and _label_names(pr.get("labels")) & BLOCKING_PR_LABELS
    )
    return {"open": len([pr for pr in prs if isinstance(pr, dict)]), "blocking": blocking}


def summarize_backlog(issues: list[dict[str, Any]], now: datetime, limit: int) -> dict[str, Any]:
    """Human-review backlog snapshot and oldest pending item age."""
    now = _norm_now(now)
    snap = backlog_snapshot(issues, env={"BACKLOG_MAX_PENDING": str(limit)})
    ages = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        labels = _label_names(issue.get("labels"))
        if issue.get("state", "OPEN").upper() not in {"OPEN", "OPENED"}:
            continue
        if "idea:declined" in labels or "spec:approved" in labels:
            continue
        if "spec:ready-for-review" not in labels and "idea" not in labels:
            continue
        created = parse_ts(issue.get("createdAt") or issue.get("created_at"))
        if created is not None:
            ages.append(max(0.0, (now - created).total_seconds() / 3600.0))
    snap["oldest_pending_age_hours"] = round(max(ages), 1) if ages else None
    return snap


def summarize_generator_yield(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Generated-issue yield per source label (all states)."""
    sources: dict[str, dict[str, Any]] = {}
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        labels = _label_names(issue.get("labels"))
        srcs = sorted(label for label in labels if label.startswith("source:"))
        if not srcs:
            continue
        state = str(issue.get("state") or "OPEN").upper()
        approved = "spec:approved" in labels
        declined = "idea:declined" in labels
        for source in srcs:
            entry = sources.setdefault(
                source,
                {
                    "source": source,
                    "total": 0,
                    "open": 0,
                    "approved": 0,
                    "declined": 0,
                    "closed": 0,
                    "closed_after_approval": 0,
                },
            )
            entry["total"] += 1
            if state in {"OPEN", "OPENED"}:
                entry["open"] += 1
            else:
                entry["closed"] += 1
                if approved:
                    entry["closed_after_approval"] += 1
            if approved:
                entry["approved"] += 1
            if declined:
                entry["declined"] += 1
    return sorted(sources.values(), key=lambda item: (-item["total"], item["source"]))


def summarize_generators(runs: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """Latest run status + 7d failure count per backlog generator workflow."""
    now = _norm_now(now)
    week_start = now - timedelta(days=7)
    completed = _completed_runs(runs)
    health: list[dict[str, Any]] = []
    for workflow in GENERATOR_WORKFLOWS:
        wf_runs = [
            run
            for run in completed
            if str(run.get("workflowName") or "") == workflow
        ]
        wf_runs.sort(key=lambda run: _run_ts(run) or datetime.min.replace(tzinfo=UTC))
        latest = wf_runs[-1] if wf_runs else None
        week = [
            run
            for run in wf_runs
            if (ts := _run_ts(run)) is not None and week_start <= ts <= now
        ]
        failed_7d = sum(
            1
            for run in week
            if _conclusion(run) not in {"success", "skipped", "neutral"}
        )
        health.append(
            {
                "workflow": workflow,
                "last_conclusion": _conclusion(latest) if latest else "",
                "last_status": str(latest.get("status") or "") if latest else "",
                "last_at": (
                    (_run_ts(latest) or datetime.min.replace(tzinfo=UTC)).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    )
                    if latest and _run_ts(latest)
                    else ""
                ),
                "failures_7d": failed_7d,
                "runs_7d": len(week),
            }
        )
    failing: dict[str, dict[str, int]] = {}
    for run in completed:
        ts = _run_ts(run)
        if ts is None or not (week_start <= ts <= now):
            continue
        if _conclusion(run) in {"success", "skipped", "neutral"}:
            continue
        name = str(run.get("workflowName") or "unknown")
        entry = failing.setdefault(name, {"workflow": name, "failures": 0, "total": 0})
        entry["failures"] += 1
    for run in completed:
        ts = _run_ts(run)
        if ts is None or not (week_start <= ts <= now):
            continue
        name = str(run.get("workflowName") or "unknown")
        if name in failing:
            failing[name]["total"] += 1
    top_failing = sorted(
        failing.values(), key=lambda item: (-item["failures"], item["workflow"])
    )[:5]
    return {"generators": health, "top_failing_workflows": top_failing}


def budget_status(month_minutes: float, cap: float, warn_pct: float, freeze_pct: float) -> str:
    if cap <= 0:
        return "ok"
    pct = month_minutes / cap * 100.0
    if pct >= freeze_pct:
        return "freeze"
    if pct >= warn_pct:
        return "warn"
    return "ok"


def build_alerts(report: dict[str, Any], config: dict[str, Any]) -> list[str]:
    alerts: list[str] = []
    day = report["last_24h"]
    if (
        day["counted_runs"] >= int(config["min_runs"])
        and day["failure_rate_pct"] >= float(config["failure_rate_alert_pct"])
    ):
        alerts.append(
            f"Failure rate {day['failure_rate_pct']:.1f}% in the last 24h "
            f"({day['failed_runs']} failed / {day['counted_runs']} counted runs, "
            f"threshold {float(config['failure_rate_alert_pct']):.0f}%)."
        )
    month = report["month_to_date"]
    status = month["budget_status"]
    if status == "freeze":
        alerts.append(
            f"Actions budget freeze: {month['actions_minutes']:.1f} / "
            f"{month['cap']:.0f} minutes ({month['usage_pct']:.1f}% >= "
            f"{month['freeze_pct']:.0f}%)."
        )
    elif status == "warn":
        alerts.append(
            f"Actions usage warning: {month['actions_minutes']:.1f} / "
            f"{month['cap']:.0f} minutes ({month['usage_pct']:.1f}% >= "
            f"{month['warn_pct']:.0f}%)."
        )
    for item in report["needs_human"]["stale"]:
        alerts.append(
            f"Stale `agent:needs-human`: #{item['number']} open {item['age_hours']:.1f}h "
            f"(threshold {float(config['stale_needs_human_hours']):.0f}h)."
        )
    backlog = report.get("backlog") or {}
    if backlog.get("full"):
        alerts.append(
            f"Backlog review queue at cap: {backlog['pending']}/{backlog['limit']} pending "
            "ideas/specs — generators pause filing until you triage."
        )
    for item in (report.get("generators") or {}).get("generators", []):
        if item.get("last_conclusion") and item["last_conclusion"] not in {
            "success",
            "skipped",
            "neutral",
        }:
            alerts.append(
                f"Generator `{item['workflow']}` last completed run was "
                f"`{item['last_conclusion']}` ({item.get('last_at') or 'unknown time'})."
            )
    return alerts


def build_report(
    runs: list[dict[str, Any]],
    needs_human_issues: list[dict[str, Any]],
    prs: list[dict[str, Any]],
    now: datetime,
    config: dict[str, Any],
    all_issues: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    now = _norm_now(now)
    month = summarize_month(runs, now)
    cap = float(config["actions_monthly_cap"])
    warn_pct = float(config["actions_warn_pct"])
    freeze_pct = float(config["actions_freeze_pct"])
    usage_pct = round(month["actions_minutes"] / cap * 100.0, 1) if cap > 0 else 0.0
    issues = all_issues or []
    limit = int(config.get("backlog_max_pending") or _backlog_limit())
    report: dict[str, Any] = {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last_24h": summarize_window(runs, now, 24),
        "last_7d": summarize_window(runs, now, 24 * 7),
        "month_to_date": {
            **month,
            "cap": cap,
            "usage_pct": usage_pct,
            "warn_pct": warn_pct,
            "freeze_pct": freeze_pct,
            "budget_status": budget_status(month["actions_minutes"], cap, warn_pct, freeze_pct),
        },
        "needs_human": summarize_needs_human(
            needs_human_issues, now, float(config["stale_needs_human_hours"])
        ),
        "prs": summarize_prs(prs),
        "backlog": summarize_backlog(issues, now, limit),
        "generator_yield": summarize_generator_yield(issues),
        "generators": summarize_generators(runs, now),
    }
    report["alerts"] = build_alerts(report, config)
    return report


def _fmt_oldest(report: dict[str, Any]) -> str:
    oldest = report["needs_human"]["oldest_age_hours"]
    return f"{oldest:.1f}h" if oldest is not None else "unknown"


def render_digest_body(report: dict[str, Any]) -> str:
    day = report["last_24h"]
    week = report["last_7d"]
    month = report["month_to_date"]
    needs_human = report["needs_human"]
    prs = report["prs"]
    lines = [
        "<!-- homebar-ops-metrics-digest -->",
        "## Workflow health digest",
        "",
        f"Generated `{report['generated_at']}` (UTC) by the daily `Ops metrics` workflow.",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Last 24h completed runs | {day['completed_runs']} |",
        f"| Last 24h failed runs | {day['failed_runs']} |",
        f"| Last 24h success rate | {day['success_rate_pct']:.1f}% |",
        f"| Last 24h Actions minutes | {day['actions_minutes']:.1f} |",
        f"| Last 7d completed runs | {week['completed_runs']} |",
        f"| Last 7d failure rate | {week['failure_rate_pct']:.1f}% |",
        f"| Month-to-date completed runs | {month['completed_runs']} |",
        f"| Month-to-date Actions minutes | {month['actions_minutes']:.1f} / "
        f"{month['cap']:.0f} ({month['usage_pct']:.1f}%) |",
        f"| Open `agent:needs-human` issues | {needs_human['count']} "
        f"(oldest {_fmt_oldest(report)}) |",
        f"| Open PRs | {prs['open']} (blocking: {prs['blocking']}) |",
    ]
    backlog = report.get("backlog") or {}
    if backlog:
        oldest = backlog.get("oldest_pending_age_hours")
        oldest_text = f"{oldest:.1f}h" if oldest is not None else "—"
        lines += [
            f"| Backlog pending / cap | {backlog['pending']} / {backlog['limit']} "
            f"({backlog['raw_ideas']} raw ideas, {backlog['specs_waiting']} specs waiting; "
            f"oldest {oldest_text}) |",
        ]
    lines += ["", "### Alerts", ""]
    if report["alerts"]:
        lines.extend(f"- {alert}" for alert in report["alerts"])
    else:
        lines.append("No alerts.")

    yield_rows = report.get("generator_yield") or []
    if yield_rows:
        lines += [
            "",
            "### Generator yield (all time)",
            "",
            "| Source | Total | Open | Approved | Closed after approval | Declined |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for row in yield_rows:
            lines.append(
                f"| `{row['source']}` | {row['total']} | {row['open']} | {row['approved']} | "
                f"{row['closed_after_approval']} | {row['declined']} |"
            )

    generators = report.get("generators") or {}
    health = generators.get("generators") or []
    if health:
        lines += [
            "",
            "### Generator health",
            "",
            "| Generator | Last run | 7d failures / runs |",
            "| --- | --- | --- |",
        ]
        for row in health:
            last = row.get("last_conclusion") or "never"
            lines.append(
                f"| {row['workflow']} | {last} | {row['failures_7d']} / {row['runs_7d']} |"
            )
    top_failing = generators.get("top_failing_workflows") or []
    if top_failing:
        lines += ["", "### Top failing workflows (7d)", ""]
        lines += [
            f"- {row['workflow']}: {row['failures']} failed / {row['total']} completed"
            for row in top_failing
        ]

    lines.extend(
        [
            "",
            "_Auto-maintained by `.github/scripts/workflow_metrics.py`; updated in place on "
            "each run._",
        ]
    )
    return "\n".join(lines) + "\n"


def render_freeze_body(report: dict[str, Any]) -> str:
    month = report["month_to_date"]
    lines = [
        "<!-- homebar-ops-metrics-freeze -->",
        "## Actions budget guard — builds paused",
        "",
        f"Monthly GitHub Actions usage reached {month['actions_minutes']:.1f} / "
        f"{month['cap']:.0f} minutes ({month['usage_pct']:.1f}%), at or above the "
        f"{month['freeze_pct']:.0f}% freeze threshold.",
        "",
        f"- Month-to-date completed runs: {month['completed_runs']}",
        f"- Generated: `{report['generated_at']}` (UTC)",
        "",
        "Scheduler dispatch is paused while this issue is open and labeled `ops:freeze`.",
        "When usage drops below the threshold (for example in a new UTC month), the daily",
        "`Ops metrics` workflow removes the label, closes this issue with a recovery note,",
        "and nudges the scheduler. A human can also resume by closing this issue or",
        "removing `ops:freeze`.",
    ]
    return "\n".join(lines) + "\n"


def is_trusted_issue(issue: dict[str, Any]) -> bool:
    association = str(
        issue.get("author_association") or issue.get("authorAssociation") or ""
    ).upper()
    if association in TRUSTED_ASSOCIATIONS:
        return True
    author = issue.get("author")
    login = author.get("login") if isinstance(author, dict) else str(author or "")
    return login in TRUSTED_AUTOMATION_LOGINS


def _select_issue_by_title(
    issues: list[dict[str, Any]], title: str
) -> dict[str, Any] | None:
    matches = [
        issue
        for issue in issues
        if isinstance(issue, dict) and str(issue.get("title") or "").strip() == title
    ]
    return min(matches, key=lambda issue: int(issue.get("number") or 0)) if matches else None


def select_digest_issue(issues: list[dict[str, Any]]) -> dict[str, Any] | None:
    return _select_issue_by_title(issues, DIGEST_TITLE)


def select_freeze_issue(issues: list[dict[str, Any]]) -> dict[str, Any] | None:
    return _select_issue_by_title(issues, FREEZE_TITLE)


def digest_plan(report: dict[str, Any], existing: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "action": "update" if existing else "create",
        "issue": existing,
        "body": render_digest_body(report),
    }


def freeze_plan(report: dict[str, Any], existing: dict[str, Any] | None) -> dict[str, Any]:
    if report["month_to_date"]["budget_status"] == "freeze":
        action = "update" if existing else "create"
    else:
        action = "unfreeze" if existing else "none"
    return {"action": action, "issue": existing, "body": render_freeze_body(report)}


def load_config(env: dict[str, str] | None = None) -> dict[str, Any]:
    source = os.environ if env is None else env

    def _float(key: str, default: float) -> float:
        try:
            value = float(source.get(key, default))
        except (TypeError, ValueError):
            return default
        return value if value > 0 else default

    def _int(key: str, default: int) -> int:
        try:
            value = int(source.get(key, default))
        except (TypeError, ValueError):
            return default
        return value if value > 0 else default

    return {
        "actions_monthly_cap": _float("ACTIONS_MONTHLY_CAP", DEFAULT_ACTIONS_MONTHLY_CAP),
        "actions_warn_pct": _float("ACTIONS_WARN_PCT", DEFAULT_ACTIONS_WARN_PCT),
        "actions_freeze_pct": _float("ACTIONS_FREEZE_PCT", DEFAULT_ACTIONS_FREEZE_PCT),
        "failure_rate_alert_pct": _float(
            "FAILURE_RATE_ALERT_PCT", DEFAULT_FAILURE_RATE_ALERT_PCT
        ),
        "min_runs": _int("MIN_RUNS", DEFAULT_MIN_RUNS),
        "stale_needs_human_hours": _float(
            "STALE_NEEDS_HUMAN_HOURS", DEFAULT_STALE_NEEDS_HUMAN_HOURS
        ),
        "backlog_max_pending": _int("BACKLOG_MAX_PENDING", DEFAULT_BACKLOG_MAX_PENDING),
    }


def gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    argv = ["gh", *args]
    if not args or args[0] != "api":
        argv.extend(["--repo", repo])
    proc = subprocess.run(argv, capture_output=True, text=True, check=False)
    if check and proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip())
    return proc


def gh_json(repo: str, *args: str) -> Any:
    out = gh(repo, *args).stdout
    return json.loads(out) if out.strip() else []


def _with_body_file(repo: str, body: str, *args: str) -> subprocess.CompletedProcess[str]:
    path = ""
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as handle:
        handle.write(body)
        path = handle.name
    try:
        return gh(repo, *args, "--body-file", path)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)


def _runs_since(now: datetime) -> datetime:
    now = _norm_now(now)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return min(month_start, now - timedelta(days=7))


def fetch_runs(repo: str, now: datetime) -> list[dict[str, Any]]:
    """Fetch all runs covering the 7d and month-to-date windows via paginated REST."""
    since = _runs_since(now).strftime("%Y-%m-%d")
    out = gh(
        repo,
        "api",
        f"repos/{repo}/actions/runs?per_page=100&created=>={since}",
        "--paginate",
        "--slurp",
    ).stdout
    pages = json.loads(out) if out.strip() else []
    if isinstance(pages, dict):
        pages = [pages]
    runs: list[dict[str, Any]] = []
    for page in pages if isinstance(pages, list) else []:
        items = page.get("workflow_runs") or [] if isinstance(page, dict) else page
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            runs.append(
                {
                    "databaseId": item.get("databaseId", item.get("id")),
                    "workflowName": item.get("workflowName", item.get("name", "")),
                    "status": item.get("status", ""),
                    "conclusion": item.get("conclusion", ""),
                    "createdAt": item.get("createdAt", item.get("created_at")),
                    "updatedAt": item.get("updatedAt", item.get("updated_at")),
                    "event": item.get("event", ""),
                }
            )
    return runs


def fetch_open_issues(repo: str) -> list[dict[str, Any]]:
    """Open trusted issues via REST (includes author_association for the trust guard)."""
    out = gh(
        repo,
        "api",
        f"repos/{repo}/issues?state=open&per_page=100",
        "--paginate",
        "--slurp",
    ).stdout
    pages = json.loads(out) if out.strip() else []
    if isinstance(pages, dict):
        pages = [pages]
    issues: list[dict[str, Any]] = []
    for page in pages if isinstance(pages, list) else []:
        items = page if isinstance(page, list) else (
            page.get("issues") or [] if isinstance(page, dict) else []
        )
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or item.get("pull_request"):
                continue
            issue = {
                "number": item.get("number"),
                "title": item.get("title") or "",
                "body": item.get("body") or "",
                "url": item.get("html_url") or item.get("url") or "",
                "labels": item.get("labels") or [],
                "author_association": item.get("author_association") or "",
                "author": item.get("user") or item.get("author") or {},
            }
            if is_trusted_issue(issue):
                issues.append(issue)
    return issues


def fetch_all_issues(repo: str) -> list[dict[str, Any]]:
    """All issues (open + closed) with labels/state/timestamps for backlog + yield metrics."""
    out = gh(
        repo,
        "api",
        f"repos/{repo}/issues?state=all&per_page=100",
        "--paginate",
        "--slurp",
    ).stdout
    pages = json.loads(out) if out.strip() else []
    if isinstance(pages, dict):
        pages = [pages]
    issues: list[dict[str, Any]] = []
    for page in pages if isinstance(pages, list) else []:
        items = page if isinstance(page, list) else (
            page.get("issues") or [] if isinstance(page, dict) else []
        )
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or item.get("pull_request"):
                continue
            issues.append(
                {
                    "number": item.get("number"),
                    "title": item.get("title") or "",
                    "state": str(item.get("state") or "open").upper(),
                    "labels": item.get("labels") or [],
                    "createdAt": item.get("created_at"),
                    "closedAt": item.get("closed_at"),
                    "url": item.get("html_url") or item.get("url") or "",
                }
            )
    return issues


def _nudge_scheduler(repo: str, dry_run: bool) -> None:
    if dry_run:
        print("[dry-run] would nudge scheduler: gh workflow run scheduler.yml")
        return
    proc = gh(repo, "workflow", "run", "scheduler.yml", check=False)
    if proc.returncode != 0:
        print(
            f"ops-metrics: scheduler nudge failed: {proc.stderr.strip() or proc.stdout.strip()}",
            file=sys.stderr,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Print only; no mutations")
    args = parser.parse_args(argv)
    dry_run = args.dry_run or os.environ.get("DRY_RUN") == "1"
    repo = os.environ.get("GITHUB_REPOSITORY") or os.environ.get("GH_REPO") or ""
    if not repo:
        print("ops-metrics: GITHUB_REPOSITORY must be set", file=sys.stderr)
        return 2

    config = load_config()
    now = datetime.now(UTC)
    runs = fetch_runs(repo, now)
    needs_human_issues = gh_json(
        repo,
        "issue",
        "list",
        "--state",
        "open",
        "--label",
        "agent:needs-human",
        "--limit",
        "200",
        "--json",
        "number,title,createdAt,url",
    ) or []
    prs = gh_json(
        repo,
        "pr",
        "list",
        "--state",
        "open",
        "--limit",
        "100",
        "--json",
        "number,title,labels,createdAt",
    ) or []
    # Match the digest and budget guard by exact title among trusted open issues,
    # independent of their current labels: a human can remove ops:freeze from the guard
    # (or source:ops-metrics from the digest) to resume, and unrelated issues may carry
    # ops:freeze to pause builds; neither should duplicate or mutate an unrelated issue.
    # Untrusted external issues are excluded even if retitled to match (public repo).
    open_issues = fetch_open_issues(repo)
    all_issues = fetch_all_issues(repo)
    assignee = os.environ.get("ISSUE_ASSIGNEE", "sooflee").strip() or "sooflee"

    report = build_report(runs, needs_human_issues, prs, now, config, all_issues=all_issues)
    day = report["last_24h"]
    month = report["month_to_date"]
    needs_human = report["needs_human"]
    prs_summary = report["prs"]
    print(
        f"ops-metrics: 24h completed={day['completed_runs']} failed={day['failed_runs']} "
        f"success={day['success_rate_pct']:.1f}% minutes={day['actions_minutes']:.1f}; "
        f"7d failure={report['last_7d']['failure_rate_pct']:.1f}%; "
        f"month runs={month['completed_runs']} minutes={month['actions_minutes']:.1f}/"
        f"{month['cap']:.0f} ({month['usage_pct']:.1f}%, {month['budget_status']}); "
        f"needs-human={needs_human['count']} stale={len(needs_human['stale'])}; "
        f"prs={prs_summary['open']} blocking={prs_summary['blocking']}; "
        f"backlog={report['backlog']['pending']}/{report['backlog']['limit']} "
        f"yield_sources={len(report['generator_yield'])}; "
        f"alerts={len(report['alerts'])}"
    )
    for alert in report["alerts"]:
        print(f"ops-metrics: ALERT {alert}")

    existing_digest = select_digest_issue(open_issues)
    existing_freeze = select_freeze_issue(open_issues)
    d_plan = digest_plan(report, existing_digest)
    f_plan = freeze_plan(report, existing_freeze)

    if dry_run:
        target = f"#{existing_digest['number']}" if existing_digest else "new issue"
        print(f"[dry-run] digest: would {d_plan['action']} {target} ({DIGEST_TITLE})")
        f_target = f"#{existing_freeze['number']}" if existing_freeze else "new issue"
        print(f"[dry-run] freeze: would {f_plan['action']} {f_target}")
        if f_plan["action"] != "none":
            _nudge_scheduler(repo, dry_run=True)
        return 0

    # Safety-critical budget guard runs before the digest so a digest write failure can
    # never prevent a freeze/unfreeze from taking effect or block the scheduler nudge.
    freeze_action = f_plan["action"]
    if freeze_action == "create":
        proc = _with_body_file(
            repo,
            f_plan["body"],
            "issue",
            "create",
            "--title",
            FREEZE_TITLE,
            "--label",
            FREEZE_LABEL,
            "--label",
            FREEZE_PRIORITY_LABEL,
            "--assignee",
            assignee,
        )
        url = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
        print(f"ops-metrics: created actions budget guard issue {url}")
        _nudge_scheduler(repo, dry_run=False)
    elif freeze_action == "update":
        number = existing_freeze["number"]
        _with_body_file(
            repo,
            f_plan["body"],
            "issue",
            "edit",
            str(number),
            "--add-label",
            FREEZE_LABEL,
            "--add-label",
            FREEZE_PRIORITY_LABEL,
        )
        print(f"ops-metrics: updated actions budget guard issue #{number}")
        _nudge_scheduler(repo, dry_run=False)
    elif freeze_action == "unfreeze":
        number = existing_freeze["number"]
        # Best-effort: removing an already-absent label can return non-zero, which must
        # not abort closing the guard or nudging the scheduler.
        gh(repo, "issue", "edit", str(number), "--remove-label", FREEZE_LABEL, check=False)
        gh(
            repo,
            "issue",
            "close",
            str(number),
            "--comment",
            "Actions usage is back below the freeze threshold; removing `ops:freeze` "
            "and resuming scheduler dispatch.",
        )
        print(f"ops-metrics: unfroze and closed actions budget guard issue #{number}")
        _nudge_scheduler(repo, dry_run=False)

    try:
        if existing_digest is None:
            proc = _with_body_file(
                repo,
                d_plan["body"],
                "issue",
                "create",
                "--title",
                DIGEST_TITLE,
                "--label",
                DIGEST_LABEL,
                "--assignee",
                assignee,
            )
            url = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
            print(f"ops-metrics: created digest issue {url}")
        else:
            number = existing_digest["number"]
            _with_body_file(
                repo,
                d_plan["body"],
                "issue",
                "edit",
                str(number),
                "--add-label",
                DIGEST_LABEL,
            )
            print(f"ops-metrics: updated digest issue #{number}")
    except (RuntimeError, OSError) as exc:
        print(f"ops-metrics: warning: digest update failed: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
