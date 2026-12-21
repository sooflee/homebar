"""Admin routes: `/api/admin/*` — bar settings, shift-code management, order history
(issues #5, #9, #10).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from auth import (
    STAFF_ROLES,
    generate_shift_code,
    hash_shift_code,
    is_utf8_encodable,
    load_admin_session,
    session_secret,
    utc_now,
)
from deps import DbSession

router = APIRouter(prefix="/api/admin", tags=["admin"])

_EXPIRES_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")


class ShiftCodeCreateRequest(BaseModel):
    label: str = ""
    role: Any
    expires_at: Any = None


def _shift_code_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "label": row["label"],
        "role": row["role"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "revoked_at": row["revoked_at"],
    }


def _is_valid_future_timestamp(value: str) -> bool:
    if _EXPIRES_RE.fullmatch(value) is None:
        return False
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return value > utc_now()


async def _admin_user(
    request: Request, db: DbSession
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    if session_secret(request) is None:
        return None, JSONResponse(
            {"detail": "SESSION_SECRET is not configured"}, status_code=500
        )
    session = await load_admin_session(request, db)
    if session is None:
        return None, JSONResponse({"detail": "Not authenticated"}, status_code=401)
    return session[0], None


@router.post("/shift-codes")
async def create_shift_code(
    payload: ShiftCodeCreateRequest, request: Request, db: DbSession
) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error

    if not isinstance(payload.role, str) or payload.role not in STAFF_ROLES:
        return JSONResponse({"detail": "Role must be bartender or server"}, status_code=422)
    label = payload.label.strip()
    if len(label) > 80 or not is_utf8_encodable(label):
        return JSONResponse({"detail": "Label must be 0-80 characters"}, status_code=422)
    if payload.expires_at is not None and (
        not isinstance(payload.expires_at, str)
        or not _is_valid_future_timestamp(payload.expires_at)
    ):
        return JSONResponse(
            {"detail": "Expires at must be a future UTC timestamp"}, status_code=422
        )

    code = generate_shift_code()
    shift_code_id = uuid4().hex
    now = utc_now()
    await db.execute(
        "INSERT INTO shift_codes (id, bar_id, code_hash, label, role, created_by, created_at, "
        "expires_at, revoked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",
        (
            shift_code_id,
            user["bar_id"],
            hash_shift_code(code),
            label,
            payload.role,
            user["id"],
            now,
            payload.expires_at,
        ),
    )
    shift_code = {
        "id": shift_code_id,
        "label": label,
        "role": payload.role,
        "created_at": now,
        "expires_at": payload.expires_at,
        "revoked_at": None,
    }
    return JSONResponse({"shift_code": shift_code, "code": code}, status_code=201)


@router.get("/shift-codes")
async def list_shift_codes(request: Request, db: DbSession) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    rows = await db.fetch_all(
        "SELECT id, label, role, created_at, expires_at, revoked_at FROM shift_codes "
        "WHERE bar_id = ? ORDER BY created_at DESC, id DESC",
        (user["bar_id"],),
    )
    return JSONResponse({"shift_codes": [_shift_code_json(row) for row in rows]})


@router.delete("/shift-codes/{shift_code_id}")
async def revoke_shift_code(shift_code_id: str, request: Request, db: DbSession) -> Response:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    row = await db.fetch_one(
        "SELECT id, revoked_at FROM shift_codes WHERE id = ? AND bar_id = ?",
        (shift_code_id, user["bar_id"]),
    )
    if row is None:
        return JSONResponse({"detail": "Shift code not found"}, status_code=404)
    if row["revoked_at"] is None:
        await db.execute(
            "UPDATE shift_codes SET revoked_at = ? WHERE id = ? AND bar_id = ?",
            (utc_now(), shift_code_id, user["bar_id"]),
        )
    return Response(status_code=204)
