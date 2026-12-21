"""Staff routes: `/api/staff/*` — shift-code session, order queue + status transitions,
menu management (issues #5, #6, #7).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from auth import (
    STAFF_SESSION_COOKIE,
    STAFF_SESSION_MAX_AGE,
    hash_shift_code,
    make_staff_token,
    normalize_shift_code,
    require_staff_session,
    session_secret,
    utc_now,
)
from deps import DbSession

router = APIRouter(prefix="/api/staff", tags=["staff"])


class StaffSessionRequest(BaseModel):
    code: str


def _bar_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "slug": row["slug"],
        "name": row["name"],
        "tagline": row["tagline"],
        "currency": row["currency"],
        "payments_enabled": bool(row["payments_enabled"]),
    }


def _set_staff_cookie(
    response: Response, request: Request, token: str, max_age: int = STAFF_SESSION_MAX_AGE
) -> None:
    response.set_cookie(
        key=STAFF_SESSION_COOKIE,
        value=token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        path="/",
        secure=request.url.scheme == "https",
    )


def _secret_error() -> JSONResponse:
    return JSONResponse({"detail": "SESSION_SECRET is not configured"}, status_code=500)


@router.post("/session")
async def staff_login(
    payload: StaffSessionRequest, request: Request, db: DbSession
) -> JSONResponse:
    secret = session_secret(request)
    if secret is None:
        return _secret_error()

    invalid = JSONResponse({"detail": "Invalid or expired code"}, status_code=401)
    if normalize_shift_code(payload.code) is None:
        return invalid
    row = await db.fetch_one(
        "SELECT id, bar_id, label, role, expires_at, revoked_at FROM shift_codes "
        "WHERE code_hash = ?",
        (hash_shift_code(payload.code),),
    )
    if row is None or row["revoked_at"] is not None:
        return invalid
    if row["expires_at"] is not None and row["expires_at"] <= utc_now():
        return invalid

    bar = await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled FROM bars WHERE id = ?",
        (row["bar_id"],),
    )
    if bar is None:
        return invalid
    response = JSONResponse(
        {"bar": _bar_json(bar), "role": row["role"], "label": row["label"]}
    )
    _set_staff_cookie(
        response, request, make_staff_token(row["bar_id"], row["role"], row["id"], secret)
    )
    return response


@router.delete("/session")
async def staff_logout(request: Request) -> Response:
    response = Response(status_code=204)
    _set_staff_cookie(response, request, "", max_age=0)
    return response


@router.get("/me")
async def staff_me(request: Request, db: DbSession) -> JSONResponse:
    if session_secret(request) is None:
        return _secret_error()
    session = await require_staff_session(request, db)
    bar = await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled FROM bars WHERE id = ?",
        (session["bar_id"],),
    )
    if bar is None:
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)
    return JSONResponse(
        {"bar": _bar_json(bar), "role": session["role"], "label": session["label"]}
    )
