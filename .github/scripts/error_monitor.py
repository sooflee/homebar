#!/usr/bin/env python3
"""Error monitor: fetch the production error digest and open/update deduped bug issues.

Reads ``ERROR_MONITOR_TOKEN`` + ``ERROR_DIGEST_URL`` (or defaults), queries the bearer-
protected ``GET /api/internal/error-digest`` endpoint, and creates/updates GitHub issues
labeled ``bug``, ``lane:bug``, ``source:error-monitor`` with a hidden fingerprint marker so
repeated runs never duplicate an error group. No PII/tokens are stored in issues.

Usage: python3 .github/scripts/error_monitor.py [--dry-run]
Env: GH_TOKEN, GITHUB_REPOSITORY, ERROR_MONITOR_TOKEN (required);
     ERROR_DIGEST_URL (default https://homebar-8d5.pages.dev/api/internal/error-digest);
     ERROR_WINDOW_HOURS (default 24), ERROR_ISSUE_THRESHOLD (default 2),
     ISSUE_ASSIGNEE (default sooflee), MAX_NEW_ISSUES (default 10),
     DRY_RUN=1 or --dry-run prints planned actions without mutating issues.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any

DEFAULT_DIGEST_URL = "https://homebar-8d5.pages.dev/api/internal/error-digest"
FINGERPRINT_LINE_RE = re.compile(r"<!-- homebar-error-fingerprint:([0-9a-f]{16}) -->")
STATS_LINE_RE = re.compile(r"<!-- homebar-error-stats:(\{.*?\}) -->")


def fetch_digest(
    url: str, token: str, window_hours: int, threshold: int, timeout: int = 25
) -> dict[str, Any]:
    query = urllib.parse.urlencode({"window_hours": window_hours, "min_count": threshold})
    request = urllib.request.Request(
        f"{url}?{query}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "User-Agent": "Homebar-Error-Monitor/1.0 (+https://github.com/sooflee/homebar)",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"error digest HTTP {exc.code}: {exc.reason}") from exc
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"error digest request failed: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("groups"), list):
        raise RuntimeError("error digest response is missing a groups list")
    return payload


def parse_fingerprint(body: str) -> str | None:
    """Trust a fingerprint marker only when it is the full first line of the body."""
    lines = (body or "").splitlines()
    if not lines:
        return None
    match = FINGERPRINT_LINE_RE.fullmatch(lines[0].strip())
    return match.group(1) if match else None


def parse_stats(body: str) -> dict[str, Any] | None:
    """Trust a stats marker only in the generated marker header (first two lines)."""
    for line in (body or "").splitlines()[:2]:
        match = STATS_LINE_RE.fullmatch(line.strip())
        if not match:
            continue
        try:
            parsed = json.loads(match.group(1))
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _clean(value: object, limit: int) -> str:
    """Drop non-printable control characters, collapse whitespace, and truncate."""
    text = "".join(ch if ch.isprintable() else " " for ch in str(value or ""))
    return " ".join(text.split())[:limit]


def _neutralize(text: str) -> str:
    """Break markdown/HTML/mention syntax with zero-width spaces (invisible in code)."""
    return (
        text.replace("@", "@\u200b")
        .replace("<", "<\u200b")
        .replace("[", "[\u200b")
    )


def _code_value(value: object, limit: int) -> str:
    """Render an untrusted scalar inside a single-backtick inline code span."""
    return _neutralize(_clean(value, limit)).replace("`", "'")


def _code_span(value: object, limit: int = 500) -> str:
    """Render untrusted free-form text in a dynamic inline code span."""
    text = _clean(value, limit)
    if not text:
        return "(no message)"
    text = _neutralize(text)
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(1, longest + 1)
    if text.startswith("`") or text.endswith("`"):
        text = f" {text} "
    return f"{fence}{text}{fence}"


def _plain_title(value: object, limit: int) -> str:
    """Render untrusted text for a plain issue title with mentions broken."""
    return _neutralize(_clean(value, limit)).replace("`", "'")


FINGERPRINT_UNSAFE_RE = re.compile(r"[^0-9a-f]")
TIMESTAMP_UNSAFE_RE = re.compile(r"[^0-9A-Za-z:+\-. ]")


def _sanitize_fingerprint(value: object) -> str:
    return FINGERPRINT_UNSAFE_RE.sub("", str(value or ""))[:32]


def _sanitize_timestamp(value: object) -> str:
    return TIMESTAMP_UNSAFE_RE.sub("", _clean(value, 200))[:32]


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def group_title(group: dict[str, Any]) -> str:
    source = "Server" if group.get("source") == "server_error" else "Frontend"
    route = _plain_title(group.get("route"), 80)
    name = _plain_title(group.get("error_name"), 50) or "Error"
    release = _plain_title(group.get("release"), 12) or "unknown"
    title = f"[bug] {source} {name} on {route} (release {release})"
    return title[:120]


def group_labels(group: dict[str, Any]) -> list[str]:
    labels = ["bug", "lane:bug", "source:error-monitor"]
    if group.get("source") == "server_error" or int(group.get("count") or 0) >= 5:
        labels.append("priority:p1")
    return labels


def render_body(group: dict[str, Any], window_hours: int) -> str:
    fingerprint = _sanitize_fingerprint(group.get("fingerprint"))
    stats = json.dumps(
        {
            "count": int(group.get("count") or 0),
            "last_seen": _sanitize_timestamp(group.get("last_seen")),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    source = _code_value(group.get("source"), 32) or "client_error"
    route = _code_value(group.get("route"), 200) or "/"
    name = _code_value(group.get("error_name"), 100) or "Error"
    message = _code_span(group.get("error_message"))
    release = _code_value(group.get("release"), 40) or "(unknown)"
    count = int(group.get("count") or 0)
    first_seen = _code_value(group.get("first_seen"), 32) or "?"
    last_seen = _code_value(group.get("last_seen"), 32) or "?"
    lines = [
        f"<!-- homebar-error-fingerprint:{fingerprint} -->",
        f"<!-- homebar-error-stats:{stats} -->",
        "### Auto-filed error group",
        "",
        "A deduped error group from production error capture crossed the filing threshold.",
        "",
        f"- **Source:** `{source}`",
        f"- **Route:** `{route}`",
        f"- **Error:** `{name}`: {message}",
        f"- **Release:** `{release}`",
        f"- **Occurrences:** {count} in the last {window_hours}h",
        f"- **First seen:** `{first_seen}`",
        f"- **Last seen:** `{last_seen}`",
        "",
        "**Why this was filed**",
        "Error monitoring captures redacted frontend and Worker/API failures; recurring groups",
        "above the threshold are filed automatically so they enter triage without a human",
        "watching logs.",
        "",
        "**Suggested next step**",
        "- Reproduce with a failing test when practical, then fix the root cause.",
        "- Add `groom` to turn this into an agent-ready spec; nothing is built without human",
        "  approval (`spec:approved`).",
        "",
        "_Auto-filed by the `Error monitor` workflow. Records are bounded and token-redacted;_",
        "_no PII is stored in the issue._",
    ]
    return "\n".join(lines) + "\n"


def index_existing(issues: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Map hidden error fingerprint -> existing issue metadata."""
    mapping: dict[str, dict[str, Any]] = {}
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        fingerprint = parse_fingerprint(str(issue.get("body") or ""))
        if fingerprint:
            mapping[fingerprint] = issue
    return mapping


def gh(repo: str, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["gh", *args, "--repo", repo], capture_output=True, text=True, check=False
    )
    if check and proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip())
    return proc


def plan_actions(
    groups: list[dict[str, Any]],
    existing: dict[str, dict[str, Any]],
    window_hours: int,
) -> list[dict[str, Any]]:
    """Decide create/update/skip for each digest group without mutating GitHub."""
    actions: list[dict[str, Any]] = []
    for group in groups:
        fingerprint = _sanitize_fingerprint(group.get("fingerprint"))
        if not fingerprint:
            continue
        body = render_body(group, window_hours)
        issue = existing.get(fingerprint)
        if issue is None:
            actions.append(
                {"action": "create", "fingerprint": fingerprint, "group": group, "body": body}
            )
            continue
        new_stats = parse_stats(body) or {}
        old_stats = parse_stats(str(issue.get("body") or "")) or {}
        if issue.get("state") == "OPEN":
            if (
                old_stats.get("count") == new_stats.get("count")
                and old_stats.get("last_seen") == new_stats.get("last_seen")
            ):
                actions.append(
                    {"action": "skip", "fingerprint": fingerprint, "issue": issue, "body": body}
                )
            else:
                actions.append(
                    {
                        "action": "update",
                        "fingerprint": fingerprint,
                        "issue": issue,
                        "group": group,
                        "body": body,
                    }
                )
        elif _closed_issue_has_new_errors(issue, group, old_stats):
            actions.append(
                {
                    "action": "reopen",
                    "fingerprint": fingerprint,
                    "issue": issue,
                    "group": group,
                    "body": body,
                }
            )
        else:
            actions.append(
                {"action": "skip", "fingerprint": fingerprint, "issue": issue, "body": body}
            )
    return actions


def _closed_issue_has_new_errors(
    issue: dict[str, Any], group: dict[str, Any], old_stats: dict[str, Any]
) -> bool:
    """Only reopen a closed issue when the group has errors newer than its closure."""
    last_seen = _parse_ts(group.get("last_seen"))
    closed_at = _parse_ts(issue.get("closedAt"))
    if closed_at is not None:
        return last_seen is not None and last_seen > closed_at
    old_last_seen = _parse_ts(old_stats.get("last_seen"))
    if last_seen is not None and old_last_seen is not None:
        return last_seen > old_last_seen
    try:
        old_count = int(old_stats.get("count"))
        new_count = int(group.get("count") or 0)
    except (TypeError, ValueError):
        return True
    return new_count > old_count


def main() -> int:
    dry_run = os.environ.get("DRY_RUN") == "1" or "--dry-run" in sys.argv
    repo = os.environ.get("GITHUB_REPOSITORY", "sooflee/homebar")
    token = os.environ.get("ERROR_MONITOR_TOKEN", "").strip()
    if not token:
        print("error-monitor: ERROR_MONITOR_TOKEN is not set", file=sys.stderr)
        return 2
    url = os.environ.get("ERROR_DIGEST_URL", DEFAULT_DIGEST_URL).strip() or DEFAULT_DIGEST_URL
    try:
        window_hours = max(1, min(168, int(os.environ.get("ERROR_WINDOW_HOURS", "24"))))
        threshold = max(1, min(1000, int(os.environ.get("ERROR_ISSUE_THRESHOLD", "2"))))
        max_new = max(1, int(os.environ.get("MAX_NEW_ISSUES", "10")))
    except ValueError:
        print("error-monitor: numeric env values are invalid", file=sys.stderr)
        return 2
    assignee = os.environ.get("ISSUE_ASSIGNEE", "sooflee").strip() or "sooflee"

    try:
        digest = fetch_digest(url, token, window_hours, threshold)
    except RuntimeError as exc:
        print(f"error-monitor: {exc}", file=sys.stderr)
        return 1

    groups = [group for group in digest["groups"] if isinstance(group, dict)]
    if dry_run:
        existing: list[dict[str, Any]] = []
    else:
        listed = gh(
            repo,
            "issue",
            "list",
            "--state",
            "all",
            "--limit",
            "200",
            "--label",
            "source:error-monitor",
            "--json",
            "number,title,body,state,closedAt",
        )
        existing = json.loads(listed.stdout or "[]")
    actions = plan_actions(groups, index_existing(existing), window_hours)

    created = 0
    updated = 0
    skipped = 0
    for action in actions:
        kind = action["action"]
        if kind == "skip":
            skipped += 1
            continue
        if kind == "create" and created >= max_new:
            skipped += 1
            print(f"error-monitor: new-issue cap reached; skipping {action['fingerprint']}")
            continue
        if dry_run:
            label = f"issue #{action['issue']['number']}" if action.get("issue") else "new issue"
            print(f"[dry-run] would {kind} {label}: {action['fingerprint']}")
            continue
        body_path = ""
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as body_file:
            body_file.write(action["body"])
            body_path = body_file.name
        try:
            if kind == "create":
                group = action["group"]
                proc = gh(
                    repo,
                    "issue",
                    "create",
                    "--title",
                    group_title(group),
                    "--body-file",
                    body_path,
                    "--assignee",
                    assignee,
                    *[arg for label in group_labels(group) for arg in ("--label", label)],
                )
                url_out = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
                print(f"error-monitor: created {url_out} ({action['fingerprint']})")
                created += 1
            elif kind == "update":
                issue = action["issue"]
                gh(repo, "issue", "edit", str(issue["number"]), "--body-file", body_path)
                print(f"error-monitor: updated #{issue['number']} ({action['fingerprint']})")
                updated += 1
            elif kind == "reopen":
                issue = action["issue"]
                gh(repo, "issue", "reopen", str(issue["number"]))
                gh(repo, "issue", "edit", str(issue["number"]), "--body-file", body_path)
                print(f"error-monitor: reopened #{issue['number']} ({action['fingerprint']})")
                updated += 1
        finally:
            with contextlib.suppress(OSError):
                os.unlink(body_path)

    print(
        f"error-monitor: groups={len(groups)} created={created} updated={updated} "
        f"skipped={skipped} window_hours={window_hours} threshold={threshold}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
