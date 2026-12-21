"""Release identifier resolution shared by health, error logging, and client reports.

The Worker deployment passes ``--var RELEASE:<git-short-sha>``; local dev and tests fall
back to ``RELEASE`` env or ``"dev"``. Keep values bounded and safe for logs/issues.
"""

from __future__ import annotations

import os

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
