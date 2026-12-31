"""Staff routes: `/api/staff/*` — shift-code session, order queue + status transitions,
menu management (issues #5, #6, #7).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, StrictBool, StrictInt, StrictStr

from auth import (
    SESSION_COOKIE,
    STAFF_SESSION_COOKIE,
    STAFF_SESSION_MAX_AGE,
    clear_cookie,
    hash_shift_code,
    is_utf8_encodable,
    make_staff_token,
    normalize_shift_code,
    require_staff_roles,
    require_staff_session,
    session_secret,
    utc_now,
)
from checkout import create_or_reuse_checkout_session
from deps import DbSession
from error_store import allow_auth_attempt, client_ip
from menu import (
    CATEGORY_NAME_MAX,
    DESCRIPTION_MAX,
    DRINK_NAME_MAX,
    ITEM_KINDS,
    category_json,
    drink_json,
    fetch_categories,
    fetch_category,
    fetch_drink,
    fetch_drinks,
    is_valid_image_url,
)
from payments import (
    ALLOWED_PAYMENT_TRANSITIONS,
    PAYMENT_ACTIONS,
    fetch_order_payment_states,
    normalize_legacy_zero_total_order,
    record_order_payment_action,
)
from routes_public import (
    FeedbackCreate,
    OrderCreate,
    OrderItemIn,
    TrimmedItemNote,
    TrimmedNote,
    TrimmedShort,
    create_feedback_record,
    create_guest_order,
    reject_non_utf8_json,
)

router = APIRouter(prefix="/api/staff", tags=["staff"])


class StaffSessionRequest(BaseModel):
    code: str = Field(max_length=64)


def _bar_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "slug": row["slug"],
        "name": row["name"],
        "tagline": row["tagline"],
        "currency": row["currency"],
        "payments_enabled": bool(row["payments_enabled"]),
        "price_exponent_mode": row.get("price_exponent_mode") or "legacy_100",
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


@router.post("/session", dependencies=[Depends(reject_non_utf8_json)])
async def staff_login(
    payload: StaffSessionRequest, request: Request, db: DbSession
) -> JSONResponse:
    allowed, retry_after = await allow_auth_attempt(db, "staff_session", client_ip(request))
    if not allowed:
        return JSONResponse(
            {"detail": "Too many requests"},
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )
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
        "SELECT id, slug, name, tagline, currency, payments_enabled, price_exponent_mode "
        "FROM bars WHERE id = ?",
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
    clear_cookie(response, request, SESSION_COOKIE)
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
        "SELECT id, slug, name, tagline, currency, payments_enabled, price_exponent_mode "
        "FROM bars WHERE id = ?",
        (session["bar_id"],),
    )
    if bar is None:
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)
    return JSONResponse(
        {"bar": _bar_json(bar), "role": session["role"], "label": session["label"]}
    )


@router.post("/feedback", status_code=201, dependencies=[Depends(reject_non_utf8_json)])
async def create_staff_feedback(
    payload: FeedbackCreate, request: Request, db: DbSession
) -> JSONResponse:
    session = await require_staff_session(request, db)
    return await create_feedback_record(db, session["bar_id"], payload, source="staff")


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
    "id, guest_name, status, payment_status, total_cents, note, "
    "COALESCE(currency, (SELECT b.currency FROM bars b WHERE b.id = orders.bar_id)) "
    "AS currency, "
    "COALESCE(price_exponent_mode, 'legacy_100') AS price_exponent_mode, "
    "table_id, (SELECT t.label FROM tables t WHERE t.id = orders.table_id) AS table_label, "
    "created_at, updated_at"
)


class StaffOrderCreate(BaseModel):
    guest_name: TrimmedShort = ""
    note: TrimmedNote = ""
    items: list[OrderItemIn] = Field(min_length=1, max_length=100)


class OrderStatusUpdate(BaseModel):
    status: OrderStatus


PaymentAction = Literal["comp", "void"]


class PaymentActionRequest(BaseModel):
    action: PaymentAction
    reason: TrimmedItemNote = ""


async def _orders_json(
    db: DbSession, orders: list[dict[str, Any]], bar_id: str
) -> list[dict[str, Any]]:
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
    payment_states = await fetch_order_payment_states(db, bar_id, order_ids)
    default_state = {"payment_state": None, "checkout_url": None, "expires_at": None}
    return [
        {
            "id": order["id"],
            "guest_name": order["guest_name"],
            "status": order["status"],
            "payment_status": order["payment_status"],
            "total_cents": order["total_cents"],
            "currency": order["currency"],
            "price_exponent_mode": order["price_exponent_mode"] or "legacy_100",
            "table_id": order.get("table_id"),
            "table_label": order.get("table_label"),
            "payment_state": payment_states.get(order["id"], default_state)["payment_state"],
            "checkout_url": payment_states.get(order["id"], default_state)["checkout_url"],
            "expires_at": payment_states.get(order["id"], default_state)["expires_at"],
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
    table_id: str | None = Query(default=None, max_length=100),
    limit: int | None = Query(default=None, ge=1, le=200),
) -> JSONResponse:
    session = await require_staff_session(request, db)
    filters = ["bar_id = ?"]
    params: list[Any] = [session["bar_id"]]
    if table_id is not None:
        if table_id in ("walkup", "unassigned"):
            filters.append("table_id IS NULL")
        else:
            filters.append("table_id = ?")
            params.append(table_id)
    if status is None:
        placeholders = ", ".join("?" for _ in ACTIVE_STATUSES)
        filters.append(f"status IN ({placeholders})")
        params.extend(ACTIVE_STATUSES)
        sql = (
            f"SELECT {ORDER_COLUMNS} FROM orders WHERE {' AND '.join(filters)} "
            "ORDER BY created_at ASC, rowid ASC"
        )
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
    else:
        if status != "all":
            filters.append("status = ?")
            params.append(status)
        sql = (
            f"SELECT {ORDER_COLUMNS} FROM orders WHERE {' AND '.join(filters)} "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?"
        )
        params.append(limit if limit is not None else 50)
    orders = await db.fetch_all(sql, tuple(params))
    return JSONResponse({"orders": await _orders_json(db, orders, session["bar_id"])})


@router.get("/orders/{order_id}")
async def get_staff_order(order_id: str, request: Request, db: DbSession) -> JSONResponse:
    session = await require_staff_session(request, db)
    order = await db.fetch_one(
        f"SELECT {ORDER_COLUMNS} FROM orders WHERE id = ? AND bar_id = ?",
        (order_id, session["bar_id"]),
    )
    if order is None:
        return JSONResponse({"detail": "Order not found"}, status_code=404)
    return JSONResponse((await _orders_json(db, [order], session["bar_id"]))[0])


def _staff_table_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "label": row["label"],
        "is_active": bool(row["is_active"]),
        "session_epoch": int(row["session_epoch"]),
        "session_closed_at": row.get("session_closed_at"),
        "active_order_count": int(row.get("active_order_count") or 0),
    }


@router.get("/tables")
async def list_staff_tables(request: Request, db: DbSession) -> JSONResponse:
    session = await require_staff_session(request, db)
    placeholders = ", ".join("?" for _ in ACTIVE_STATUSES)
    rows = await db.fetch_all(
        "SELECT t.id, t.label, t.is_active, t.session_epoch, t.session_closed_at, "
        "(SELECT COUNT(*) FROM orders o WHERE o.bar_id = t.bar_id AND o.table_id = t.id "
        f"AND o.status IN ({placeholders})) AS active_order_count "
        "FROM tables t WHERE t.bar_id = ? ORDER BY t.label COLLATE NOCASE ASC, t.id ASC",
        (*ACTIVE_STATUSES, session["bar_id"]),
    )
    return JSONResponse({"tables": [_staff_table_json(row) for row in rows]})


@router.post("/tables/{table_id}/close")
async def close_staff_table_session(
    table_id: str, request: Request, db: DbSession
) -> JSONResponse:
    session = await require_staff_session(request, db)
    bar_id = session["bar_id"]
    table = await db.fetch_one(
        "SELECT id, label, is_active, session_epoch, session_closed_at FROM tables "
        "WHERE id = ? AND bar_id = ?",
        (table_id, bar_id),
    )
    if table is None:
        return JSONResponse({"detail": "Table not found"}, status_code=404)
    if not table["is_active"]:
        return JSONResponse({"detail": "Table is inactive"}, status_code=409)
    placeholders = ", ".join("?" for _ in ACTIVE_STATUSES)
    active = await db.fetch_one(
        "SELECT COUNT(*) AS count FROM orders WHERE bar_id = ? AND table_id = ? "
        f"AND status IN ({placeholders})",
        (bar_id, table_id, *ACTIVE_STATUSES),
    )
    if active is not None and active["count"] > 0:
        return JSONResponse({"detail": "Table has active orders"}, status_code=409)

    now = utc_now()
    current_epoch = int(table["session_epoch"])
    next_epoch = current_epoch + 1
    event_id = uuid4().hex
    await db.batch(
        [
            (
                "UPDATE tables SET session_epoch = session_epoch + 1, "
                "session_closed_at = ?, updated_at = ? "
                "WHERE id = ? AND bar_id = ? AND is_active = 1 AND session_epoch = ? "
                "AND NOT EXISTS (SELECT 1 FROM orders o WHERE o.bar_id = tables.bar_id "
                f"AND o.table_id = tables.id AND o.status IN ({placeholders}))",
                (now, now, table_id, bar_id, current_epoch, *ACTIVE_STATUSES),
            ),
            (
                "INSERT INTO table_session_events (id, bar_id, table_id, action, "
                "session_epoch, actor_role, actor_id, created_at) "
                "SELECT ?, ?, ?, 'closed', ?, ?, ?, ? FROM tables "
                "WHERE id = ? AND bar_id = ? AND is_active = 1 AND session_epoch = ? "
                "AND NOT EXISTS (SELECT 1 FROM table_session_events e "
                "WHERE e.bar_id = tables.bar_id AND e.table_id = tables.id "
                "AND e.session_epoch = ?)",
                (
                    event_id,
                    bar_id,
                    table_id,
                    next_epoch,
                    session["role"],
                    session.get("shift_code_id"),
                    now,
                    table_id,
                    bar_id,
                    next_epoch,
                    next_epoch,
                ),
            ),
        ]
    )
    updated = await db.fetch_one(
        "SELECT t.id, t.label, t.is_active, t.session_epoch, t.session_closed_at, "
        "(SELECT COUNT(*) FROM orders o WHERE o.bar_id = t.bar_id AND o.table_id = t.id "
        f"AND o.status IN ({placeholders})) AS active_order_count "
        "FROM tables t WHERE t.id = ? AND t.bar_id = ?",
        (*ACTIVE_STATUSES, table_id, bar_id),
    )
    if updated is None:
        return JSONResponse({"detail": "Table not found"}, status_code=404)
    event = await db.fetch_one(
        "SELECT id FROM table_session_events WHERE id = ? AND bar_id = ?",
        (event_id, bar_id),
    )
    if event is None:
        active_after = await db.fetch_one(
            "SELECT COUNT(*) AS count FROM orders WHERE bar_id = ? AND table_id = ? "
            f"AND status IN ({placeholders})",
            (bar_id, table_id, *ACTIVE_STATUSES),
        )
        detail = (
            "Table has active orders"
            if active_after is not None and active_after["count"] > 0
            else "Table session changed — refresh and retry"
        )
        return JSONResponse({"detail": detail}, status_code=409)
    return JSONResponse({"table": _staff_table_json(updated)})


def _order_payment_guard_detail(
    order: dict[str, Any], target: str
) -> str | None:
    if target == "accepted" and order["payment_status"] == "unpaid":
        return "Order must be paid before acceptance"
    if target == "cancelled":
        if order["payment_status"] == "unpaid":
            return (
                "Unpaid orders must be voided via POST /api/staff/orders/"
                f"{order['id']}/payment with action void"
            )
        if order["payment_status"] == "paid" and order["total_cents"] > 0:
            return "Paid orders cannot be cancelled"
    return None


@router.patch("/orders/{order_id}", dependencies=[Depends(reject_non_utf8_json)])
async def update_staff_order(
    order_id: str, payload: OrderStatusUpdate, request: Request, db: DbSession
) -> JSONResponse:
    session = await require_staff_session(request, db)
    order = await db.fetch_one(
        "SELECT id, bar_id, status, payment_status, total_cents FROM orders "
        "WHERE id = ? AND bar_id = ?",
        (order_id, session["bar_id"]),
    )
    if order is None:
        return JSONResponse({"detail": "Order not found"}, status_code=404)
    if payload.status not in ALLOWED_TRANSITIONS[order["status"]]:
        return JSONResponse({"detail": "Invalid status transition"}, status_code=409)
    if (
        order["payment_status"] == "unpaid"
        and order["total_cents"] == 0
        and await normalize_legacy_zero_total_order(db, session["bar_id"], order_id)
    ):
        order = {**order, "payment_status": "paid"}
    guard_detail = _order_payment_guard_detail(order, payload.status)
    if guard_detail is not None:
        return JSONResponse({"detail": guard_detail}, status_code=409)

    timestamp = utc_now()
    guard_sql = ""
    if payload.status == "accepted":
        guard_sql = " AND payment_status != 'unpaid'"
    elif payload.status == "cancelled":
        guard_sql = (
            " AND payment_status != 'unpaid' "
            "AND NOT (payment_status = 'paid' AND total_cents > 0)"
        )
    changed = await db.execute(
        "UPDATE orders SET status = ?, updated_at = ? "
        f"WHERE id = ? AND bar_id = ? AND status = ?{guard_sql}",
        (payload.status, timestamp, order_id, session["bar_id"], order["status"]),
    )
    if changed == 0:
        still_exists = await db.fetch_one(
            "SELECT id, payment_status, total_cents FROM orders "
            "WHERE id = ? AND bar_id = ?",
            (order_id, session["bar_id"]),
        )
        if still_exists is None:
            return JSONResponse({"detail": "Order not found"}, status_code=404)
        detail = _order_payment_guard_detail(still_exists, payload.status)
        return JSONResponse(
            {"detail": detail or "Invalid status transition"}, status_code=409
        )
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
    return JSONResponse((await _orders_json(db, [updated], session["bar_id"]))[0])


@router.post(
    "/orders/{order_id}/payment", dependencies=[Depends(reject_non_utf8_json)]
)
async def update_staff_order_payment(
    order_id: str, payload: PaymentActionRequest, request: Request, db: DbSession
) -> JSONResponse:
    session = await require_staff_session(request, db)
    order = await db.fetch_one(
        "SELECT id, bar_id, payment_status FROM orders WHERE id = ? AND bar_id = ?",
        (order_id, session["bar_id"]),
    )
    if order is None:
        return JSONResponse({"detail": "Order not found"}, status_code=404)
    target = PAYMENT_ACTIONS.get(payload.action)
    if target is None or target not in ALLOWED_PAYMENT_TRANSITIONS.get(
        order["payment_status"], frozenset()
    ):
        return JSONResponse({"detail": "Invalid payment transition"}, status_code=409)

    try:
        await record_order_payment_action(
            db,
            session["bar_id"],
            order_id,
            payload.action,
            actor_role=session["role"],
            reason=payload.reason,
        )
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        still_exists = await db.fetch_one(
            "SELECT id FROM orders WHERE id = ? AND bar_id = ?",
            (order_id, session["bar_id"]),
        )
        if still_exists is None:
            return JSONResponse({"detail": "Order not found"}, status_code=404)
        return JSONResponse({"detail": "Invalid payment transition"}, status_code=409)
    updated = await db.fetch_one(
        f"SELECT {ORDER_COLUMNS} FROM orders WHERE id = ? AND bar_id = ?",
        (order_id, session["bar_id"]),
    )
    assert updated is not None
    return JSONResponse((await _orders_json(db, [updated], session["bar_id"]))[0])


@router.post(
    "/orders/{order_id}/checkout-session",
    dependencies=[Depends(reject_non_utf8_json)],
)
async def create_staff_checkout_session(
    order_id: str, request: Request, db: DbSession
) -> JSONResponse:
    session = await require_staff_session(request, db)
    identity = session.get("shift_code_id") or "admin"
    return await create_or_reuse_checkout_session(
        db,
        request,
        bar_id=session["bar_id"],
        order_id=order_id,
        rate_identity=f"staff:{identity}",
        allow_table_orders=True,
    )


@router.post("/orders", dependencies=[Depends(reject_non_utf8_json)])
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
    return await create_guest_order(
        db,
        bar["slug"],
        order,
        request=request,
        actor_role=session["role"],
    )


StaffSession = Annotated[
    dict[str, Any], Depends(require_staff_roles("bartender", "server"))
]


class CategoryCreate(BaseModel):
    name: StrictStr
    sort_order: StrictInt = 0


class CategoryUpdate(BaseModel):
    name: StrictStr | None = None
    sort_order: StrictInt | None = None


class DrinkCreate(BaseModel):
    name: StrictStr
    category_id: StrictStr | None = None
    description: StrictStr = ""
    price_cents: StrictInt
    image_url: StrictStr | None = None
    is_available: StrictBool = True
    sort_order: StrictInt = 0
    kind: StrictStr = "drink"


class DrinkUpdate(BaseModel):
    name: StrictStr | None = None
    category_id: StrictStr | None = None
    description: StrictStr | None = None
    price_cents: StrictInt | None = None
    image_url: StrictStr | None = None
    is_available: StrictBool | None = None
    sort_order: StrictInt | None = None
    kind: StrictStr | None = None


def _unprocessable(detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=422)


def _clean_name(
    value: Any, max_len: int, message: str
) -> tuple[str | None, JSONResponse | None]:
    if not isinstance(value, str):
        return None, _unprocessable(message)
    trimmed = value.strip()
    if not 1 <= len(trimmed) <= max_len or not is_utf8_encodable(trimmed):
        return None, _unprocessable(message)
    return trimmed, None


def _clean_description(value: Any) -> tuple[str | None, JSONResponse | None]:
    message = f"Description must be 0-{DESCRIPTION_MAX} characters"
    if not isinstance(value, str):
        return None, _unprocessable(message)
    trimmed = value.strip()
    if len(trimmed) > DESCRIPTION_MAX or not is_utf8_encodable(trimmed):
        return None, _unprocessable(message)
    return trimmed, None


def _clean_sort_order(value: Any) -> tuple[int | None, JSONResponse | None]:
    if not isinstance(value, int) or isinstance(value, bool):
        return None, _unprocessable("sort_order must be an integer")
    return value, None


def _clean_price_cents(value: Any) -> tuple[int | None, JSONResponse | None]:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        return None, _unprocessable("price_cents must be an integer >= 0")
    return value, None


def _clean_is_available(value: Any) -> tuple[bool | None, JSONResponse | None]:
    if not isinstance(value, bool):
        return None, _unprocessable("is_available must be a boolean")
    return value, None


def _clean_kind(value: Any) -> tuple[str | None, JSONResponse | None]:
    if not isinstance(value, str) or value not in ITEM_KINDS:
        return None, _unprocessable("kind must be food or drink")
    return value, None


def _clean_image_url(value: Any) -> tuple[str | None, JSONResponse | None]:
    message = "image_url must be an http(s) URL or null"
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, _unprocessable(message)
    trimmed = value.strip()
    if not trimmed:
        return None, None
    if not is_valid_image_url(trimmed):
        return None, _unprocessable(message)
    return trimmed, None


async def _clean_category_id(
    db: DbSession, bar_id: str, value: Any
) -> tuple[str | None, JSONResponse | None]:
    message = "Category must belong to this bar"
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, _unprocessable(message)
    trimmed = value.strip()
    if not trimmed:
        return None, None
    if await fetch_category(db, bar_id, trimmed) is None:
        return None, _unprocessable(message)
    return trimmed, None


@router.get("/menu/categories")
async def list_staff_categories(session: StaffSession, db: DbSession) -> JSONResponse:
    rows = await fetch_categories(db, session["bar_id"])
    return JSONResponse({"categories": [category_json(row) for row in rows]})


@router.post("/menu/categories", dependencies=[Depends(reject_non_utf8_json)])
async def create_staff_category(
    payload: CategoryCreate, session: StaffSession, db: DbSession
) -> JSONResponse:
    name, error = _clean_name(
        payload.name, CATEGORY_NAME_MAX, "Category name must be 1-80 characters"
    )
    if error is not None:
        return error
    sort_order, error = _clean_sort_order(payload.sort_order)
    if error is not None:
        return error
    assert name is not None and sort_order is not None

    category_id = uuid4().hex
    now = utc_now()
    await db.execute(
        "INSERT INTO categories (id, bar_id, name, sort_order, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (category_id, session["bar_id"], name, sort_order, now, now),
    )
    row = await fetch_category(db, session["bar_id"], category_id)
    assert row is not None
    return JSONResponse({"category": category_json(row)}, status_code=201)


@router.patch(
    "/menu/categories/{category_id}", dependencies=[Depends(reject_non_utf8_json)]
)
async def update_staff_category(
    category_id: str,
    payload: CategoryUpdate,
    session: StaffSession,
    db: DbSession,
) -> JSONResponse:
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return _unprocessable("No fields to update")
    changes: dict[str, Any] = {}
    if "name" in updates:
        name, error = _clean_name(
            updates["name"], CATEGORY_NAME_MAX, "Category name must be 1-80 characters"
        )
        if error is not None:
            return error
        changes["name"] = name
    if "sort_order" in updates:
        sort_order, error = _clean_sort_order(updates["sort_order"])
        if error is not None:
            return error
        changes["sort_order"] = sort_order

    row = await fetch_category(db, session["bar_id"], category_id)
    if row is None:
        return JSONResponse({"detail": "Category not found"}, status_code=404)
    updated = {**row, **changes}
    await db.execute(
        "UPDATE categories SET name = ?, sort_order = ?, updated_at = ? "
        "WHERE id = ? AND bar_id = ?",
        (updated["name"], updated["sort_order"], utc_now(), category_id, session["bar_id"]),
    )
    return JSONResponse({"category": category_json(updated)})


@router.delete("/menu/categories/{category_id}")
async def delete_staff_category(
    category_id: str, session: StaffSession, db: DbSession
) -> Response:
    row = await fetch_category(db, session["bar_id"], category_id)
    if row is None:
        return JSONResponse({"detail": "Category not found"}, status_code=404)
    await db.execute_many(
        [
            (
                "UPDATE drinks SET category_id = NULL, updated_at = ? "
                "WHERE bar_id = ? AND category_id = ?",
                (utc_now(), session["bar_id"], category_id),
            ),
            (
                "DELETE FROM categories WHERE id = ? AND bar_id = ?",
                (category_id, session["bar_id"]),
            ),
        ]
    )
    return Response(status_code=204)


@router.get("/menu/drinks")
async def list_staff_drinks(session: StaffSession, db: DbSession) -> JSONResponse:
    rows = await fetch_drinks(db, session["bar_id"])
    return JSONResponse({"drinks": [drink_json(row) for row in rows]})


@router.post("/menu/drinks", dependencies=[Depends(reject_non_utf8_json)])
async def create_staff_drink(
    payload: DrinkCreate, session: StaffSession, db: DbSession
) -> JSONResponse:
    name, error = _clean_name(
        payload.name, DRINK_NAME_MAX, "Drink name must be 1-80 characters"
    )
    if error is not None:
        return error
    category_id, error = await _clean_category_id(
        db, session["bar_id"], payload.category_id
    )
    if error is not None:
        return error
    description, error = _clean_description(payload.description)
    if error is not None:
        return error
    price_cents, error = _clean_price_cents(payload.price_cents)
    if error is not None:
        return error
    image_url, error = _clean_image_url(payload.image_url)
    if error is not None:
        return error
    is_available, error = _clean_is_available(payload.is_available)
    if error is not None:
        return error
    sort_order, error = _clean_sort_order(payload.sort_order)
    if error is not None:
        return error
    kind, error = _clean_kind(payload.kind)
    if error is not None:
        return error
    assert (
        name is not None
        and description is not None
        and price_cents is not None
        and is_available is not None
        and sort_order is not None
        and kind is not None
    )

    drink_id = uuid4().hex
    now = utc_now()
    await db.execute(
        "INSERT INTO drinks (id, bar_id, category_id, name, description, price_cents, "
        "image_url, is_available, sort_order, kind, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            drink_id,
            session["bar_id"],
            category_id,
            name,
            description,
            price_cents,
            image_url,
            int(is_available),
            sort_order,
            kind,
            now,
            now,
        ),
    )
    row = await fetch_drink(db, session["bar_id"], drink_id)
    assert row is not None
    return JSONResponse({"drink": drink_json(row)}, status_code=201)


@router.patch(
    "/menu/drinks/{drink_id}", dependencies=[Depends(reject_non_utf8_json)]
)
async def update_staff_drink(
    drink_id: str,
    payload: DrinkUpdate,
    session: StaffSession,
    db: DbSession,
) -> JSONResponse:
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return _unprocessable("No fields to update")
    changes: dict[str, Any] = {}
    if "name" in updates:
        name, error = _clean_name(
            updates["name"], DRINK_NAME_MAX, "Drink name must be 1-80 characters"
        )
        if error is not None:
            return error
        changes["name"] = name
    if "category_id" in updates:
        category_id, error = await _clean_category_id(
            db, session["bar_id"], updates["category_id"]
        )
        if error is not None:
            return error
        changes["category_id"] = category_id
    if "description" in updates:
        description, error = _clean_description(updates["description"])
        if error is not None:
            return error
        changes["description"] = description
    if "price_cents" in updates:
        price_cents, error = _clean_price_cents(updates["price_cents"])
        if error is not None:
            return error
        changes["price_cents"] = price_cents
    if "image_url" in updates:
        image_url, error = _clean_image_url(updates["image_url"])
        if error is not None:
            return error
        changes["image_url"] = image_url
    if "is_available" in updates:
        is_available, error = _clean_is_available(updates["is_available"])
        if error is not None:
            return error
        changes["is_available"] = int(is_available)
    if "sort_order" in updates:
        sort_order, error = _clean_sort_order(updates["sort_order"])
        if error is not None:
            return error
        changes["sort_order"] = sort_order
    if "kind" in updates:
        kind, error = _clean_kind(updates["kind"])
        if error is not None:
            return error
        changes["kind"] = kind

    row = await fetch_drink(db, session["bar_id"], drink_id)
    if row is None:
        return JSONResponse({"detail": "Drink not found"}, status_code=404)
    updated = {**row, **changes}
    await db.execute(
        "UPDATE drinks SET category_id = ?, name = ?, description = ?, price_cents = ?, "
        "image_url = ?, is_available = ?, sort_order = ?, kind = ?, updated_at = ? "
        "WHERE id = ? AND bar_id = ?",
        (
            updated["category_id"],
            updated["name"],
            updated["description"],
            updated["price_cents"],
            updated["image_url"],
            updated["is_available"],
            updated["sort_order"],
            updated.get("kind") or "drink",
            utc_now(),
            drink_id,
            session["bar_id"],
        ),
    )
    return JSONResponse({"drink": drink_json(updated)})


@router.delete("/menu/drinks/{drink_id}")
async def delete_staff_drink(drink_id: str, session: StaffSession, db: DbSession) -> Response:
    row = await fetch_drink(db, session["bar_id"], drink_id)
    if row is None:
        return JSONResponse({"detail": "Drink not found"}, status_code=404)
    await db.execute(
        "DELETE FROM drinks WHERE id = ? AND bar_id = ?",
        (drink_id, session["bar_id"]),
    )
    return Response(status_code=204)
