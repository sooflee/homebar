"""Fast stale-deploy preflight: compare production release stamps with main's short SHA.

Stdlib only (no uv or browser needed). Run before the Playwright live smoke:

    PYTHONPATH=src python3 scripts/check_release_drift.py --expected <short-sha>

Exits 0 when both `/api/health.release` and the SPA `<meta name="homebar-release">` match the
expected release; prints expected vs deployed values and exits 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

from release import normalize_release, release_drift_errors, release_meta_from_html

DEFAULT_BASE_URL = "https://homebar-8d5.pages.dev"
MAX_BODY_BYTES = 1_000_000


def _fetch(url: str, timeout: float) -> tuple[int | None, bytes, str]:
    """Return (status, body, error) for a GET; network failures yield status None."""
    request = urllib.request.Request(url, headers={"User-Agent": "homebar-live-smoke"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            return status, response.read(MAX_BODY_BYTES), ""
    except urllib.error.HTTPError as exc:
        return exc.code, b"", f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, b"", str(getattr(exc, "reason", exc))


def check(base_url: str, expected: str, timeout: float) -> tuple[list[str], str]:
    """Return (errors, normalized_expected)."""
    expected_short = normalize_release(expected)
    if not expected_short:
        return ["expected release is missing"], ""

    base = base_url.rstrip("/")
    errors: list[str] = []

    worker_release = ""
    status, body, error = _fetch(f"{base}/api/health", timeout)
    if status != 200:
        errors.append(f"worker health check failed: {error or f'HTTP {status}'}")
    else:
        try:
            payload = json.loads(body.decode("utf-8", errors="replace"))
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            errors.append("worker health check returned invalid JSON")
        else:
            worker_release = normalize_release(payload.get("release"))

    pages_release = ""
    status, body, error = _fetch(f"{base}/", timeout)
    if status != 200:
        errors.append(f"pages landing check failed: {error or f'HTTP {status}'}")
    else:
        pages_release = release_meta_from_html(body.decode("utf-8", errors="replace"))

    errors.extend(release_drift_errors(expected_short, worker_release, pages_release))
    return errors, expected_short


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.environ.get("LIVE_BASE_URL") or DEFAULT_BASE_URL,
        help="Deployed app base URL (default: LIVE_BASE_URL or production).",
    )
    parser.add_argument(
        "--expected",
        default=os.environ.get("EXPECTED_RELEASE", ""),
        help="Expected release short (or full 40-char) SHA (default: EXPECTED_RELEASE).",
    )
    parser.add_argument("--timeout", type=float, default=10.0, help="HTTP timeout seconds.")
    args = parser.parse_args(argv)

    errors, expected_short = check(args.base_url, args.expected, args.timeout)
    if errors:
        print(f"release drift: FAIL expected={expected_short or '(missing)'}")
        for error in errors:
            print(error)
        return 1
    print(f"release drift: OK {expected_short}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
