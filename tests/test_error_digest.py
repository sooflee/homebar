"""Tests for the error digest script, dedupe plan, redaction, and workflow wiring."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "error_digest.py"
WORKFLOW = ROOT / ".github" / "workflows" / "error-monitor.yml"
NOW = "2026-12-21T12:00:00Z"
MARKER_RE = re.compile(r"^<!-- error-monitor:fingerprint=([0-9a-f]{16}) -->")


def _load_error_digest() -> ModuleType:
    spec = importlib.util.spec_from_file_location("error_digest", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(
    route: str,
    error_name: str,
    message: str,
    created_at: str,
    source: str | None = None,
) -> dict[str, str]:
    row = {
        "route": route,
        "error_name": error_name,
        "error_message": message,
        "created_at": created_at,
    }
    if source is not None:
        row["source"] = source
    return row


def test_fingerprint_stable_and_route_sanitized() -> None:
    digest = _load_error_digest()
    fp = digest.fingerprint("TypeError", "/b/demo-bar?guest_token=secret#frag")
    assert re.fullmatch(r"[0-9a-f]{16}", fp)
    assert fp == digest.fingerprint("TypeError", "  /b/demo-bar  ")
    assert fp == digest.fingerprint("TypeError", "/b/demo-bar#other")
    assert fp != digest.fingerprint("TypeError", "/b/other-bar")
    assert fp != digest.fingerprint("RangeError", "/b/demo-bar")
    assert digest.fingerprint("TypeError", "") == digest.fingerprint("TypeError", "/")
    assert digest.fingerprint("TypeError", " ?x=1 ") == digest.fingerprint("TypeError", "/")


def test_redact_removes_tokens_bearer_email_and_truncates() -> None:
    digest = _load_error_digest()
    hex_secret = "a" * 40
    raw = (
        "GET /b/demo-bar?guest_token=abc123XYZ&x=1 failed for User@Example.com "
        "with Authorization: Bearer eyJhbGciOi.secret-token and id " + hex_secret
    )
    redacted = digest.redact(raw)
    assert "abc123XYZ" not in redacted
    assert "User@Example.com" not in redacted
    assert "eyJhbGciOi.secret-token" not in redacted
    assert hex_secret not in redacted
    assert "guest_token=[redacted]" in redacted
    assert "Bearer [redacted]" in redacted
    assert "[email]" in redacted
    assert "[redacted]" in redacted
    assert "\n" not in digest.redact("a\n\n   b")
    assert digest.redact("short\nmessage") == "short message"

    long_text = "x " * 300
    truncated = digest.redact(long_text)
    assert truncated.endswith("...")
    assert len(truncated) <= 203
    assert digest.redact("hello", max_chars=200) == "hello"


def test_group_errors_counts_window_and_sorts() -> None:
    digest = _load_error_digest()
    rows = [
        _row("/b/a?x=1", "TypeError", "first", "2026-12-21T10:00:00Z"),
        _row("/b/a", "TypeError", "second secret guest_token=abc", "2026-12-21T11:00:00Z"),
        _row("/b/a", "TypeError", "", "2026-12-21T11:30:00Z"),
        # Exactly at the 24h cutoff is included.
        _row("/b/a", "TypeError", "boundary", "2026-12-20T12:00:00Z"),
        _row("/b/b", "RangeError", "other", "2026-12-21T09:00:00Z"),
        # Quiet/old group is excluded.
        _row("/b/old", "OldError", "stale", "2026-12-20T11:59:59Z"),
    ]
    groups = digest.group_errors(rows, NOW, window_hours=24)
    assert [group["route"] for group in groups] == ["/b/a", "/b/b"]
    first = groups[0]
    assert first["error_name"] == "TypeError"
    assert first["source"] == "client"
    assert first["count"] == 4
    assert first["first_seen"] == "2026-12-20T12:00:00Z"
    assert first["last_seen"] == "2026-12-21T11:30:00Z"
    # Latest non-empty message, redacted (the 11:30 row was empty).
    assert first["sample_message"] == "second secret guest_token=[redacted]"
    assert first["fingerprint"] == digest.fingerprint("TypeError", "/b/a")
    assert groups[1]["count"] == 1
    assert all(group["route"] != "/b/old" for group in groups)


def test_build_plan_creates_new_issue_with_marker_and_labels() -> None:
    digest = _load_error_digest()
    rows = [
        _row(
            "/b/demo-bar",
            "TypeError",
            "boom for guest@example.com token guest_token=secret123 deadbeef" + "0" * 24,
            "2026-12-21T11:00:00Z",
        ),
        _row("/b/demo-bar", "TypeError", "boom2", "2026-12-21T11:30:00Z"),
        _row("/api/orders", "ValueError", "server boom", "2026-12-21T10:00:00Z", "server"),
    ]
    groups = digest.group_errors(rows, NOW, window_hours=24)
    plan = digest.build_plan(groups, [], NOW, 24)

    assert plan["generated_at"] == NOW
    assert plan["window_hours"] == 24
    assert plan["groups"] == 2
    assert [action["action"] for action in plan["actions"]] == ["create", "create"]

    client_action = plan["actions"][0]
    assert client_action["fingerprint"] == digest.fingerprint("TypeError", "/b/demo-bar")
    assert client_action["title"] == "[bug] client error TypeError on /b/demo-bar"
    assert client_action["labels"] == ["bug", "lane:bug", "source:error-monitor"]
    body = client_action["body"]
    marker = MARKER_RE.match(body.splitlines()[0])
    assert marker is not None
    assert marker.group(1) == client_action["fingerprint"]
    assert "**Occurrences:** 2" in body
    assert "**First seen:** 2026-12-21T11:00:00Z" in body
    assert "**Last seen:** 2026-12-21T11:30:00Z" in body
    assert "```text\nboom2\n```" in body
    assert "guest@example.com" not in body
    assert "secret123" not in body
    assert "deadbeef" + "0" * 24 not in body

    server_action = plan["actions"][1]
    assert server_action["title"] == "[bug] server error ValueError on /api/orders"
    assert "**Source:** server" in server_action["body"]

    empty_message_groups = digest.group_errors(
        [_row("/x", "Err", "", "2026-12-21T11:00:00Z")], NOW, window_hours=24
    )
    empty_plan = digest.build_plan(empty_message_groups, [], NOW, 24)
    assert "(no message)" in empty_plan["actions"][0]["body"]


def test_build_plan_comments_only_when_new_errors_after_updated_at() -> None:
    digest = _load_error_digest()
    rows = [_row("/b/a", "TypeError", "boom", "2026-12-21T11:00:00Z")]
    groups = digest.group_errors(rows, NOW, window_hours=24)
    fp = groups[0]["fingerprint"]
    body = f"<!-- error-monitor:fingerprint={fp} -->\nold body\n"

    comment_plan = digest.build_plan(
        groups,
        [{"number": 42, "body": body, "updatedAt": "2026-12-21T10:00:00Z"}],
        NOW,
        24,
    )
    assert len(comment_plan["actions"]) == 1
    action = comment_plan["actions"][0]
    assert action["action"] == "comment"
    assert action["issue_number"] == 42
    assert action["fingerprint"] == fp
    assert action["body"].startswith(f"<!-- error-monitor:fingerprint={fp} -->")

    fresh_plan = digest.build_plan(
        groups,
        [{"number": 42, "body": body, "updatedAt": "2026-12-21T11:00:00Z"}],
        NOW,
        24,
    )
    assert fresh_plan["actions"] == []

    # Closed issues are absent from the open list, so a regression opens a new issue.
    regression_plan = digest.build_plan(groups, [], NOW, 24)
    assert [action["action"] for action in regression_plan["actions"]] == ["create"]

    unrelated_plan = digest.build_plan(
        groups,
        [{"number": 7, "body": "no marker here", "updatedAt": "2026-12-21T10:00:00Z"}],
        NOW,
        24,
    )
    assert [action["action"] for action in unrelated_plan["actions"]] == ["create"]


def test_build_plan_skips_quiet_groups() -> None:
    digest = _load_error_digest()
    rows = [
        _row("/b/a", "OldError", "stale", "2026-12-20T11:59:59Z"),
        _row("/b/b", "OlderError", "stale", "2026-12-19T00:00:00Z"),
    ]
    groups = digest.group_errors(rows, NOW, window_hours=24)
    assert groups == []
    plan = digest.build_plan(groups, [], NOW, 24)
    assert plan == {
        "generated_at": NOW,
        "window_hours": 24,
        "groups": 0,
        "actions": [],
    }


def test_cli_accepts_wrangler_json_and_writes_plan(tmp_path: Path) -> None:
    digest = _load_error_digest()
    rows_path = tmp_path / "rows.json"
    issues_path = tmp_path / "issues.json"
    output_path = tmp_path / "plan.json"
    wrangler_payload = [
        {
            "results": [
                {
                    "id": "id-1",
                    "bar_id": "bar-1",
                    "route": "/b/demo-bar?guest_token=supersecret",
                    "error_name": "TypeError",
                    "error_message": "failed for user@example.com " + "f" * 32,
                    "created_at": "2026-12-21T11:00:00Z",
                },
                {
                    "id": "id-2",
                    "bar_id": "bar-1",
                    "route": "/b/demo-bar",
                    "error_name": "TypeError",
                    "error_message": "again",
                    "created_at": "2026-12-21T11:30:00Z",
                },
                {
                    "id": "bad",
                    "bar_id": "bar-1",
                    "route": "/b/demo-bar",
                    "error_name": "TypeError",
                    "error_message": "bad timestamp",
                    "created_at": "yesterday",
                },
            ]
        }
    ]
    rows_path.write_text(json.dumps(wrangler_payload), encoding="utf-8")
    issues_path.write_text("[]", encoding="utf-8")

    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--rows",
            str(rows_path),
            "--issues",
            str(issues_path),
            "--now",
            NOW,
            "--window-hours",
            "24",
            "--output",
            str(output_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr.strip()
    plan = json.loads(output_path.read_text(encoding="utf-8"))
    assert plan["generated_at"] == NOW
    assert plan["window_hours"] == 24
    assert plan["groups"] == 1
    assert len(plan["actions"]) == 1
    action = plan["actions"][0]
    assert action["action"] == "create"
    assert action["labels"] == ["bug", "lane:bug", "source:error-monitor"]
    assert MARKER_RE.match(action["body"].splitlines()[0]) is not None
    assert "supersecret" not in json.dumps(plan)
    assert "user@example.com" not in json.dumps(plan)
    assert "f" * 32 not in json.dumps(plan)
    assert action["body"].count("```") == 2

    # A bare dict result wrapper normalizes too.
    assert len(digest.normalize_rows({"results": wrangler_payload[0]["results"]})) == 2


def test_error_monitor_workflow_is_wired() -> None:
    assert WORKFLOW.is_file()
    text = WORKFLOW.read_text(encoding="utf-8")
    assert 'cron: "0 */6 * * *"' in text
    assert "workflow_dispatch:" in text
    assert "window_hours" in text
    assert "issues: write" in text
    assert "group: error-monitor" in text
    assert "cancel-in-progress: false" in text
    assert "CLOUDFLARE_API_TOKEN" in text
    assert "CLOUDFLARE_ACCOUNT_ID" in text
    assert "wrangler d1 execute homebar-db --remote --json" in text
    assert "scripts/error_digest.py" in text
    assert "gh issue create" in text
    assert "gh issue comment" in text
    assert "--label bug --label lane:bug --label source:error-monitor" in text
    assert "gh label create source:error-monitor" in text
    assert "jq -c '.actions[]'" in text
