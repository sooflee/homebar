"""Admin routes: `/api/admin/*` — bar settings, shift-code management, order history
(issues #5, #9, #10).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Query, Request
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
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
OrderStatus = Literal[
    "pending", "accepted", "preparing", "ready", "served", "cancelled"
]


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


def _parse_date_bound(value: str, *, end_of_day: bool) -> str | None:
    """Normalize a date (YYYY-MM-DD) or UTC timestamp bound; None if malformed."""
    if _DATE_RE.fullmatch(value):
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            return None
        return value + ("T23:59:59Z" if end_of_day else "T00:00:00Z")
    if _EXPIRES_RE.fullmatch(value):
        try:
            datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            return None
        return value
    return None


@router.get("/orders")
async def list_admin_orders(
    request: Request,
    db: DbSession,
    status: OrderStatus | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=2**63 - 1),
) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error

    start_bound = _parse_date_bound(start, end_of_day=False) if start is not None else None
    if start is not None and start_bound is None:
        return JSONResponse({"detail": "Invalid start date"}, status_code=422)
    end_bound = _parse_date_bound(end, end_of_day=True) if end is not None else None
    if end is not None and end_bound is None:
        return JSONResponse({"detail": "Invalid end date"}, status_code=422)
    if start_bound is not None and end_bound is not None and start_bound > end_bound:
        return JSONResponse({"detail": "start must be before end"}, status_code=422)

    where = ["o.bar_id = ?"]
    params: list[Any] = [user["bar_id"]]
    if status is not None:
        where.append("o.status = ?")
        params.append(status)
    if start_bound is not None:
        where.append("o.created_at >= ?")
        params.append(start_bound)
    if end_bound is not None:
        where.append("o.created_at <= ?")
        params.append(end_bound)
    where_sql = " AND ".join(where)

    count_row = await db.fetch_one(
        f"SELECT COUNT(*) AS total FROM orders o WHERE {where_sql}", tuple(params)
    )
    total = count_row["total"] if count_row is not None else 0
    rows = await db.fetch_all(
        "SELECT o.id, o.guest_name, o.status, o.payment_status, o.total_cents, o.note, "
        f"o.created_at, o.updated_at FROM orders o WHERE {where_sql} "
        "ORDER BY o.created_at DESC, o.id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )

    items_by_order: dict[str, list[dict[str, Any]]] = {row["id"]: [] for row in rows}
    if rows:
        # Select the page inside the query so the bound-parameter count stays small
        # (D1 caps bound parameters at 100 per statement; limit can be 100).
        item_rows = await db.fetch_all(
            "SELECT oi.id, oi.order_id, oi.drink_id, oi.drink_name, oi.unit_price_cents, "
            "oi.quantity, oi.note FROM order_items oi JOIN orders o ON o.id = oi.order_id "
            f"WHERE o.bar_id = ? AND oi.order_id IN (SELECT o.id FROM orders o "
            f"WHERE {where_sql} ORDER BY o.created_at DESC, o.id DESC LIMIT ? OFFSET ?) "
            "ORDER BY oi.rowid ASC",
            (user["bar_id"], *params, limit, offset),
        )
        for item in item_rows:
            items_by_order[item["order_id"]].append(
                {
                    "id": item["id"],
                    "drink_id": item["drink_id"],
                    "drink_name": item["drink_name"],
                    "unit_price_cents": item["unit_price_cents"],
                    "quantity": item["quantity"],
                    "note": item["note"],
                }
            )

    orders = [
        {
            "id": row["id"],
            "guest_name": row["guest_name"],
            "status": row["status"],
            "payment_status": row["payment_status"],
            "total_cents": row["total_cents"],
            "note": row["note"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "items": items_by_order[row["id"]],
        }
        for row in rows
    ]
    return JSONResponse(
        {"orders": orders, "total": total, "limit": limit, "offset": offset}
    )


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
