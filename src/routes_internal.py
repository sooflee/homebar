"""Internal routes: `/api/internal/*` — bearer-protected error digest (issue #54).

Not linked from the SPA and not usable without ``ERROR_MONITOR_TOKEN`` (Worker secret /
local env). Returns only bounded, redacted error groups for the Error monitor workflow;
it never exposes raw guest tokens, cookies, or free-form request bodies.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from deps import DbSession

router = APIRouter(prefix="/api/internal", tags=["internal"])

MAX_GROUPS = 50
MAX_ROWS_PER_TABLE = 5000


def _monitor_token(request: Request) -> str | None:
    env = request.scope.get("env")
    value = getattr(env, "ERROR_MONITOR_TOKEN", None) if env is not None else None
    if not value:
        value = os.environ.get("ERROR_MONITOR_TOKEN")
    return str(value) if value else None


def _authorized(request: Request) -> bool:
    expected = _monitor_token(request)
    if not expected or not expected.isascii():
        return False
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    candidate = value.strip()
    if scheme.lower() != "bearer" or not candidate or not candidate.isascii():
        return False
    return hmac.compare_digest(candidate, expected)


def _fingerprint(
    source: str, release: str, route: str, error_name: str, error_message: str
) -> str:
    material = f"{source}|{release}|{route}|{error_name}|{error_message}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def _add_group(
    groups: dict[str, dict[str, Any]],
    *,
    source: str,
    route: str,
    error_name: str,
    error_message: str,
    release: str,
    created_at: str,
) -> None:
    clean_route = str(route or "/")[:200]
    clean_name = str(error_name or "Error")[:100]
    clean_message = str(error_message or "")[:500]
    clean_release = str(release or "")[:40]
    fingerprint = _fingerprint(source, clean_release, clean_route, clean_name, clean_message)
    group = groups.get(fingerprint)
    if group is None:
        group = {
            "fingerprint": fingerprint,
            "source": source,
            "route": clean_route,
            "error_name": clean_name,
            "error_message": clean_message,
            "release": clean_release,
            "count": 0,
            "first_seen": created_at,
            "last_seen": created_at,
        }
        groups[fingerprint] = group
    group["count"] += 1
    if created_at < group["first_seen"]:
        group["first_seen"] = created_at
    if created_at > group["last_seen"]:
        group["last_seen"] = created_at


@router.get("/error-digest")
async def error_digest(
    request: Request,
    db: DbSession,
    window_hours: int = Query(default=24, ge=1, le=168),
    min_count: int = Query(default=1, ge=1, le=1000),
) -> JSONResponse:
    if _monitor_token(request) is None:
        return JSONResponse({"detail": "Error monitor is not configured"}, status_code=503)
    if not _authorized(request):
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)

    now = datetime.now(UTC)
    since = (now - timedelta(hours=window_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    generated_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    client_rows = await db.fetch_all(
        "SELECT route, error_name, error_message, release, created_at "
        "FROM client_errors WHERE created_at >= ? "
        "ORDER BY created_at DESC, id DESC LIMIT ?",
        (since, MAX_ROWS_PER_TABLE),
    )
    server_rows = await db.fetch_all(
        "SELECT path AS route, error_type AS error_name, error_message, release, created_at "
        "FROM server_errors WHERE created_at >= ? "
        "ORDER BY created_at DESC, id DESC LIMIT ?",
        (since, MAX_ROWS_PER_TABLE),
    )

    groups: dict[str, dict[str, Any]] = {}
    for row in client_rows:
        _add_group(
            groups,
            source="client_error",
            route=str(row.get("route") or "/"),
            error_name=str(row.get("error_name") or "Error"),
            error_message=str(row.get("error_message") or ""),
            release=str(row.get("release") or ""),
            created_at=str(row.get("created_at") or ""),
        )
    for row in server_rows:
        _add_group(
            groups,
            source="server_error",
            route=str(row.get("route") or "/"),
            error_name=str(row.get("error_name") or "Error"),
            error_message=str(row.get("error_message") or ""),
            release=str(row.get("release") or ""),
            created_at=str(row.get("created_at") or ""),
        )

    visible = [group for group in groups.values() if group["count"] >= min_count]
    visible.sort(key=lambda group: (-group["count"], group["last_seen"]), reverse=False)
    visible = visible[:MAX_GROUPS]
    return JSONResponse(
        {
            "window_hours": window_hours,
            "since": since,
            "generated_at": generated_at,
            "min_count": min_count,
            "total_rows": len(client_rows) + len(server_rows),
            "groups": visible,
        }
    )


@router.get("/feedback-digest")
async def feedback_digest(
    request: Request,
    db: DbSession,
    window_hours: int = Query(default=168, ge=1, le=720),
    limit: int = Query(default=100, ge=1, le=500),
    source: Literal["guest", "staff"] | None = Query(default=None),
    bar_slug: str | None = Query(default=None, max_length=64),
) -> JSONResponse:
    if _monitor_token(request) is None:
        return JSONResponse({"detail": "Error monitor is not configured"}, status_code=503)
    if not _authorized(request):
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)

    now = datetime.now(UTC)
    since = (now - timedelta(hours=window_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    generated_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    clauses = ["f.created_at >= ?"]
    params: list[Any] = [since]
    if source is not None:
        clauses.append("f.source = ?")
        params.append(source)
    if bar_slug is not None:
        clauses.append("b.slug = ?")
        params.append(bar_slug)
    params.append(limit)

    rows = await db.fetch_all(
        "SELECT f.id, b.slug AS bar_slug, f.source, f.kind, f.message, f.created_at "
        "FROM feedback f LEFT JOIN bars b ON b.id = f.bar_id "
        f"WHERE {' AND '.join(clauses)} "
        "ORDER BY f.created_at DESC, f.id DESC LIMIT ?",
        tuple(params),
    )
    items = [
        {
            "id": str(row.get("id") or ""),
            "bar_slug": row.get("bar_slug"),
            "source": str(row.get("source") or ""),
            "kind": str(row.get("kind") or ""),
            "message": str(row.get("message") or "")[:500],
            "created_at": str(row.get("created_at") or ""),
        }
        for row in rows
    ]
    return JSONResponse(
        {
            "window_hours": window_hours,
            "since": since,
            "generated_at": generated_at,
            "source": source,
            "bar_slug": bar_slug,
            "limit": limit,
            "count": len(items),
            "items": items,
        }
    )
