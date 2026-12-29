"""Structured, redacted server-error logging for unhandled ``/api/*`` exceptions.

Worker/Pyodide-safe: stdlib + FastAPI only, no ``sqlite3``/``local_db`` imports.
Each unhandled exception on ``/api`` or ``/api/*`` produces one bounded, redacted
record that is logged as JSON and inserted into ``server_errors`` (best effort).
The client always receives the same generic 500 response.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from auth import load_staff_session
from deps import get_db
from error_store import prune_error_table
from menu import fetch_bar_by_slug
from release import release_id

SERVER_ERROR_LOGGER = logging.getLogger("homebar.server_errors")

_BEARER_RE = re.compile(r"(?i)\bBearer\s+[^\s;,&\"']+")
_SECRET_RE = re.compile(
    r"(?i)\b(guest_token|qr_token|table_token|homebar_admin|homebar_staff|session|token|"
    r"password|secret|authorization|code)\b(['\"]?)(\s*[:=]\s*)"
    r"(\"[^\"]*\"|'[^']*'|(?!Bearer\s+\[redacted\])[^;\s&\"',]+)"
)
_BAR_PATH_RE = re.compile(r"^/api/bars/([^/]+)(?:/|$)")
_TABLE_PATH_RE = re.compile(
    r"(?i)(/(?:t|api/bars/_tables)/)\s*([^/?#\s\"']+)"
)


def redact(text: str) -> str:
    """Replace sensitive key values and Bearer tokens with ``[redacted]``."""
    text = _BEARER_RE.sub("Bearer [redacted]", text)
    text = _SECRET_RE.sub(r"\1\2\3[redacted]", text)
    return _TABLE_PATH_RE.sub(r"\1[redacted]", text)


def sanitize_path(raw_path: str) -> str:
    """Return a path-only, redacted, bounded representation of ``raw_path``."""
    path = (raw_path or "").split("?", 1)[0].split("#", 1)[0].strip()
    path = redact(path)[:200]
    return path or "/"


async def _resolve_bar_id(
    request: Request, db: Any, clean_path: str
) -> str | None:
    if db is None:
        return None

    match = _BAR_PATH_RE.match(clean_path)
    if match is not None and match.group(1) != "client-errors":
        try:
            bar = await fetch_bar_by_slug(db, match.group(1))
        except Exception:
            return None
        if isinstance(bar, dict) and isinstance(bar.get("id"), str):
            return bar["id"]
        return None

    try:
        session = await load_staff_session(request, db)
    except Exception:
        return None
    if isinstance(session, dict) and isinstance(session.get("bar_id"), str):
        return session["bar_id"]
    return None


async def record_server_error(scope: dict[str, Any], exc: BaseException) -> None:
    """Build, log, and persist one bounded error record. Never raises."""
    raw_path = str(scope.get("path", "") or "")
    clean_path = raw_path.split("?", 1)[0].split("#", 1)[0]
    request = Request(scope)

    db: Any = None
    try:
        db = get_db(request)
    except Exception:
        db = None

    bar_id = await _resolve_bar_id(request, db, clean_path)
    error_type = redact(type(exc).__name__)[:100] or "Exception"
    record = {
        "id": uuid4().hex,
        "request_id": uuid4().hex,
        "bar_id": bar_id,
        "method": str(scope.get("method", "") or "").upper()[:10],
        "path": sanitize_path(raw_path),
        "status_code": 500,
        "error_type": error_type,
        "error_message": redact(str(exc))[:500],
        "release": release_id(request),
        "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    with contextlib.suppress(Exception):
        SERVER_ERROR_LOGGER.error(
            "server_error %s", json.dumps(record, sort_keys=True, separators=(",", ":"))
        )

    if db is not None:
        with contextlib.suppress(Exception):
            await db.execute(
                "INSERT INTO server_errors (id, request_id, bar_id, method, path, "
                "status_code, error_type, error_message, release, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record["id"],
                    record["request_id"],
                    record["bar_id"],
                    record["method"],
                    record["path"],
                    record["status_code"],
                    record["error_type"],
                    record["error_message"],
                    record["release"],
                    record["created_at"],
                ),
            )
            await prune_error_table(db, "server_errors")


class ServerErrorLoggingMiddleware:
    """Pure ASGI middleware catching unhandled exceptions on ``/api/*``."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", "") or "")
        if not (path == "/api" or path.startswith("/api/")):
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_wrapper(message: dict[str, Any]) -> None:
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            if response_started:
                raise
            with contextlib.suppress(Exception):
                await record_server_error(scope, exc)
            response = JSONResponse(
                {"detail": "Internal server error"}, status_code=500
            )
            await response(scope, receive, send)


def install_server_error_logging(app: FastAPI) -> None:
    """Register the server-error middleware on ``app``."""
    app.add_middleware(ServerErrorLoggingMiddleware)
