"""Group recently captured errors and build a deduped GitHub issue plan.

Read-only, stdlib-only helper for ``.github/workflows/error-monitor.yml``. It reads
``wrangler d1 execute --json`` rows (``client_errors`` today, future ``server_errors`` rows
share the shape), groups them by ``(error_name, route)`` over a trailing window, redacts
secrets/PII, and emits create/comment actions keyed by a hidden fingerprint marker.

Usage:
    python3 scripts/error_digest.py --rows rows.json [--issues issues.json] \
        [--output plan.json] [--now 2026-12-21T12:00:00Z] [--window-hours 24]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
GUEST_TOKEN_RE = re.compile(r"guest_token=[^&\s\"']*", re.IGNORECASE)
BEARER_RE = re.compile(r"Bearer\s+\S+", re.IGNORECASE)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
HEX_RE = re.compile(r"\b[a-fA-F0-9]{32,}\b")
MARKER_RE = re.compile(r"<!-- error-monitor:fingerprint=([0-9a-f]{16}) -->")

ISSUE_LABELS = ["bug", "lane:bug", "source:error-monitor"]


def sanitize_route(route: str) -> str:
    """Strip query/fragment/whitespace from a route, defaulting to ``/``."""
    path = (route or "").split("?", 1)[0].split("#", 1)[0].strip()
    return path or "/"


def fingerprint(error_name: str, route: str) -> str:
    """Stable 16-hex-char fingerprint for an ``(error_name, route)`` pair."""
    material = f"{error_name}\0{sanitize_route(route)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def redact(text: str, max_chars: int = 200) -> str:
    """Redact tokens/emails/long hex IDs, collapse whitespace, and bound the length."""
    if not text:
        return ""
    out = str(text)
    out = GUEST_TOKEN_RE.sub("guest_token=[redacted]", out)
    out = BEARER_RE.sub("Bearer [redacted]", out)
    out = EMAIL_RE.sub("[email]", out)
    out = HEX_RE.sub("[redacted]", out)
    out = re.sub(r"\s+", " ", out).strip()
    if len(out) > max_chars:
        out = out[:max_chars] + "..."
    return out


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not TIMESTAMP_RE.match(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def _parse_now(now: str | datetime) -> datetime:
    if isinstance(now, datetime):
        return now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    parsed = _parse_timestamp(now)
    if parsed is not None:
        return parsed
    try:
        parsed = datetime.fromisoformat(str(now).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"invalid timestamp: {now!r}") from exc
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _format_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _flatten_rows(raw: Any) -> list[Any]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        if isinstance(raw.get("results"), list):
            return list(raw["results"])
        return [raw]
    if isinstance(raw, list):
        flattened: list[Any] = []
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("results"), list):
                flattened.extend(item["results"])
            else:
                flattened.append(item)
        return flattened
    return []


def normalize_rows(raw: Any) -> list[dict[str, str]]:
    """Normalize plain or ``wrangler d1 execute --json`` rows; skip malformed rows."""
    rows: list[dict[str, str]] = []
    for item in _flatten_rows(raw):
        if not isinstance(item, dict):
            continue
        route = item.get("route")
        error_name = item.get("error_name")
        created_at = item.get("created_at")
        if not isinstance(route, str) or not route.strip():
            continue
        if not isinstance(error_name, str) or not error_name.strip():
            continue
        if _parse_timestamp(created_at) is None:
            continue
        message = item.get("error_message")
        source = item.get("source")
        rows.append(
            {
                "route": sanitize_route(route),
                "error_name": error_name.strip(),
                "error_message": message if isinstance(message, str) else "",
                "created_at": created_at,
                "source": source.strip()
                if isinstance(source, str) and source.strip()
                else "client",
            }
        )
    return rows


def group_errors(
    rows: Any, now: str | datetime, window_hours: int = 24
) -> list[dict[str, Any]]:
    """Group rows within the trailing window by fingerprint, sorted deterministically."""
    now_dt = _parse_now(now)
    cutoff = now_dt - timedelta(hours=window_hours)
    grouped: dict[str, dict[str, Any]] = {}
    for row in normalize_rows(rows):
        created_dt = _parse_timestamp(row["created_at"])
        if created_dt is None or created_dt < cutoff:
            continue
        fp = fingerprint(row["error_name"], row["route"])
        group = grouped.get(fp)
        if group is None:
            group = {
                "fingerprint": fp,
                "source": row["source"],
                "route": row["route"],
                "error_name": row["error_name"],
                "count": 0,
                "first_seen": row["created_at"],
                "last_seen": row["created_at"],
                "sample_message": "",
                "_first_dt": created_dt,
                "_last_dt": created_dt,
                "_sample_dt": None,
            }
            grouped[fp] = group
        group["count"] += 1
        if created_dt < group["_first_dt"]:
            group["_first_dt"] = created_dt
            group["first_seen"] = row["created_at"]
        if created_dt >= group["_last_dt"]:
            group["_last_dt"] = created_dt
            group["last_seen"] = row["created_at"]
            group["source"] = row["source"]
        message = row["error_message"].strip()
        if message and (group["_sample_dt"] is None or created_dt >= group["_sample_dt"]):
            group["_sample_dt"] = created_dt
            group["sample_message"] = redact(row["error_message"])

    result: list[dict[str, Any]] = []
    for group in grouped.values():
        result.append(
            {
                "fingerprint": group["fingerprint"],
                "source": group["source"],
                "route": group["route"],
                "error_name": group["error_name"],
                "count": group["count"],
                "first_seen": group["first_seen"],
                "last_seen": group["last_seen"],
                "sample_message": group["sample_message"],
            }
        )
    result.sort(key=lambda item: (-item["count"], item["route"], item["error_name"]))
    return result


def _marker(fp: str) -> str:
    return f"<!-- error-monitor:fingerprint={fp} -->"


def _issue_title(group: dict[str, Any]) -> str:
    kind = "client" if group["source"] == "client" else "server"
    name = redact(str(group["error_name"]))
    route = redact(str(group["route"]))
    return f"[bug] {kind} error {name} on {route}"[:120]


def _issue_body(group: dict[str, Any]) -> str:
    sample = redact(str(group["sample_message"])) if group.get("sample_message") else "(no message)"
    lines = [
        _marker(group["fingerprint"]),
        "",
        "### Auto-filed error group",
        "",
        f"- **Fingerprint:** `{group['fingerprint']}`",
        f"- **Source:** {redact(str(group['source']))}",
        f"- **Error name:** {redact(str(group['error_name']))}",
        f"- **Route:** `{redact(str(group['route']))}`",
        f"- **Occurrences:** {group['count']}",
        f"- **First seen:** {group['first_seen']}",
        f"- **Last seen:** {group['last_seen']}",
        "",
        "```text",
        sample,
        "```",
        "",
    ]
    return "\n".join(lines)


def build_plan(
    groups: list[dict[str, Any]],
    open_issues: Any,
    now: str | datetime,
    window_hours: int,
) -> dict[str, Any]:
    """Build create/comment actions for active groups against open monitor issues."""
    now_dt = _parse_now(now)
    issues = open_issues
    if isinstance(issues, dict):
        issues = issues.get("issues", [])
    if not isinstance(issues, list):
        issues = []

    by_fingerprint: dict[str, dict[str, Any]] = {}
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        number = issue.get("number")
        if not isinstance(number, int):
            continue
        body = issue.get("body")
        if not isinstance(body, str):
            continue
        updated_dt = _parse_timestamp(issue.get("updatedAt"))
        if updated_dt is None:
            try:
                parsed = datetime.fromisoformat(str(issue.get("updatedAt")).replace("Z", "+00:00"))
                updated_dt = (
                    parsed.replace(tzinfo=UTC)
                    if parsed.tzinfo is None
                    else parsed.astimezone(UTC)
                )
            except ValueError:
                updated_dt = datetime.min.replace(tzinfo=UTC)
        for fp in MARKER_RE.findall(body):
            existing = by_fingerprint.get(fp)
            if existing is None or updated_dt > existing["updated_dt"]:
                by_fingerprint[fp] = {
                    "number": number,
                    "updated_dt": updated_dt,
                }

    actions: list[dict[str, Any]] = []
    for group in groups:
        fp = group["fingerprint"]
        body = _issue_body(group)
        issue = by_fingerprint.get(fp)
        if issue is None:
            actions.append(
                {
                    "action": "create",
                    "fingerprint": fp,
                    "title": _issue_title(group),
                    "labels": list(ISSUE_LABELS),
                    "body": body,
                }
            )
            continue
        last_seen_dt = _parse_timestamp(group.get("last_seen")) or _parse_now(
            "1970-01-01T00:00:00Z"
        )
        if last_seen_dt > issue["updated_dt"]:
            actions.append(
                {
                    "action": "comment",
                    "fingerprint": fp,
                    "issue_number": issue["number"],
                    "body": body,
                }
            )

    return {
        "generated_at": _format_timestamp(now_dt),
        "window_hours": int(window_hours),
        "groups": len(groups),
        "actions": actions,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Group captured errors and build a deduped GitHub issue plan."
    )
    parser.add_argument("--rows", required=True, help="JSON file of captured error rows")
    parser.add_argument("--issues", help="JSON file of open monitor issues (gh issue list)")
    parser.add_argument("--output", help="write plan JSON here (default: stdout)")
    parser.add_argument("--now", help="reference UTC time (default: now)")
    parser.add_argument(
        "--window-hours", type=int, default=24, help="trailing window in hours (default: 24)"
    )
    args = parser.parse_args(argv)
    if args.window_hours < 1:
        parser.error("--window-hours must be a positive integer")

    try:
        rows_raw = json.loads(Path(args.rows).read_text(encoding="utf-8"))
        issues_raw = (
            json.loads(Path(args.issues).read_text(encoding="utf-8")) if args.issues else []
        )
        now = args.now or _format_timestamp(datetime.now(UTC))
        _parse_now(now)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"error_digest: {exc}", file=sys.stderr)
        return 1

    groups = group_errors(rows_raw, now, args.window_hours)
    plan = build_plan(groups, issues_raw, now, args.window_hours)
    serialized = json.dumps(plan, indent=2) + "\n"
    try:
        if args.output:
            Path(args.output).write_text(serialized, encoding="utf-8")
        else:
            sys.stdout.write(serialized)
    except OSError as exc:
        print(f"error_digest: {exc}", file=sys.stderr)
        return 1

    creates = sum(1 for action in plan["actions"] if action["action"] == "create")
    comments = sum(1 for action in plan["actions"] if action["action"] == "comment")
    print(
        f"error_digest: {plan['groups']} active groups, {creates} create, "
        f"{comments} comment (window {plan['window_hours']}h)",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
