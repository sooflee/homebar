"""Tests for stale-release helpers, drift preflight CLI, and live-smoke workflow (issue #120)."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from release import release_drift_errors, release_meta_from_html

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_release_drift.py"
WORKFLOW = ROOT / ".github" / "workflows" / "live-smoke.yml"

FULL_SHA = "abcdef1234567890abcdef1234567890abcdef12"
SHORT_SHA = FULL_SHA[:7]


def test_release_meta_from_html_extracts_release_and_normalizes_full_sha() -> None:
    html = (
        '<!doctype html><html><head>'
        f'<meta content="{FULL_SHA}" name="homebar-release" />'
        "</head><body></body></html>"
    )
    assert release_meta_from_html(html) == SHORT_SHA

    simple = '<meta name="homebar-release" content="abc1234">'
    assert release_meta_from_html(simple) == "abc1234"

    mixed_case = "<META NAME='Homebar-Release' CONTENT='xyz9876'>"
    assert release_meta_from_html(mixed_case) == "xyz9876"


def test_release_meta_from_html_missing_returns_empty() -> None:
    assert release_meta_from_html("<html><head></head><body>hi</body></html>") == ""
    assert release_meta_from_html('<meta name="viewport" content="width=device-width">') == ""
    assert release_meta_from_html("") == ""


def test_release_drift_errors_passes_when_both_match() -> None:
    assert release_drift_errors(SHORT_SHA, SHORT_SHA, SHORT_SHA) == []
    assert release_drift_errors(FULL_SHA, SHORT_SHA, SHORT_SHA) == []
    assert release_drift_errors(SHORT_SHA, FULL_SHA, FULL_SHA) == []


def test_release_drift_errors_detects_worker_and_pages_mismatches() -> None:
    worker_errors = release_drift_errors(SHORT_SHA, "old0000", SHORT_SHA)
    assert len(worker_errors) == 1
    assert "worker" in worker_errors[0].lower()
    assert SHORT_SHA in worker_errors[0]
    assert "old0000" in worker_errors[0]

    pages_errors = release_drift_errors(SHORT_SHA, SHORT_SHA, "old0000")
    assert len(pages_errors) == 1
    assert "pages" in pages_errors[0].lower()
    assert SHORT_SHA in pages_errors[0]

    missing_meta = release_drift_errors(SHORT_SHA, SHORT_SHA, "")
    assert len(missing_meta) == 1
    assert "(missing)" in missing_meta[0]

    missing_worker = release_drift_errors(SHORT_SHA, "", SHORT_SHA)
    assert len(missing_worker) == 1
    assert "(missing)" in missing_worker[0]

    missing_expected = release_drift_errors("", SHORT_SHA, SHORT_SHA)
    assert len(missing_expected) == 1
    assert "expected" in missing_expected[0].lower()


class _DriftHandler(BaseHTTPRequestHandler):
    health: object = {"release": SHORT_SHA}
    index_html = f'<meta name="homebar-release" content="{SHORT_SHA}">'
    health_status = 200
    index_status = 200

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/health":
            body = json.dumps(self.health).encode()
            self._send(self.health_status, body, "application/json")
        elif self.path == "/":
            self._send(self.index_status, self.index_html.encode(), "text/html")
        else:
            self._send(404, b"not found", "text/plain")


@contextlib.contextmanager
def _serve(**attrs: object) -> Iterator[str]:
    handler = type("Handler", (_DriftHandler,), attrs)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _run_cli(base_url: str, expected: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--base-url",
            base_url,
            "--expected",
            expected,
            "--timeout",
            "5",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_check_release_drift_cli_passes_against_matching_release() -> None:
    with _serve() as base_url:
        result = _run_cli(base_url, SHORT_SHA)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"release drift: OK {SHORT_SHA}" in result.stdout

    with _serve() as base_url:
        result = _run_cli(base_url, FULL_SHA)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"release drift: OK {SHORT_SHA}" in result.stdout


def test_check_release_drift_cli_fails_on_stale_or_missing_stamp() -> None:
    with _serve(health={"release": "old0000"}) as base_url:
        result = _run_cli(base_url, SHORT_SHA)
    assert result.returncode == 1
    assert f"release drift: FAIL expected={SHORT_SHA}" in result.stdout
    assert "old0000" in result.stdout

    with _serve(index_html="<html><head></head></html>") as base_url:
        result = _run_cli(base_url, SHORT_SHA)
    assert result.returncode == 1
    assert "(missing)" in result.stdout

    with _serve(health_status=500) as base_url:
        result = _run_cli(base_url, SHORT_SHA)
    assert result.returncode == 1
    assert "500" in result.stdout

    with _serve() as base_url:
        result = _run_cli(base_url, "")
    assert result.returncode == 1
    assert "release drift: FAIL" in result.stdout


def test_live_smoke_workflow_runs_after_successful_deploy_and_checks_recorded_release() -> None:
    text = WORKFLOW.read_text()
    assert "workflow_run.conclusion == 'success'" in text
    assert "github.event.workflow_run.head_repository.full_name == github.repository" in text
    assert "scripts/check_release_drift.py" in text
    assert "/tmp/live-smoke.log" in text
    # Batched CD expects the last approved deploy's release, not main HEAD.
    assert "deploy-release" in text
    assert "DEPLOYED_SHA" in text
    assert "commits/main" not in text

    preflight_at = text.index("scripts/check_release_drift.py")
    live_at = text.index("npm run test:live")
    assert preflight_at < live_at

    issue_step_at = text.index("Open or update a deduped bug issue on failure")
    assert live_at < issue_step_at
    assert "if: failure()" in text
