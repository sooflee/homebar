"""Staff routes: `/api/staff/*` — shift-code session, order queue + status transitions,
menu management (issues #5, #6, #7).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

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
from routes_public import (
    OrderCreate,
    OrderItemIn,
    TrimmedNote,
    TrimmedShort,
    create_guest_order,
)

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


ACTIVE_STATUSES = ("pending", "accepted", "preparing", "ready")
OrderStatus = Literal["pending", "accepted", "preparing", "ready", "served", "cancelled"]
QueueStatus = Literal[
    "pending", "accepted", "preparing", "ready", "served", "cancelled", "all"
]
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"accepted", "cancelled"}),
    "accepted": frozenset({"preparing", "cancelled"}),
    "preparing": frozenset({"ready", "cancelled"}),
    "ready": frozenset({"served"}),
    "served": frozenset(),
    "cancelled": frozenset(),
}
ORDER_COLUMNS = (
    "id, guest_name, status, payment_status, total_cents, note, created_at, updated_at"
)


class StaffOrderCreate(BaseModel):
    guest_name: TrimmedShort = ""
    note: TrimmedNote = ""
    items: list[OrderItemIn] = Field(min_length=1, max_length=100)


class OrderStatusUpdate(BaseModel):
    status: OrderStatus


async def _orders_json(db: DbSession, orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not orders:
        return []
    order_ids = [order["id"] for order in orders]
    items_by_order: dict[str, list[dict[str, Any]]] = {order_id: [] for order_id in order_ids}
    rows: list[dict[str, Any]] = []
    for start in range(0, len(order_ids), 100):
        chunk = order_ids[start : start + 100]
        placeholders = ", ".join("?" for _ in chunk)
        rows.extend(
            await db.fetch_all(
                "SELECT order_id, id, drink_id, drink_name, unit_price_cents, quantity, note "
                f"FROM order_items WHERE order_id IN ({placeholders}) ORDER BY rowid ASC",
                tuple(chunk),
            )
        )
    for row in rows:
        items_by_order.setdefault(row["order_id"], []).append(
            {
                "id": row["id"],
                "drink_id": row["drink_id"],
                "drink_name": row["drink_name"],
                "unit_price_cents": row["unit_price_cents"],
                "quantity": row["quantity"],
                "note": row["note"],
            }
        )
    return [
        {
            "id": order["id"],
            "guest_name": order["guest_name"],
            "status": order["status"],
            "payment_status": order["payment_status"],
            "total_cents": order["total_cents"],
            "note": order["note"],
            "created_at": order["created_at"],
            "updated_at": order["updated_at"],
            "items": items_by_order.get(order["id"], []),
        }
        for order in orders
    ]


@router.get("/orders")
async def list_staff_orders(
    request: Request,
    db: DbSession,
    status: QueueStatus | None = None,
    limit: int | None = Query(default=None, ge=1, le=200),
) -> JSONResponse:
    session = await require_staff_session(request, db)
    if status is None:
        placeholders = ", ".join("?" for _ in ACTIVE_STATUSES)
        sql = (
            f"SELECT {ORDER_COLUMNS} FROM orders WHERE bar_id = ? "
            f"AND status IN ({placeholders}) ORDER BY created_at ASC, id ASC"
        )
        params: list[Any] = [session["bar_id"], *ACTIVE_STATUSES]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
    else:
        sql = f"SELECT {ORDER_COLUMNS} FROM orders WHERE bar_id = ?"
        params = [session["bar_id"]]
        if status != "all":
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(limit if limit is not None else 50)
    orders = await db.fetch_all(sql, tuple(params))
    return JSONResponse({"orders": await _orders_json(db, orders)})


@router.patch("/orders/{order_id}")
async def update_staff_order(
    order_id: str, payload: OrderStatusUpdate, request: Request, db: DbSession
) -> JSONResponse:
    session = await require_staff_session(request, db)
    order = await db.fetch_one(
        "SELECT id, bar_id, status FROM orders WHERE id = ? AND bar_id = ?",
        (order_id, session["bar_id"]),
    )
    if order is None:
        return JSONResponse({"detail": "Order not found"}, status_code=404)
    if payload.status not in ALLOWED_TRANSITIONS[order["status"]]:
        return JSONResponse({"detail": "Invalid status transition"}, status_code=409)

    timestamp = utc_now()
    changed = await db.execute(
        "UPDATE orders SET status = ?, updated_at = ? "
        "WHERE id = ? AND bar_id = ? AND status = ?",
        (payload.status, timestamp, order_id, session["bar_id"], order["status"]),
    )
    if changed == 0:
        still_exists = await db.fetch_one(
            "SELECT id FROM orders WHERE id = ? AND bar_id = ?",
            (order_id, session["bar_id"]),
        )
        if still_exists is None:
            return JSONResponse({"detail": "Order not found"}, status_code=404)
        return JSONResponse({"detail": "Invalid status transition"}, status_code=409)
    await db.execute(
        "INSERT INTO order_events (id, order_id, status, actor_role, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (uuid4().hex, order_id, payload.status, session["role"], timestamp),
    )
    updated = await db.fetch_one(
        f"SELECT {ORDER_COLUMNS} FROM orders WHERE id = ? AND bar_id = ?",
        (order_id, session["bar_id"]),
    )
    assert updated is not None
    return JSONResponse((await _orders_json(db, [updated]))[0])


@router.post("/orders")
async def create_staff_order(
    payload: StaffOrderCreate, request: Request, db: DbSession
) -> JSONResponse:
    session = await require_staff_session(request, db)
    bar = await db.fetch_one("SELECT slug FROM bars WHERE id = ?", (session["bar_id"],))
    if bar is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    order = OrderCreate(
        guest_token=uuid4().hex,
        guest_name=payload.guest_name,
        note=payload.note,
        items=payload.items,
    )
    return await create_guest_order(db, bar["slug"], order, actor_role=session["role"])
