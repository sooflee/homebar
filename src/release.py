"""Release identifier resolution shared by health, error logging, and client reports.

The Worker deployment passes ``--var RELEASE:<git-short-sha>``; local dev and tests fall
back to ``RELEASE`` env or ``"dev"``. Keep values bounded and safe for logs/issues.
"""

from __future__ import annotations

import os
from html.parser import HTMLParser
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import Request

DEFAULT_RELEASE = "dev"
MAX_RELEASE_LEN = 40


def normalize_release(value: object) -> str:
    """Normalize a release value: full 40-char git SHAs become 7-char short SHAs."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if len(text) == 40 and all(ch in "0123456789abcdefABCDEF" for ch in text):
        text = text[:7]
    return text[:MAX_RELEASE_LEN]


def release_id(request: Request | None = None) -> str:
    """Resolve the deployed release from the Workers env binding or process env."""
    env = request.scope.get("env") if request is not None else None
    value = getattr(env, "RELEASE", None) if env is not None else None
    if not value:
        value = os.environ.get("RELEASE")
    return normalize_release(value) or DEFAULT_RELEASE


class _ReleaseMetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.content: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.content is not None or tag.lower() != "meta":
            return
        values = {key.lower(): (value or "") for key, value in attrs}
        if values.get("name", "").lower() == "homebar-release":
            self.content = values.get("content", "")


def release_meta_from_html(html: str) -> str:
    """Extract the normalized release from ``<meta name="homebar-release">``, or ``""``."""
    parser = _ReleaseMetaParser()
    parser.feed(html or "")
    parser.close()
    return normalize_release(parser.content or "")


def release_drift_errors(expected: str, worker_release: str, pages_release: str) -> list[str]:
    """Compare deployed Worker/Pages releases with the expected short SHA."""
    expected_short = normalize_release(expected)
    if not expected_short:
        return ["expected release is missing"]
    worker = normalize_release(worker_release)
    pages = normalize_release(pages_release)
    errors: list[str] = []
    if worker != expected_short:
        errors.append(
            f"worker release: expected {expected_short}, got {worker or '(missing)'}"
        )
    if pages != expected_short:
        errors.append(f"pages release: expected {expected_short}, got {pages or '(missing)'}")
    return errors
