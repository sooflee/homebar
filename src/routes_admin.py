"""Admin routes: `/api/admin/*` — bar settings, shift-code management, order history
(issues #5, #9, #10).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from auth import (
    RESERVED_SLUGS,
    STAFF_ROLES,
    bar_json,
    generate_shift_code,
    hash_shift_code,
    is_utf8_encodable,
    is_valid_slug,
    load_admin_session,
    normalize_slug,
    session_secret,
    utc_now,
)
from deps import DbSession
from payments import (
    PAYMENT_REVIEW_DETAIL_MAX,
    fetch_order_payment_states,
    fetch_payment_reviews,
    payments_configured,
    resolve_payment_review,
)
from routes_public import reject_non_utf8_json

router = APIRouter(prefix="/api/admin", tags=["admin"])

_EXPIRES_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
OrderStatus = Literal[
    "pending", "accepted", "preparing", "ready", "served", "cancelled"
]
ReviewStatus = Literal["open", "resolved", "ignored"]


class BarUpdateRequest(BaseModel):
    name: Any = None
    tagline: Any = None
    slug: Any = None
    currency: Any = None
    payments_enabled: Any = None


class PaymentReviewUpdateRequest(BaseModel):
    resolution_status: Any = None


def _payment_review_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "order_id": row["order_id"],
        "payment_session_id": row["payment_session_id"],
        "source": row["source"],
        "reason": row["reason"],
        "detail": (row["detail"] or "")[:PAYMENT_REVIEW_DETAIL_MAX],
        "provider_event_id": row["provider_event_id"],
        "resolution_status": row["resolution_status"],
        "created_at": row["created_at"],
        "resolved_at": row["resolved_at"],
    }


def _admin_bar_json(bar: dict[str, Any], request: Request) -> dict[str, Any]:
    """Admin bar shape: public fields plus the server-side payments readiness flag."""
    return {**bar_json(bar), "payments_configured": payments_configured(request)}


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


async def _require_admin(request: Request, db: DbSession) -> dict[str, Any]:
    """Auth dependency: runs before FastAPI validates query parameters."""
    user, error = await _admin_user(request, db)
    if error is not None:
        raise HTTPException(
            status_code=error.status_code or 500,
            detail=json.loads(error.body)["detail"],
        )
    assert user is not None
    return user


@router.get("/bar")
async def get_admin_bar(request: Request, db: DbSession) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    bar = await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled, price_exponent_mode "
        "FROM bars WHERE id = ?",
        (user["bar_id"],),
    )
    if bar is None:
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)
    return JSONResponse(_admin_bar_json(bar, request))


@router.patch("/bar", dependencies=[Depends(reject_non_utf8_json)])
async def update_admin_bar(
    payload: BarUpdateRequest, request: Request, db: DbSession
) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error

    supplied = payload.model_dump(exclude_unset=True)
    changes: dict[str, Any] = {}
    if "name" in supplied:
        value = supplied["name"]
        name = value.strip() if isinstance(value, str) else ""
        if not isinstance(value, str) or not 1 <= len(name) <= 80 or not is_utf8_encodable(name):
            return JSONResponse({"detail": "Bar name must be 1-80 characters"}, status_code=422)
        changes["name"] = name
    if "tagline" in supplied:
        value = supplied["tagline"]
        tagline = value.strip() if isinstance(value, str) else ""
        if (
            not isinstance(value, str)
            or len(tagline) > 120
            or not is_utf8_encodable(tagline)
        ):
            return JSONResponse(
                {"detail": "Tagline must be at most 120 characters"}, status_code=422
            )
        changes["tagline"] = tagline
    if "slug" in supplied:
        value = supplied["slug"]
        if not isinstance(value, str):
            return JSONResponse({"detail": "Invalid slug"}, status_code=422)
        value = normalize_slug(value)
        if value in RESERVED_SLUGS:
            return JSONResponse({"detail": "Slug is reserved"}, status_code=422)
        if not is_valid_slug(value):
            return JSONResponse({"detail": "Invalid slug"}, status_code=422)
        changes["slug"] = value
    if "currency" in supplied:
        value = supplied["currency"]
        currency = value.strip().upper() if isinstance(value, str) else ""
        if (
            not isinstance(value, str)
            or not is_utf8_encodable(currency)
            or _CURRENCY_RE.fullmatch(currency) is None
        ):
            return JSONResponse({"detail": "Currency must be a 3-letter code"}, status_code=422)
        changes["currency"] = currency
    if "payments_enabled" in supplied:
        value = supplied["payments_enabled"]
        if not isinstance(value, bool):
            return JSONResponse(
                {"detail": "Payments enabled must be a boolean"}, status_code=422
            )
        changes["payments_enabled"] = int(value)
    if changes.get("payments_enabled") == 1 and not payments_configured(request):
        return JSONResponse(
            {"detail": "Payments provider is not configured"}, status_code=409
        )

    bar = await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled, price_exponent_mode "
        "FROM bars WHERE id = ?",
        (user["bar_id"],),
    )
    if bar is None:
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)
    if not changes:
        return JSONResponse(_admin_bar_json(bar, request))

    if "slug" in changes:
        conflict = await db.fetch_one(
            "SELECT id FROM bars WHERE slug = ? AND id != ?",
            (changes["slug"], user["bar_id"]),
        )
        if conflict is not None:
            return JSONResponse({"detail": "Slug is already taken"}, status_code=409)

    updated = {**bar, **changes}
    try:
        await db.execute(
            "UPDATE bars SET name = ?, tagline = ?, slug = ?, currency = ?, "
            "payments_enabled = ?, updated_at = ? WHERE id = ?",
            (
                updated["name"],
                updated["tagline"],
                updated["slug"],
                updated["currency"],
                updated["payments_enabled"],
                utc_now(),
                user["bar_id"],
            ),
        )
    except Exception:
        if "slug" in changes and (
            await db.fetch_one(
                "SELECT id FROM bars WHERE slug = ? AND id != ?",
                (changes["slug"], user["bar_id"]),
            )
            is not None
        ):
            return JSONResponse({"detail": "Slug is already taken"}, status_code=409)
        raise
    return JSONResponse(_admin_bar_json(updated, request))


@router.post("/shift-codes", dependencies=[Depends(reject_non_utf8_json)])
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


@router.get("/payment-reviews")
async def list_admin_payment_reviews(
    user: Annotated[dict[str, Any], Depends(_require_admin)],
    db: DbSession,
    status: ReviewStatus | None = None,
) -> JSONResponse:
    reviews = await fetch_payment_reviews(db, user["bar_id"], status=status)
    return JSONResponse(
        {"payment_reviews": [_payment_review_json(review) for review in reviews]}
    )


@router.patch("/payment-reviews/{review_id}", dependencies=[Depends(reject_non_utf8_json)])
async def update_admin_payment_review(
    review_id: str,
    payload: PaymentReviewUpdateRequest,
    user: Annotated[dict[str, Any], Depends(_require_admin)],
    db: DbSession,
) -> JSONResponse:
    resolution_status = payload.resolution_status
    if not isinstance(resolution_status, str) or resolution_status not in (
        "resolved",
        "ignored",
    ):
        return JSONResponse(
            {"detail": "resolution_status must be resolved or ignored"},
            status_code=422,
        )
    review = await resolve_payment_review(db, user["bar_id"], review_id, resolution_status)
    if review is None:
        return JSONResponse({"detail": "Payment review not found"}, status_code=404)
    return JSONResponse(_payment_review_json(review))


@router.get("/orders")
async def list_admin_orders(
    user: Annotated[dict[str, Any], Depends(_require_admin)],
    db: DbSession,
    status: OrderStatus | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=2**63 - 1),
) -> JSONResponse:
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
    # Fetch the page and its items in a single statement so the page cannot drift
    # between queries, and the bound-parameter count stays well under D1's 100 cap.
    rows = await db.fetch_all(
        "SELECT p.id, p.guest_name, p.status, p.payment_status, p.total_cents, "
        "p.currency, p.price_exponent_mode, p.note, "
        "p.table_id, p.table_label, "
        "p.created_at, p.updated_at, oi.id AS item_id, oi.drink_id, oi.drink_name, "
        "oi.unit_price_cents, oi.quantity, oi.note AS item_note "
        f"FROM (SELECT o.id, o.guest_name, o.status, o.payment_status, o.total_cents, "
        "COALESCE(o.currency, (SELECT b.currency FROM bars b WHERE b.id = o.bar_id)) "
        "AS currency, "
        "COALESCE(o.price_exponent_mode, 'legacy_100') AS price_exponent_mode, "
        "o.table_id, "
        "(SELECT t.label FROM tables t WHERE t.id = o.table_id) AS table_label, "
        f"o.note, o.created_at, o.updated_at, o.rowid AS order_seq "
        f"FROM orders o WHERE {where_sql} "
        "ORDER BY o.created_at DESC, o.rowid DESC LIMIT ? OFFSET ?) p "
        "JOIN orders o ON o.id = p.id AND o.bar_id = ? "
        "LEFT JOIN order_items oi ON oi.order_id = p.id "
        "ORDER BY p.created_at DESC, p.order_seq DESC, oi.rowid ASC",
        (*params, limit, offset, user["bar_id"]),
    )

    orders_by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        order = orders_by_id.get(row["id"])
        if order is None:
            order = {
                "id": row["id"],
                "guest_name": row["guest_name"],
                "status": row["status"],
                "payment_status": row["payment_status"],
                "total_cents": row["total_cents"],
                "currency": row["currency"],
                "price_exponent_mode": row["price_exponent_mode"] or "legacy_100",
                "table_id": row["table_id"],
                "table_label": row["table_label"],
                "payment_state": None,
                "checkout_url": None,
                "expires_at": None,
                "note": row["note"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "items": [],
            }
            orders_by_id[row["id"]] = order
        if row["item_id"] is not None:
            order["items"].append(
                {
                    "id": row["item_id"],
                    "drink_id": row["drink_id"],
                    "drink_name": row["drink_name"],
                    "unit_price_cents": row["unit_price_cents"],
                    "quantity": row["quantity"],
                    "note": row["item_note"],
                }
            )

    payment_states = await fetch_order_payment_states(
        db, user["bar_id"], list(orders_by_id)
    )
    for order_id, state in payment_states.items():
        order = orders_by_id.get(order_id)
        if order is not None:
            order.update(state)

    return JSONResponse(
        {
            "orders": list(orders_by_id.values()),
            "total": total,
            "limit": limit,
            "offset": offset,
        }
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
