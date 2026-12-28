from __future__ import annotations

import asyncio
import re

from fastapi.testclient import TestClient

from local_db import LocalDatabase

NOW = "2026-12-21T00:00:00Z"
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

ORDER_KEYS = {
    "id",
    "guest_name",
    "status",
    "payment_status",
    "total_cents",
    "currency",
    "price_exponent_mode",
    "table_id",
    "table_label",
    "payment_state",
    "checkout_url",
    "expires_at",
    "note",
    "created_at",
    "updated_at",
    "items",
    "status_history",
}
ITEM_KEYS = {"id", "drink_id", "drink_name", "unit_price_cents", "quantity", "note"}
EVENT_KEYS = {"id", "status", "actor_role", "created_at"}


def _insert_bar(db: LocalDatabase, bar_id: str, slug: str, name: str = "My Bar") -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, name, "", "USD", 0, NOW, NOW),
        )
    )


def _insert_order(
    db: LocalDatabase,
    order_id: str,
    bar_id: str,
    guest_token: str,
    *,
    guest_name: str = "",
    status: str = "pending",
    payment_status: str = "not_required",
    total_cents: int = 0,
    note: str = "",
    created_at: str = NOW,
    updated_at: str = NOW,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
            "payment_status, total_cents, note, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                order_id,
                bar_id,
                guest_token,
                guest_name,
                status,
                payment_status,
                total_cents,
                note,
                created_at,
                updated_at,
            ),
        )
    )


def _insert_drink(db: LocalDatabase, drink_id: str, bar_id: str, name: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, name, price_cents, is_available, created_at, "
            "updated_at) VALUES (?, ?, ?, 0, 1, ?, ?)",
            (drink_id, bar_id, name, NOW, NOW),
        )
    )


def _insert_item(
    db: LocalDatabase,
    item_id: str,
    order_id: str,
    drink_name: str,
    *,
    drink_id: str | None = "drink-1",
    unit_price_cents: int = 1200,
    quantity: int = 1,
    note: str = "",
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO order_items (id, order_id, drink_id, drink_name, "
            "unit_price_cents, quantity, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (item_id, order_id, drink_id, drink_name, unit_price_cents, quantity, note),
        )
    )


def _insert_event(
    db: LocalDatabase,
    event_id: str,
    order_id: str,
    status: str,
    actor_role: str,
    created_at: str = NOW,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO order_events (id, order_id, status, actor_role, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (event_id, order_id, status, actor_role, created_at),
        )
    )


def test_get_order_returns_items_status_history_total_and_payment_status(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni")
    _insert_drink(db, "drink-margarita", "bar-1", "Margarita")
    _insert_order(
        db,
        "order-1",
        "bar-1",
        "guest-1",
        guest_name="Alex",
        status="preparing",
        payment_status="not_required",
        total_cents=2300,
        note="No ice please",
        created_at="2026-12-21T00:10:00Z",
        updated_at="2026-12-21T00:14:00Z",
    )
    _insert_item(
        db,
        "item-1",
        "order-1",
        "Negroni",
        drink_id="drink-negroni",
        unit_price_cents=1200,
        quantity=1,
        note="extra orange",
    )
    _insert_item(
        db,
        "item-2",
        "order-1",
        "Margarita",
        drink_id="drink-margarita",
        unit_price_cents=1100,
        quantity=1,
        note="",
    )
    _insert_event(db, "ev-1", "order-1", "pending", "guest", "2026-12-21T00:10:00Z")
    _insert_event(db, "ev-2", "order-1", "accepted", "staff", "2026-12-21T00:12:00Z")
    _insert_event(db, "ev-3", "order-1", "preparing", "staff", "2026-12-21T00:14:00Z")

    response = client.get("/api/bars/my-bar/orders/order-1?guest_token=guest-1")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == ORDER_KEYS
    assert "guest_token" not in body and "bar_id" not in body
    assert body["id"] == "order-1"
    assert body["guest_name"] == "Alex"
    assert body["status"] == "preparing"
    assert body["payment_status"] == "not_required"
    assert body["total_cents"] == 2300
    assert isinstance(body["total_cents"], int)
    assert body["note"] == "No ice please"
    assert body["created_at"] == "2026-12-21T00:10:00Z"
    assert body["updated_at"] == "2026-12-21T00:14:00Z"
    assert TIMESTAMP_Z.match(body["created_at"])
    assert TIMESTAMP_Z.match(body["updated_at"])

    assert [item["id"] for item in body["items"]] == ["item-1", "item-2"]
    for item in body["items"]:
        assert set(item) == ITEM_KEYS
    assert body["items"][0] == {
        "id": "item-1",
        "drink_id": "drink-negroni",
        "drink_name": "Negroni",
        "unit_price_cents": 1200,
        "quantity": 1,
        "note": "extra orange",
    }
    assert body["items"][1]["note"] == ""

    assert [event["id"] for event in body["status_history"]] == ["ev-1", "ev-2", "ev-3"]
    for event in body["status_history"]:
        assert set(event) == EVENT_KEYS
        assert TIMESTAMP_Z.match(event["created_at"])
    assert body["status_history"][0] == {
        "id": "ev-1",
        "status": "pending",
        "actor_role": "guest",
        "created_at": "2026-12-21T00:10:00Z",
    }
    assert [event["status"] for event in body["status_history"]] == [
        "pending",
        "accepted",
        "preparing",
    ]


def test_get_order_requires_non_blank_guest_token(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_order(db, "order-1", "bar-1", "guest-1")

    missing = client.get("/api/bars/my-bar/orders/order-1")
    assert missing.status_code == 422
    assert "detail" in missing.json()

    for token in ("", "   ", "x" * 101):
        response = client.get(
            "/api/bars/my-bar/orders/order-1", params={"guest_token": token}
        )
        assert response.status_code == 422, token
        assert response.json() == {"detail": "Invalid guest_token"}

    missing_list = client.get("/api/bars/my-bar/orders")
    assert missing_list.status_code == 422
    assert "detail" in missing_list.json()

    for token in ("", "   ", "x" * 101):
        response = client.get("/api/bars/my-bar/orders", params={"guest_token": token})
        assert response.status_code == 422, token
        assert response.json() == {"detail": "Invalid guest_token"}


def test_get_order_hides_other_guests_and_cross_bar_orders_with_404(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar", name="Other Bar")
    _insert_order(
        db,
        "order-1",
        "bar-1",
        "guest-1",
        guest_name="Alex",
        note="Secret note",
    )
    _insert_order(
        db,
        "order-other-guest",
        "bar-1",
        "guest-2",
        guest_name="Sam",
        note="Sam secret",
    )
    _insert_order(db, "order-other-bar", "bar-2", "guest-1", guest_name="Other Bar Guest")

    cases = [
        ("my-bar", "order-1", "guest-2"),
        ("my-bar", "order-other-guest", "guest-1"),
        ("other-bar", "order-1", "guest-1"),
        ("other-bar", "order-other-bar", "guest-2"),
        ("my-bar", "missing-order", "guest-1"),
    ]
    for slug, order_id, token in cases:
        response = client.get(
            f"/api/bars/{slug}/orders/{order_id}", params={"guest_token": token}
        )
        assert response.status_code == 404, (slug, order_id, token)
        assert response.json() == {"detail": "Order not found"}
        assert "Alex" not in response.text
        assert "Sam" not in response.text
        assert "Secret note" not in response.text
        assert "guest-1" not in response.text
        assert "guest-2" not in response.text
        assert "Other Bar" not in response.text
        assert "Other Bar Guest" not in response.text

    unknown_bar = client.get(
        "/api/bars/unknown-bar/orders/order-1", params={"guest_token": "guest-1"}
    )
    assert unknown_bar.status_code == 404
    assert unknown_bar.json() == {"detail": "Bar not found"}
    assert "Alex" not in unknown_bar.text


def test_list_orders_returns_only_callers_orders_newest_first_and_capped(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    for index in range(22):
        _insert_order(
            db,
            f"order-{index:02d}",
            "bar-1",
            "guest-1",
            created_at=f"2026-12-21T00:{index:02d}:00Z",
            updated_at=f"2026-12-21T00:{index:02d}:00Z",
        )
    _insert_order(db, "order-other-guest", "bar-1", "guest-2", guest_name="Sam")
    _insert_order(db, "order-other-bar", "bar-2", "guest-1", guest_name="Other")

    # Same timestamp tie-break: later insertion wins on rowid.
    _insert_order(db, "order-tie-a", "bar-1", "guest-tie", created_at="2026-12-20T00:00:00Z")
    _insert_order(db, "order-tie-b", "bar-1", "guest-tie", created_at="2026-12-20T00:00:00Z")
    tie = client.get("/api/bars/my-bar/orders", params={"guest_token": "guest-tie"})
    assert tie.status_code == 200
    assert [order["id"] for order in tie.json()["orders"]] == [
        "order-tie-b",
        "order-tie-a",
    ]

    response = client.get("/api/bars/my-bar/orders", params={"guest_token": "guest-1"})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"orders"}
    orders = body["orders"]
    assert len(orders) == 20
    assert [order["id"] for order in orders] == [
        f"order-{index:02d}" for index in range(21, 1, -1)
    ]
    assert all(set(order) == ORDER_KEYS for order in orders)
    assert all("guest_token" not in order and "bar_id" not in order for order in orders)
    assert "Sam" not in response.text
    assert "Other" not in response.text
    assert "order-other-guest" not in response.text
    assert "order-other-bar" not in response.text


def test_list_orders_empty_unknown_bar_and_invalid_token(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")

    empty = client.get("/api/bars/my-bar/orders", params={"guest_token": "nobody"})
    assert empty.status_code == 200
    assert empty.json() == {"orders": []}

    unknown = client.get("/api/bars/nope/orders", params={"guest_token": "guest-1"})
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "Bar not found"}

    for token in ("", "   ", "y" * 101):
        response = client.get("/api/bars/my-bar/orders", params={"guest_token": token})
        assert response.status_code == 422
        assert response.json() == {"detail": "Invalid guest_token"}


def test_get_order_returns_cancelled_order_with_null_drink_id(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_order(
        db,
        "order-cancelled",
        "bar-1",
        "guest-1",
        status="cancelled",
        payment_status="void",
        total_cents=900,
        updated_at="2026-12-21T00:05:00Z",
    )
    _insert_item(
        db,
        "item-removed",
        "order-cancelled",
        "Red Wine",
        drink_id=None,
        unit_price_cents=900,
        quantity=1,
        note="",
    )
    _insert_event(db, "ev-1", "order-cancelled", "pending", "guest", NOW)
    _insert_event(
        db, "ev-2", "order-cancelled", "cancelled", "staff", "2026-12-21T00:05:00Z"
    )

    response = client.get(
        "/api/bars/my-bar/orders/order-cancelled", params={"guest_token": "guest-1"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "cancelled"
    assert body["payment_status"] == "void"
    assert body["items"][0]["drink_id"] is None
    assert [event["status"] for event in body["status_history"]] == ["pending", "cancelled"]
    assert body["status_history"][1]["actor_role"] == "staff"
