"""Public / guest routes: `/api/bars/*` — public menu, guest orders, guest order status
(issues #2, #3, #4, #8).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from deps import DbSession
from menu import fetch_public_menu

router = APIRouter(prefix="/api/bars", tags=["public"])

TrimmedToken = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
TrimmedShort = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
TrimmedNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
TrimmedItemNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


class OrderItemIn(BaseModel):
    drink_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    quantity: int = Field(ge=1, le=99)
    note: TrimmedItemNote = ""


class OrderCreate(BaseModel):
    guest_token: TrimmedToken
    guest_name: TrimmedShort = ""
    note: TrimmedNote = ""
    items: list[OrderItemIn] = Field(min_length=1, max_length=100)


@router.get("/{slug}")
async def public_menu(slug: str, db: DbSession) -> JSONResponse:
    menu = await fetch_public_menu(db, slug)
    if menu is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    return JSONResponse(menu)


async def create_guest_order(db: DbSession, slug: str, payload: OrderCreate) -> JSONResponse:
    bar = await db.fetch_one(
        "SELECT id, payments_enabled FROM bars WHERE slug = ?", (slug,)
    )
    if bar is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)

    resolved: list[tuple[OrderItemIn, dict[str, Any]]] = []
    for item in payload.items:
        drink = await db.fetch_one(
            "SELECT id, name, price_cents, is_available FROM drinks "
            "WHERE id = ? AND bar_id = ?",
            (item.drink_id, bar["id"]),
        )
        if drink is None:
            return JSONResponse({"detail": "Drink not found"}, status_code=404)
        if not drink["is_available"]:
            return JSONResponse({"detail": "Drink is not available"}, status_code=409)
        resolved.append((item, drink))

    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    order_id = uuid4().hex
    payment_status = "unpaid" if bar["payments_enabled"] else "not_required"
    total_cents = sum(drink["price_cents"] * item.quantity for item, drink in resolved)

    statements: list[tuple[str, tuple[Any, ...]]] = [
        (
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, payment_status, "
            "total_cents, note, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)",
            (
                order_id,
                bar["id"],
                payload.guest_token,
                payload.guest_name,
                payment_status,
                total_cents,
                payload.note,
                now,
                now,
            ),
        )
    ]
    response_items = []
    for item, drink in resolved:
        item_id = uuid4().hex
        statements.append(
            (
                "INSERT INTO order_items (id, order_id, drink_id, drink_name, "
                "unit_price_cents, quantity, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    item_id,
                    order_id,
                    drink["id"],
                    drink["name"],
                    drink["price_cents"],
                    item.quantity,
                    item.note,
                ),
            )
        )
        response_items.append(
            {
                "id": item_id,
                "drink_id": drink["id"],
                "drink_name": drink["name"],
                "unit_price_cents": drink["price_cents"],
                "quantity": item.quantity,
                "note": item.note,
            }
        )
    statements.append(
        (
            "INSERT INTO order_events (id, order_id, status, actor_role, created_at) "
            "VALUES (?, ?, 'pending', 'guest', ?)",
            (uuid4().hex, order_id, now),
        )
    )
    await db.batch(statements)

    return JSONResponse(
        {
            "id": order_id,
            "guest_name": payload.guest_name,
            "status": "pending",
            "payment_status": payment_status,
            "total_cents": total_cents,
            "note": payload.note,
            "created_at": now,
            "updated_at": now,
            "items": response_items,
        },
        status_code=201,
    )


@router.post("/{slug}/orders", status_code=201)
async def create_order(slug: str, payload: OrderCreate, db: DbSession) -> JSONResponse:
    return await create_guest_order(db, slug, payload)
