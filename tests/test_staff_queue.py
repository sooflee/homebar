from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth import hash_shift_code
from local_db import LocalDatabase
from main import create_app

SECRET = "test-session-secret"
NOW = "2026-12-21T00:00:00Z"
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
ORDER_KEYS = {
    "id",
    "guest_name",
    "status",
    "payment_status",
    "total_cents",
    "currency",
    "price_exponent_mode",
    "payment_state",
    "checkout_url",
    "expires_at",
    "note",
    "created_at",
    "updated_at",
    "items",
}
ITEM_KEYS = {
    "id",
    "drink_id",
    "drink_name",
    "unit_price_cents",
    "quantity",
    "note",
}


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)


def _client(db: LocalDatabase) -> TestClient:
    app = create_app()
    app.state.db = db
    return TestClient(app)


def _insert_bar(
    db: LocalDatabase,
    bar_id: str,
    slug: str,
    *,
    name: str = "My Bar",
    payments_enabled: int = 0,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, name, "Cocktails at home", "USD", payments_enabled, NOW, NOW),
        )
    )


def _insert_drink(
    db: LocalDatabase,
    drink_id: str,
    bar_id: str,
    name: str,
    *,
    price_cents: int = 1200,
    is_available: int = 1,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, name, price_cents, is_available, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (drink_id, bar_id, name, price_cents, is_available, NOW, NOW),
        )
    )


def _insert_shift_code(
    db: LocalDatabase, bar_id: str, code: str, role: str = "bartender"
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO shift_codes (id, bar_id, code_hash, label, role, created_by, "
            "created_at, expires_at, revoked_at) VALUES (?, ?, ?, ?, ?, NULL, ?, NULL, NULL)",
            (f"shift-{bar_id}-{role}", bar_id, hash_shift_code(code), role, role, NOW),
        )
    )


def _staff_client(db: LocalDatabase, code: str) -> TestClient:
    client = _client(db)
    response = client.post("/api/staff/session", json={"code": code})
    assert response.status_code == 200
    return client


def _insert_order(
    db: LocalDatabase,
    order_id: str,
    bar_id: str,
    *,
    status: str = "pending",
    guest_name: str = "Guest",
    guest_token: str = "token",
    created_at: str = NOW,
    updated_at: str | None = None,
    total_cents: int = 0,
    payment_status: str = "not_required",
    note: str = "",
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, payment_status, "
            "total_cents, note, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                updated_at or created_at,
            ),
        )
    )


def _insert_item(
    db: LocalDatabase,
    item_id: str,
    order_id: str,
    *,
    drink_id: str | None = "drink-negroni",
    drink_name: str = "Negroni",
    unit_price_cents: int = 1200,
    quantity: int = 1,
    note: str = "",
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO order_items (id, order_id, drink_id, drink_name, unit_price_cents, "
            "quantity, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (item_id, order_id, drink_id, drink_name, unit_price_cents, quantity, note),
        )
    )


def _insert_event(
    db: LocalDatabase, event_id: str, order_id: str, status: str, actor_role: str = "guest"
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO order_events (id, order_id, status, actor_role, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (event_id, order_id, status, actor_role, NOW),
        )
    )


def _counts(db: LocalDatabase) -> tuple[int, int, int]:
    orders = asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM orders"))
    items = asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM order_items"))
    events = asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM order_events"))
    assert orders is not None and items is not None and events is not None
    return orders["n"], items["n"], events["n"]


def _count(db: LocalDatabase, table: str) -> int:
    row = asyncio.run(db.fetch_one(f"SELECT COUNT(*) AS count FROM {table}"))
    assert row is not None
    return row["count"]


def _post_json_ascii(client: TestClient, path: str, body: dict):
    """Send JSON with ``\\uXXXX`` escapes (httpx's json= uses ensure_ascii=False)."""
    return client.post(
        path,
        content=json.dumps(body).encode("ascii"),
        headers={"Content-Type": "application/json"},
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"guest_name": "Alex\ud800"},
        {"note": "No ice\ud800"},
        {"items": [{"drink_id": "drink\ud800", "quantity": 1, "note": "x"}]},
        {"items": [{"drink_id": "drink-negroni", "quantity": 1, "note": "x\ud800"}]},
        {"\ud800": "x"},
    ],
)
def test_staff_create_order_rejects_non_utf8_encodable_strings(
    db: LocalDatabase, overrides: dict
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0001")
    staff = _staff_client(db, "BAR1-CODE-0001")
    body = {
        "guest_name": "Alex",
        "note": "No ice",
        "items": [{"drink_id": "drink-negroni", "quantity": 1, "note": "x"}],
        **overrides,
    }

    response = _post_json_ascii(staff, "/api/staff/orders", body)

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid UTF-8 string"}
    assert _counts(db) == (0, 0, 0)
    assert _count(db, "server_errors") == 0


def test_staff_create_order_accepts_paired_surrogate_escape(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0001")
    staff = _staff_client(db, "BAR1-CODE-0001")

    response = _post_json_ascii(
        staff,
        "/api/staff/orders",
        {
            "guest_name": "ok \ud83d\ude00",
            "note": "",
            "items": [{"drink_id": "drink-negroni", "quantity": 1, "note": "\ud83d\ude00"}],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["guest_name"] == "ok \U0001f600"
    assert body["items"][0]["note"] == "\U0001f600"
    order_row = asyncio.run(db.fetch_one("SELECT guest_name FROM orders"))
    item_row = asyncio.run(db.fetch_one("SELECT note FROM order_items"))
    assert order_row is not None and order_row["guest_name"] == "ok \U0001f600"
    assert item_row is not None and item_row["note"] == "\U0001f600"


def test_list_active_queue_is_oldest_first_with_items_and_bar_scoped(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni")
    _insert_drink(db, "drink-margarita", "bar-1", "Margarita")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0001")
    _insert_order(db, "order-a", "bar-1", created_at="2026-01-01T00:00:02Z", guest_name="A")
    _insert_item(db, "item-a1", "order-a", drink_name="Negroni", note="first")
    _insert_item(
        db,
        "item-a2",
        "order-a",
        drink_id="drink-margarita",
        drink_name="Margarita",
        unit_price_cents=1100,
        note="second",
    )
    _insert_order(db, "order-b", "bar-1", status="accepted", created_at="2026-01-01T00:00:01Z")
    _insert_order(db, "order-c", "bar-1", status="preparing", created_at="2026-01-01T00:00:03Z")
    _insert_order(db, "order-d", "bar-1", status="served", created_at="2026-01-01T00:00:00Z")
    _insert_order(db, "order-e", "bar-1", status="cancelled", created_at="2026-01-01T00:00:04Z")
    _insert_order(db, "order-f", "bar-2", created_at="2026-01-01T00:00:00Z")

    client = _staff_client(db, "BAR1-CODE-0001")
    response = client.get("/api/staff/orders")

    assert response.status_code == 200
    orders = response.json()["orders"]
    assert [order["id"] for order in orders] == ["order-b", "order-a", "order-c"]
    for order in orders:
        assert set(order) == ORDER_KEYS
    assert orders[1]["guest_name"] == "A"
    assert [item["id"] for item in orders[1]["items"]] == ["item-a1", "item-a2"]
    assert [item["note"] for item in orders[1]["items"]] == ["first", "second"]
    for item in orders[1]["items"]:
        assert set(item) == ITEM_KEYS
    assert orders[0]["items"] == []
    assert "guest_token" not in response.text
    assert "bar_id" not in response.text

    for params in (
        {"status": "bogus"},
        {"status": "pending", "limit": 0},
        {"status": "pending", "limit": 201},
        {"limit": "abc"},
    ):
        assert client.get("/api/staff/orders", params=params).status_code == 422


def test_list_queue_status_filter_and_recent_limit_newest_first(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0002")
    statements = []
    for i in range(55):
        statements.append(
            (
                "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
                "payment_status, total_cents, note, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'pending', 'not_required', 0, '', ?, ?)",
                (
                    f"order-p{i:02d}",
                    "bar-1",
                    "token",
                    f"P{i}",
                    f"2026-01-01T00:00:{i:02d}Z",
                    f"2026-01-01T00:00:{i:02d}Z",
                ),
            )
        )
    for i in range(1, 4):
        statements.append(
            (
                "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
                "payment_status, total_cents, note, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'served', 'not_required', 0, '', ?, ?)",
                (
                    f"order-s{i}",
                    "bar-1",
                    "token",
                    f"S{i}",
                    f"2026-01-02T00:00:0{i}Z",
                    f"2026-01-02T00:00:0{i}Z",
                ),
            )
        )
    asyncio.run(db.execute_many(statements))

    client = _staff_client(db, "BAR1-CODE-0002")

    pending = client.get("/api/staff/orders", params={"status": "pending"}).json()["orders"]
    assert len(pending) == 50
    assert [order["id"] for order in pending[:3]] == ["order-p54", "order-p53", "order-p52"]

    served = client.get("/api/staff/orders", params={"status": "served"}).json()["orders"]
    assert [order["id"] for order in served] == ["order-s3", "order-s2", "order-s1"]

    all_orders = client.get("/api/staff/orders", params={"status": "all"}).json()["orders"]
    assert len(all_orders) == 50
    assert [order["id"] for order in all_orders[:4]] == [
        "order-s3",
        "order-s2",
        "order-s1",
        "order-p54",
    ]

    limited = client.get(
        "/api/staff/orders", params={"status": "all", "limit": 2}
    ).json()["orders"]
    assert [order["id"] for order in limited] == ["order-s3", "order-s2"]
    pending_limit = client.get(
        "/api/staff/orders", params={"status": "pending", "limit": 3}
    ).json()["orders"]
    assert [order["id"] for order in pending_limit] == ["order-p54", "order-p53", "order-p52"]


def test_queue_endpoints_require_staff_session(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_order(db, "order-1", "bar-1")
    anonymous = _client(db)

    assert anonymous.get("/api/staff/orders").status_code == 401
    assert anonymous.get("/api/staff/orders").json() == {"detail": "Not authenticated"}
    created = anonymous.post(
        "/api/staff/orders",
        json={"items": [{"drink_id": "drink-negroni", "quantity": 1}]},
    )
    assert created.status_code == 401
    assert created.json() == {"detail": "Not authenticated"}
    patched = anonymous.patch("/api/staff/orders/order-1", json={"status": "accepted"})
    assert patched.status_code == 401
    assert patched.json() == {"detail": "Not authenticated"}
    order = asyncio.run(db.fetch_one("SELECT status FROM orders WHERE id = 'order-1'"))
    assert order is not None and order["status"] == "pending"
    assert _counts(db) == (1, 0, 0)

    admin = _client(db)
    signup = admin.post(
        "/api/auth/signup",
        json={
            "email": "host@example.com",
            "password": "correct horse",
            "bar_name": "Admin Bar",
            "slug": "admin-bar",
        },
    )
    assert signup.status_code == 201
    admin_bar_id = signup.json()["bar"]["id"]
    _insert_order(db, "order-admin", admin_bar_id, guest_name="Admin Guest")
    response = admin.get("/api/staff/orders")
    assert response.status_code == 200
    assert [order["id"] for order in response.json()["orders"]] == ["order-admin"]


def test_patch_order_advances_through_all_states_and_appends_events(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0004")
    _insert_order(
        db,
        "order-1",
        "bar-1",
        created_at="2026-01-01T00:00:00Z",
        total_cents=1200,
    )
    _insert_item(db, "item-1", "order-1")
    _insert_event(db, "event-0", "order-1", "pending")
    _insert_order(db, "order-2", "bar-1", status="pending", created_at="2026-01-01T00:00:00Z")
    client = _staff_client(db, "BAR1-CODE-0004")

    last_updated = ""
    for target in ("accepted", "preparing", "ready", "served"):
        response = client.patch("/api/staff/orders/order-1", json={"status": target})
        assert response.status_code == 200
        body = response.json()
        assert set(body) == ORDER_KEYS
        assert body["id"] == "order-1"
        assert body["status"] == target
        assert TIMESTAMP_Z.match(body["updated_at"])
        assert len(body["items"]) == 1 and body["items"][0]["id"] == "item-1"
        row = asyncio.run(
            db.fetch_one("SELECT status, updated_at FROM orders WHERE id = ?", ("order-1",))
        )
        assert row is not None
        assert row["status"] == target
        assert row["updated_at"] == body["updated_at"]
        last_updated = body["updated_at"]
    assert last_updated != "2026-01-01T00:00:00Z"

    for target in ("accepted", "preparing"):
        assert (
            client.patch("/api/staff/orders/order-2", json={"status": target}).status_code
            == 200
        )
    cancelled = client.patch("/api/staff/orders/order-2", json={"status": "cancelled"})
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


def test_patch_order_invalid_transitions_return_409_without_writes(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0005")
    client = _staff_client(db, "BAR1-CODE-0005")

    scenarios = [
        ("pending", "ready"),
        ("pending", "served"),
        ("pending", "preparing"),
        ("pending", "pending"),
        ("accepted", "pending"),
        ("accepted", "ready"),
        ("accepted", "served"),
        ("accepted", "accepted"),
        ("preparing", "pending"),
        ("preparing", "accepted"),
        ("preparing", "served"),
        ("ready", "pending"),
        ("ready", "accepted"),
        ("ready", "preparing"),
        ("ready", "cancelled"),
        ("served", "accepted"),
        ("served", "cancelled"),
        ("served", "pending"),
        ("served", "served"),
        ("cancelled", "pending"),
        ("cancelled", "accepted"),
        ("cancelled", "served"),
        ("cancelled", "cancelled"),
    ]
    created_at = "2026-01-01T00:00:00Z"
    for index, (initial, _target) in enumerate(scenarios):
        order_id = f"order-{index}"
        _insert_order(db, order_id, "bar-1", status=initial, created_at=created_at)
        _insert_event(db, f"event-{index}", order_id, initial)

    for index, (initial, target) in enumerate(scenarios):
        order_id = f"order-{index}"
        response = client.patch(f"/api/staff/orders/{order_id}", json={"status": target})
        assert response.status_code == 409
        assert response.json() == {"detail": "Invalid status transition"}
        order = asyncio.run(
            db.fetch_one("SELECT status, updated_at FROM orders WHERE id = ?", (order_id,))
        )
        assert order is not None
        assert order["status"] == initial
        assert order["updated_at"] == created_at
        events = asyncio.run(
            db.fetch_all("SELECT id, status FROM order_events WHERE order_id = ?", (order_id,))
        )
        assert len(events) == 1 and events[0]["status"] == initial

    _insert_order(db, "order-valid", "bar-1")
    assert client.patch("/api/staff/orders/order-valid", json={}).status_code == 422
    assert (
        client.patch("/api/staff/orders/order-valid", json={"status": "bogus"}).status_code
        == 422
    )
    row = asyncio.run(db.fetch_one("SELECT status FROM orders WHERE id = 'order-valid'"))
    assert row is not None and row["status"] == "pending"


def test_patch_order_unknown_or_cross_bar_returns_404(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0006")
    _insert_order(db, "order-other", "bar-2", created_at="2026-01-01T00:00:00Z")
    _insert_event(db, "event-other", "order-other", "pending")
    client = _staff_client(db, "BAR1-CODE-0006")

    for order_id in ("order-other", "missing-order"):
        response = client.patch(f"/api/staff/orders/{order_id}", json={"status": "accepted"})
        assert response.status_code == 404
        assert response.json() == {"detail": "Order not found"}

    order = asyncio.run(
        db.fetch_one("SELECT status, updated_at FROM orders WHERE id = 'order-other'")
    )
    assert order is not None
    assert order["status"] == "pending"
    assert order["updated_at"] == "2026-01-01T00:00:00Z"
    events = asyncio.run(
        db.fetch_all("SELECT id FROM order_events WHERE order_id = 'order-other'")
    )
    assert len(events) == 1


def test_order_events_history_records_creation_and_each_transition_actor_role(
    db: LocalDatabase,
) -> None:
    admin = _client(db)
    signup = admin.post(
        "/api/auth/signup",
        json={
            "email": "host@example.com",
            "password": "correct horse",
            "bar_name": "My Bar",
            "slug": "my-bar",
        },
    )
    assert signup.status_code == 201
    bar_id = signup.json()["bar"]["id"]
    _insert_drink(db, "drink-negroni", bar_id, "Negroni")
    _insert_shift_code(db, bar_id, "SHIFT-0001-0002", "bartender")
    bartender = _staff_client(db, "SHIFT-0001-0002")

    guest = _client(db)
    created = guest.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-token",
            "items": [{"drink_id": "drink-negroni", "quantity": 1}],
        },
    )
    assert created.status_code == 201
    order_id = created.json()["id"]

    assert (
        bartender.patch(f"/api/staff/orders/{order_id}", json={"status": "accepted"}).status_code
        == 200
    )
    assert (
        admin.patch(f"/api/staff/orders/{order_id}", json={"status": "preparing"}).status_code
        == 200
    )
    assert (
        bartender.patch(f"/api/staff/orders/{order_id}", json={"status": "ready"}).status_code
        == 200
    )
    assert (
        admin.patch(f"/api/staff/orders/{order_id}", json={"status": "served"}).status_code
        == 200
    )

    events = asyncio.run(
        db.fetch_all(
            "SELECT status, actor_role FROM order_events WHERE order_id = ? "
            "ORDER BY created_at ASC, rowid ASC",
            (order_id,),
        )
    )
    assert [event["status"] for event in events] == [
        "pending",
        "accepted",
        "preparing",
        "ready",
        "served",
    ]
    assert [event["actor_role"] for event in events] == [
        "guest",
        "bartender",
        "admin",
        "bartender",
        "admin",
    ]


def test_staff_create_order_reuses_guest_validation_and_snapshots(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni", price_cents=1200)
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0008", "server")
    client = _staff_client(db, "BAR1-CODE-0008")

    response = client.post(
        "/api/staff/orders",
        json={
            "guest_name": "  Alex  ",
            "note": "  No ice  ",
            "guest_token": "client-token",
            "bar_id": "other-bar",
            "price_cents": 1,
            "unit_price_cents": 1,
            "total_cents": 1,
            "status": "served",
            "payment_status": "paid",
            "items": [
                {
                    "drink_id": "drink-negroni",
                    "quantity": 2,
                    "note": "  extra orange  ",
                    "unit_price_cents": 1,
                    "drink_name": "Fake",
                }
            ],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == ORDER_KEYS
    assert UUID4_HEX.match(body["id"])
    assert body["guest_name"] == "Alex"
    assert body["status"] == "pending"
    assert body["payment_status"] == "unpaid"
    assert body["total_cents"] == 2400
    assert body["note"] == "No ice"
    assert body["created_at"] == body["updated_at"]
    assert TIMESTAMP_Z.match(body["created_at"])
    assert "guest_token" not in response.text
    assert "bar_id" not in response.text
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert set(item) == ITEM_KEYS
    assert item["drink_id"] == "drink-negroni"
    assert item["drink_name"] == "Negroni"
    assert item["unit_price_cents"] == 1200
    assert item["quantity"] == 2
    assert item["note"] == "extra orange"

    order = asyncio.run(db.fetch_one("SELECT * FROM orders WHERE id = ?", (body["id"],)))
    assert order is not None
    assert order["bar_id"] == "bar-1"
    assert UUID4_HEX.match(order["guest_token"])
    assert order["guest_token"] != "client-token"
    assert order["payment_status"] == "unpaid"
    assert order["total_cents"] == 2400
    assert order["note"] == "No ice"
    assert order["created_at"] == order["updated_at"] == body["created_at"]
    stored_item = asyncio.run(
        db.fetch_one("SELECT * FROM order_items WHERE order_id = ?", (body["id"],))
    )
    assert stored_item is not None
    assert stored_item["drink_name"] == "Negroni"
    assert stored_item["unit_price_cents"] == 1200
    events = asyncio.run(
        db.fetch_all(
            "SELECT status, actor_role, created_at FROM order_events WHERE order_id = ?",
            (body["id"],),
        )
    )
    assert len(events) == 1
    assert events[0]["status"] == "pending"
    assert events[0]["actor_role"] == "server"
    assert events[0]["created_at"] == body["created_at"]

    _insert_bar(db, "bar-2", "other-bar", payments_enabled=0)
    _insert_drink(db, "drink-margarita", "bar-2", "Margarita", price_cents=1100)
    _insert_shift_code(db, "bar-2", "BAR2-CODE-0008", "bartender")
    other = _staff_client(db, "BAR2-CODE-0008")
    free = other.post(
        "/api/staff/orders",
        json={"items": [{"drink_id": "drink-margarita", "quantity": 1}]},
    )
    assert free.status_code == 201
    free_body = free.json()
    assert free_body["guest_name"] == ""
    assert free_body["note"] == ""
    assert free_body["payment_status"] == "not_required"
    assert free_body["total_cents"] == 1100


def test_staff_create_order_rejects_bad_items_unavailable_and_cross_bar_drinks(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni")
    _insert_drink(db, "drink-unavailable", "bar-1", "Lager", is_available=0)
    _insert_drink(db, "drink-other", "bar-2", "Wine")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0009")
    client = _staff_client(db, "BAR1-CODE-0009")

    bad_payloads = [
        {},
        {"items": []},
        {"items": [{"drink_id": "drink-negroni", "quantity": 0}]},
        {"items": [{"drink_id": "drink-negroni", "quantity": 100}]},
        {"items": [{"drink_id": "drink-negroni", "quantity": 1}, {"quantity": 1}]},
        {"items": [{"drink_id": "   ", "quantity": 1}]},
        {"guest_name": "x" * 101, "items": [{"drink_id": "drink-negroni", "quantity": 1}]},
        {"note": "x" * 501, "items": [{"drink_id": "drink-negroni", "quantity": 1}]},
        {
            "items": [
                {"drink_id": "drink-negroni", "quantity": 1, "note": "x" * 201}
            ]
        },
        {"items": [{"drink_id": "drink-negroni", "quantity": 1}] * 101},
    ]
    for payload in bad_payloads:
        assert client.post("/api/staff/orders", json=payload).status_code == 422
        assert _counts(db) == (0, 0, 0)

    unavailable = client.post(
        "/api/staff/orders",
        json={"items": [{"drink_id": "drink-unavailable", "quantity": 1}]},
    )
    assert unavailable.status_code == 409
    assert unavailable.json() == {
        "detail": "Lager is not available",
        "unavailable_drink_ids": ["drink-unavailable"],
    }
    assert _counts(db) == (0, 0, 0)

    mixed = client.post(
        "/api/staff/orders",
        json={
            "items": [
                {"drink_id": "drink-negroni", "quantity": 1},
                {"drink_id": "drink-unavailable", "quantity": 1},
            ]
        },
    )
    assert mixed.status_code == 409
    assert _counts(db) == (0, 0, 0)

    for drink_id in ("drink-missing", "drink-other"):
        response = client.post(
            "/api/staff/orders",
            json={"items": [{"drink_id": drink_id, "quantity": 1}]},
        )
        assert response.status_code == 404
        assert response.json() == {"detail": "Drink not found"}
        assert _counts(db) == (0, 0, 0)


def test_patch_order_does_not_overwrite_concurrent_status_change(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0010")
    _insert_order(db, "order-race", "bar-1", status="pending")
    _insert_event(db, "event-0", "order-race", "pending")

    class _RacingDb:
        """Simulate another device cancelling the order after this request's read."""

        def __init__(self, inner: LocalDatabase) -> None:
            self._inner = inner
            self._raced = False

        async def fetch_one(self, sql: str, params=()):
            row = await self._inner.fetch_one(sql, params)
            if (
                sql.startswith(
                    "SELECT id, bar_id, status, payment_status, total_cents FROM orders"
                )
                and not self._raced
            ):
                self._raced = True
                await self._inner.execute(
                    "UPDATE orders SET status = 'cancelled', updated_at = ? WHERE id = ?",
                    ("2026-12-21T00:00:05Z", params[0]),
                )
                await self._inner.execute(
                    "INSERT INTO order_events (id, order_id, status, actor_role, created_at) "
                    "VALUES (?, ?, 'cancelled', 'bartender', ?)",
                    ("event-race", params[0], "2026-12-21T00:00:05Z"),
                )
            return row

        async def fetch_all(self, sql: str, params=()):
            return await self._inner.fetch_all(sql, params)

        async def execute(self, sql: str, params=()) -> int:
            return await self._inner.execute(sql, params)

        async def execute_many(self, statements) -> None:
            await self._inner.execute_many(statements)

        async def batch(self, statements) -> None:
            await self._inner.batch(statements)

    racing_db = _RacingDb(db)
    client = _client(racing_db)
    login = client.post("/api/staff/session", json={"code": "BAR1-CODE-0010"})
    assert login.status_code == 200

    response = client.patch("/api/staff/orders/order-race", json={"status": "accepted"})

    assert response.status_code == 409
    assert response.json() == {"detail": "Invalid status transition"}
    order = asyncio.run(
        db.fetch_one("SELECT status FROM orders WHERE id = 'order-race'")
    )
    assert order is not None and order["status"] == "cancelled"
    events = asyncio.run(
        db.fetch_all(
            "SELECT status FROM order_events WHERE order_id = 'order-race' ORDER BY rowid ASC"
        )
    )
    assert [event["status"] for event in events] == ["pending", "cancelled"]


def test_list_orders_loads_items_for_more_than_100_orders(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0011")
    order_statements = []
    item_statements = []
    for i in range(101):
        created_at = f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z"
        order_statements.append(
            (
                "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
                "payment_status, total_cents, note, created_at, updated_at) "
                "VALUES (?, 'bar-1', 'token', ?, 'pending', 'not_required', 1200, '', ?, ?)",
                (f"order-{i:03d}", f"G{i}", created_at, created_at),
            )
        )
        item_statements.append(
            (
                "INSERT INTO order_items (id, order_id, drink_id, drink_name, "
                "unit_price_cents, quantity, note) "
                "VALUES (?, ?, 'drink-negroni', 'Negroni', 1200, 1, '')",
                (f"item-{i:03d}", f"order-{i:03d}"),
            )
        )
    asyncio.run(db.execute_many(order_statements + item_statements))

    client = _staff_client(db, "BAR1-CODE-0011")
    response = client.get("/api/staff/orders", params={"status": "all", "limit": 200})

    assert response.status_code == 200
    orders = response.json()["orders"]
    assert len(orders) == 101
    for order in orders:
        assert [item["id"] for item in order["items"]] == [
            order["id"].replace("order-", "item-")
        ]


def test_active_queue_same_second_ties_use_insertion_order(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0306")
    _insert_order(db, "order-earlier", "bar-1", created_at="2026-01-01T00:00:00Z")
    # Inserted order-z before order-a in the same second; UUID ordering disagrees.
    _insert_order(db, "order-z", "bar-1", created_at="2026-01-01T00:00:01Z")
    _insert_order(db, "order-a", "bar-1", created_at="2026-01-01T00:00:01Z")

    client = _staff_client(db, "BAR1-CODE-0306")
    response = client.get("/api/staff/orders")
    assert response.status_code == 200
    assert [o["id"] for o in response.json()["orders"]] == [
        "order-earlier",
        "order-z",
        "order-a",
    ]


def test_filtered_queue_same_second_ties_use_reverse_insertion_order(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0307")
    _insert_order(db, "order-z", "bar-1", created_at="2026-01-01T00:00:01Z")
    _insert_order(db, "order-a", "bar-1", created_at="2026-01-01T00:00:01Z")

    client = _staff_client(db, "BAR1-CODE-0307")
    all_orders = client.get("/api/staff/orders", params={"status": "all"})
    assert all_orders.status_code == 200
    assert [o["id"] for o in all_orders.json()["orders"]] == ["order-a", "order-z"]

    limited = client.get("/api/staff/orders", params={"status": "pending", "limit": 1})
    assert limited.status_code == 200
    assert [o["id"] for o in limited.json()["orders"]] == ["order-a"]


def test_staff_walkup_order_snapshots_and_zero_total_paid(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'EUR', price_exponent_mode = 'minor_units' "
            "WHERE id = 'bar-1'"
        )
    )
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni", price_cents=1200)
    _insert_drink(db, "drink-free", "bar-1", "Water", price_cents=0)
    _insert_shift_code(db, "bar-1", "BAR1-CODE-SNAP", "server")
    staff = _staff_client(db, "BAR1-CODE-SNAP")

    paid = staff.post(
        "/api/staff/orders",
        json={"items": [{"drink_id": "drink-negroni", "quantity": 1}]},
    )
    assert paid.status_code == 201
    body = paid.json()
    assert body["payment_status"] == "unpaid"
    assert body["currency"] == "EUR"
    assert body["price_exponent_mode"] == "minor_units"
    assert body["payment_state"] is None
    assert body["checkout_url"] is None
    stored = asyncio.run(
        db.fetch_one("SELECT currency, price_exponent_mode FROM orders WHERE id = ?", (body["id"],))
    )
    assert stored == {"currency": "EUR", "price_exponent_mode": "minor_units"}

    free = staff.post(
        "/api/staff/orders",
        json={"items": [{"drink_id": "drink-free", "quantity": 1}]},
    )
    assert free.status_code == 201
    assert free.json()["payment_status"] == "paid"
    assert free.json()["total_cents"] == 0
    assert _count(db, "payments") == 0
    assert _count(db, "payment_sessions") == 0


def test_acceptance_gate_rejects_unpaid_but_accepts_paid_comped_and_legacy(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_shift_code(db, "bar-1", "BAR1-CODE-GATE")
    staff = _staff_client(db, "BAR1-CODE-GATE")
    _insert_order(db, "order-unpaid", "bar-1", payment_status="unpaid", total_cents=1200)
    _insert_order(db, "order-paid", "bar-1", payment_status="paid", total_cents=1200)
    _insert_order(db, "order-comped", "bar-1", payment_status="comped", total_cents=1200)
    _insert_order(db, "order-legacy", "bar-1", payment_status="not_required", total_cents=1200)
    _insert_order(db, "order-zero", "bar-1", payment_status="paid", total_cents=0)

    rejected = staff.patch("/api/staff/orders/order-unpaid", json={"status": "accepted"})
    assert rejected.status_code == 409
    assert rejected.json() == {"detail": "Order must be paid before acceptance"}
    assert asyncio.run(
        db.fetch_one("SELECT status FROM orders WHERE id = 'order-unpaid'")
    ) == {"status": "pending"}

    for order_id in ("order-paid", "order-comped", "order-legacy", "order-zero"):
        accepted = staff.patch(
            f"/api/staff/orders/{order_id}", json={"status": "accepted"}
        )
        assert accepted.status_code == 200, order_id
        assert accepted.json()["status"] == "accepted"

    # The gate keys on the order's payment_status, not the current bar flag.
    asyncio.run(db.execute("UPDATE bars SET payments_enabled = 0 WHERE id = 'bar-1'"))
    _insert_order(db, "order-legacy-unpaid", "bar-1", payment_status="unpaid", total_cents=900)
    assert (
        staff.patch(
            "/api/staff/orders/order-legacy-unpaid", json={"status": "accepted"}
        ).status_code
        == 409
    )


def test_patch_cancel_guards_and_zero_total_paid_exemption(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_shift_code(db, "bar-1", "BAR1-CODE-CANCEL")
    staff = _staff_client(db, "BAR1-CODE-CANCEL")
    _insert_order(db, "order-unpaid", "bar-1", payment_status="unpaid", total_cents=1200)
    _insert_order(db, "order-paid", "bar-1", payment_status="paid", total_cents=1200)
    _insert_order(db, "order-free", "bar-1", payment_status="paid", total_cents=0)
    _insert_order(db, "order-comped", "bar-1", payment_status="comped", total_cents=1200)
    _insert_order(db, "order-legacy", "bar-1", payment_status="not_required", total_cents=1200)

    unpaid = staff.patch("/api/staff/orders/order-unpaid", json={"status": "cancelled"})
    assert unpaid.status_code == 409
    assert "/api/staff/orders/order-unpaid/payment" in unpaid.json()["detail"]
    assert "void" in unpaid.json()["detail"]
    assert asyncio.run(
        db.fetch_one("SELECT status, payment_status FROM orders WHERE id = 'order-unpaid'")
    ) == {"status": "pending", "payment_status": "unpaid"}

    paid = staff.patch("/api/staff/orders/order-paid", json={"status": "cancelled"})
    assert paid.status_code == 409
    assert paid.json() == {"detail": "Paid orders cannot be cancelled"}

    for order_id, status in (
        ("order-free", "paid"),
        ("order-comped", "comped"),
        ("order-legacy", "not_required"),
    ):
        response = staff.patch(
            f"/api/staff/orders/{order_id}", json={"status": "cancelled"}
        )
        assert response.status_code == 200, order_id
        assert response.json()["status"] == "cancelled"
        assert response.json()["payment_status"] == status


def test_legacy_zero_total_unpaid_normalizes_with_and_without_ledger(
    db: LocalDatabase,
) -> None:
    from payments import normalize_legacy_zero_total_order

    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_shift_code(db, "bar-1", "BAR1-CODE-ZERO")
    staff = _staff_client(db, "BAR1-CODE-ZERO")
    _insert_order(db, "order-no-ledger", "bar-1", payment_status="unpaid", total_cents=0)
    _insert_order(db, "order-ledger", "bar-1", payment_status="unpaid", total_cents=0)
    _insert_order(db, "order-ledger-cancel", "bar-1", payment_status="unpaid", total_cents=0)
    now = "2026-12-21T00:00:00Z"
    for order_id, payment_id in (
        ("order-ledger", "pay-ledger"),
        ("order-ledger-cancel", "pay-ledger-cancel"),
    ):
        asyncio.run(
            db.execute(
                "INSERT INTO payments (id, bar_id, order_id, amount_cents, currency, status, "
                "idempotency_key, created_at, updated_at) VALUES (?, 'bar-1', ?, 0, 'USD', "
                "'unpaid', ?, ?, ?)",
                (payment_id, order_id, f"key-{order_id}", now, now),
            )
        )
        asyncio.run(
            db.execute(
                "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
                "created_at) VALUES (?, 'bar-1', ?, 'unpaid', 'system', ?)",
                (f"pe-{order_id}", payment_id, now),
            )
        )

    accepted = staff.patch(
        "/api/staff/orders/order-ledger", json={"status": "accepted"}
    )
    assert accepted.status_code == 200
    assert accepted.json()["payment_status"] == "paid"
    assert asyncio.run(
        db.fetch_one("SELECT status FROM payments WHERE id = 'pay-ledger'")
    ) == {"status": "paid"}
    statuses = [
        row["status"]
        for row in asyncio.run(
            db.fetch_all(
                "SELECT status FROM payment_events WHERE payment_id = 'pay-ledger' "
                "ORDER BY rowid"
            )
        )
    ]
    assert statuses == ["unpaid", "paid"]
    assert asyncio.run(
        normalize_legacy_zero_total_order(db, "bar-1", "order-ledger")
    ) is False
    assert asyncio.run(
        db.fetch_one(
            "SELECT COUNT(*) AS n FROM payment_events WHERE payment_id = 'pay-ledger'"
        )
    ) == {"n": 2}

    cancelled = staff.patch(
        "/api/staff/orders/order-ledger-cancel", json={"status": "cancelled"}
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["payment_status"] == "paid"
    assert asyncio.run(
        db.fetch_one("SELECT status FROM payments WHERE id = 'pay-ledger-cancel'")
    ) == {"status": "paid"}

    no_ledger = staff.patch(
        "/api/staff/orders/order-no-ledger", json={"status": "cancelled"}
    )
    assert no_ledger.status_code == 200
    assert no_ledger.json()["payment_status"] == "paid"
    assert _count(db, "payments") == 2


def test_legacy_cancelled_unpaid_order_void_recovery(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_shift_code(db, "bar-1", "BAR1-CODE-RECOVER")
    staff = _staff_client(db, "BAR1-CODE-RECOVER")
    _insert_order(
        db,
        "order-legacy-cancelled",
        "bar-1",
        status="cancelled",
        payment_status="unpaid",
        total_cents=900,
    )
    _insert_event(db, "ev-pending", "order-legacy-cancelled", "pending")
    _insert_event(db, "ev-cancelled", "order-legacy-cancelled", "cancelled", "staff")
    now = "2026-12-21T00:00:00Z"
    asyncio.run(
        db.execute(
            "INSERT INTO payments (id, bar_id, order_id, amount_cents, currency, status, "
            "idempotency_key, created_at, updated_at) VALUES ('pay-recover', 'bar-1', "
            "'order-legacy-cancelled', 900, 'USD', 'unpaid', 'key-recover', ?, ?)",
            (now, now),
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
            "created_at) VALUES ('pe-recover', 'bar-1', 'pay-recover', 'unpaid', 'system', ?)",
            (now,),
        )
    )

    response = staff.post(
        "/api/staff/orders/order-legacy-cancelled/payment", json={"action": "void"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "cancelled"
    assert body["payment_status"] == "void"
    events = asyncio.run(
        db.fetch_all(
            "SELECT status FROM order_events WHERE order_id = 'order-legacy-cancelled' "
            "ORDER BY rowid"
        )
    )
    assert [event["status"] for event in events] == ["pending", "cancelled"]
    assert asyncio.run(
        db.fetch_one("SELECT status FROM payments WHERE id = 'pay-recover'")
    ) == {"status": "void"}
    payment_statuses = [
        row["status"]
        for row in asyncio.run(
            db.fetch_all(
                "SELECT status FROM payment_events WHERE payment_id = 'pay-recover' "
                "ORDER BY rowid"
            )
        )
    ]
    assert payment_statuses == ["unpaid", "void"]
    assert _count(db, "payment_action_events") == 1


def test_staff_order_responses_include_payment_state_and_active_checkout(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-PAYSTATE")
    _insert_order(db, "order-1", "bar-1", total_cents=1200)
    now = "2026-12-21T00:00:00Z"
    asyncio.run(
        db.execute(
            "INSERT INTO payment_sessions (id, bar_id, order_id, provider, amount_cents, "
            "currency, status, create_claim_token, checkout_url, expires_at, created_at, "
            "updated_at) VALUES ('ps-1', 'bar-1', 'order-1', 'stub', 1200, 'USD', 'open', "
            "'claim-1', 'https://checkout.example/staff', '2099-01-01T00:00:00Z', ?, ?)",
            (now, now),
        )
    )
    staff = _staff_client(db, "BAR1-CODE-PAYSTATE")
    listed = staff.get("/api/staff/orders").json()["orders"]
    assert listed[0]["payment_state"] == "open"
    assert listed[0]["checkout_url"] == "https://checkout.example/staff"
    assert listed[0]["expires_at"] == "2099-01-01T00:00:00Z"
    assert listed[0]["currency"] == "USD"
    assert listed[0]["price_exponent_mode"] == "legacy_100"

    patched = staff.patch("/api/staff/orders/order-1", json={"status": "accepted"})
    assert patched.status_code == 200
    assert patched.json()["payment_state"] == "open"
    assert patched.json()["checkout_url"] == "https://checkout.example/staff"

    asyncio.run(
        db.execute(
            "UPDATE payment_sessions SET expires_at = '2000-01-01T00:00:00Z' WHERE id = 'ps-1'"
        )
    )
    expired = staff.get("/api/staff/orders").json()["orders"][0]
    assert expired["payment_state"] == "open"
    assert expired["checkout_url"] is None
    assert expired["expires_at"] is None


def test_staff_session_and_me_expose_persisted_price_exponent_mode(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-MODE")
    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'minor_units' "
            "WHERE id = 'bar-1'"
        )
    )
    client = _client(db)
    login = client.post("/api/staff/session", json={"code": "BAR1-CODE-MODE"})
    assert login.status_code == 200
    assert login.json()["bar"]["price_exponent_mode"] == "minor_units"
    me = client.get("/api/staff/me")
    assert me.status_code == 200
    assert me.json()["bar"]["price_exponent_mode"] == "minor_units"


def _insert_table(
    db: LocalDatabase,
    table_id: str,
    bar_id: str,
    *,
    label: str = "Table 1",
    number: str | None = None,
    qr_token: str | None = None,
    is_active: int = 1,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO tables (id, bar_id, label, number, qr_token, is_active, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (table_id, bar_id, label, number, qr_token or f"qr-{table_id}", is_active, NOW, NOW),
        )
    )


def _insert_table_session(
    db: LocalDatabase,
    session_id: str,
    table_id: str,
    bar_id: str,
    *,
    token: str | None = None,
    status: str = "open",
    opened_at: str = NOW,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO table_sessions (id, bar_id, table_id, guest_session_token, "
            "status, opened_at) VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, bar_id, table_id, token or f"token-{session_id}", status, opened_at),
        )
    )


def _insert_table_order(
    db: LocalDatabase,
    order_id: str,
    bar_id: str,
    *,
    table_id: str | None = None,
    table_session_id: str | None = None,
    status: str = "pending",
    guest_name: str = "Guest",
    created_at: str = NOW,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, payment_status, "
            "total_cents, note, created_at, updated_at) "
            "VALUES (?, ?, 'token', ?, ?, 'not_required', 0, '', ?, ?)",
            (order_id, bar_id, guest_name, status, created_at, created_at),
        )
    )
    if table_id is not None or table_session_id is not None:
        asyncio.run(
            db.execute(
                "INSERT INTO order_table_links (order_id, bar_id, table_id, "
                "table_session_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (order_id, bar_id, table_id, table_session_id, created_at),
            )
        )


def test_staff_order_table_metadata_list_detail_and_walkup_unchanged(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-TBL1")
    _insert_table(db, "table-1", "bar-1", label="Window 1", number="7")
    _insert_table(db, "table-2", "bar-2", label="Other Table", number="9")
    _insert_table_session(db, "session-1", "table-1", "bar-1")
    _insert_table_order(
        db,
        "order-table",
        "bar-1",
        table_id="table-1",
        table_session_id="session-1",
        guest_name="Table Guest",
    )
    _insert_table_order(db, "order-walkup", "bar-1", guest_name="Walk-up Guest")
    _insert_table_order(db, "order-other-bar", "bar-2", table_id="table-2")

    staff = _staff_client(db, "BAR1-CODE-TBL1")
    listed = staff.get("/api/staff/orders").json()["orders"]
    by_id = {order["id"]: order for order in listed}
    assert set(by_id) == {"order-table", "order-walkup"}
    assert by_id["order-table"]["table_id"] == "table-1"
    assert by_id["order-table"]["table_label"] == "Window 1"
    assert by_id["order-table"]["table_number"] == "7"
    assert "table_id" not in by_id["order-walkup"]
    assert "table_label" not in by_id["order-walkup"]
    assert "table_number" not in by_id["order-walkup"]
    assert "qr_token" not in " ".join(listed[0])
    assert "session-1" not in str(listed)

    detail = staff.get("/api/staff/orders/order-table")
    assert detail.status_code == 200
    assert detail.json()["table_label"] == "Window 1"
    assert detail.json()["table_number"] == "7"
    walkup_detail = staff.get("/api/staff/orders/order-walkup")
    assert walkup_detail.status_code == 200
    assert "table_id" not in walkup_detail.json()
    assert staff.get("/api/staff/orders/missing-order").status_code == 404
    assert staff.get("/api/staff/orders/order-other-bar").status_code == 404

    patched = staff.patch("/api/staff/orders/order-table", json={"status": "accepted"})
    assert patched.status_code == 200
    assert patched.json()["table_id"] == "table-1"
    assert patched.json()["table_label"] == "Window 1"
    assert staff.get("/api/staff/orders/order-table").json()["status"] == "accepted"


def test_staff_order_table_filter_is_bar_scoped_and_supports_unassigned(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-TBL2")
    _insert_table(db, "table-1", "bar-1", label="Table 1")
    _insert_table(db, "table-2", "bar-2", label="Table 2")
    _insert_table_order(db, "order-t1", "bar-1", table_id="table-1")
    _insert_table_order(db, "order-walkup", "bar-1")
    _insert_table_order(db, "order-t1-done", "bar-1", table_id="table-1", status="served")
    _insert_table_order(db, "order-other", "bar-2", table_id="table-2")

    staff = _staff_client(db, "BAR1-CODE-TBL2")
    table_one = staff.get("/api/staff/orders", params={"table_id": "table-1"}).json()["orders"]
    assert [order["id"] for order in table_one] == ["order-t1"]
    assert table_one[0]["table_label"] == "Table 1"

    done = staff.get(
        "/api/staff/orders", params={"table_id": "table-1", "status": "all"}
    ).json()["orders"]
    assert {order["id"] for order in done} == {"order-t1", "order-t1-done"}

    walkup = staff.get("/api/staff/orders", params={"table_id": "none"}).json()["orders"]
    assert [order["id"] for order in walkup] == ["order-walkup"]
    assert staff.get("/api/staff/orders", params={"table_id": "table-2"}).json() == {
        "orders": []
    }
    assert staff.get("/api/staff/orders", params={"table_id": "missing"}).json() == {
        "orders": []
    }
    assert staff.get("/api/staff/orders", params={"table_id": ""}).status_code == 422
    assert (
        staff.get("/api/staff/orders", params={"table_id": "x" * 101}).status_code == 422
    )

    anonymous = _client(db)
    assert anonymous.get("/api/staff/orders", params={"table_id": "table-1"}).status_code == 401
    assert anonymous.get("/api/staff/tables").status_code == 401
    assert (
        anonymous.post("/api/staff/tables/table-1/close-session").status_code == 401
    )


def test_close_table_session_guards_active_orders_and_rotates_audited_session(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-CLOSE", "server")
    _insert_table(db, "table-1", "bar-1", label="Table 1", number="1")
    _insert_table(db, "table-2", "bar-2", label="Table 2", number="2")
    _insert_table_session(db, "session-1", "table-1", "bar-1", token="old-token")
    _insert_table_session(db, "session-other", "table-2", "bar-2")
    _insert_table_order(
        db,
        "order-active",
        "bar-1",
        table_id="table-1",
        table_session_id="session-1",
        status="preparing",
        guest_name="Active Guest",
    )
    _insert_table_order(
        db,
        "order-served",
        "bar-1",
        table_id="table-1",
        table_session_id="session-1",
        status="served",
        guest_name="Served Guest",
    )
    _insert_table_order(db, "order-walkup", "bar-1", guest_name="Walk-up Guest")

    staff = _staff_client(db, "BAR1-CODE-CLOSE")
    listed = staff.get("/api/staff/tables")
    assert listed.status_code == 200
    tables = listed.json()["tables"]
    assert [table["id"] for table in tables] == ["table-1"]
    table = tables[0]
    assert table["label"] == "Table 1"
    assert table["number"] == "1"
    assert table["is_active"] is True
    assert table["active_order_count"] == 1
    assert table["session"] == {
        "id": "session-1",
        "status": "open",
        "opened_at": NOW,
    }
    assert "old-token" not in listed.text
    assert "session-other" not in listed.text

    assert staff.post("/api/staff/tables/table-2/close-session").status_code == 404
    assert staff.post("/api/staff/tables/missing/close-session").status_code == 404

    blocked = staff.post("/api/staff/tables/table-1/close-session")
    assert blocked.status_code == 409
    assert blocked.json() == {
        "detail": "Table has active orders",
        "active_order_ids": ["order-active"],
    }
    still_open = asyncio.run(
        db.fetch_one("SELECT status, closed_at FROM table_sessions WHERE id = 'session-1'")
    )
    assert still_open == {"status": "open", "closed_at": None}

    asyncio.run(db.execute("UPDATE orders SET status = 'served' WHERE id = 'order-active'"))
    closed = staff.post("/api/staff/tables/table-1/close-session")
    assert closed.status_code == 200
    body = closed.json()
    assert body["closed_session_id"] == "session-1"
    assert body["closed_session"]["status"] == "closed"
    assert body["closed_session"]["closed_by_role"] == "server"
    assert body["closed_session"]["closed_at"] == body["table"]["session"]["opened_at"]
    new_session_id = body["table"]["session"]["id"]
    assert UUID4_HEX.match(new_session_id)
    assert new_session_id != "session-1"
    assert body["table"]["active_order_count"] == 0

    old = asyncio.run(
        db.fetch_one(
            "SELECT status, guest_session_token, closed_at, closed_by_role, "
            "closed_by_actor_id FROM table_sessions WHERE id = 'session-1'"
        )
    )
    assert old is not None
    assert old["status"] == "closed"
    assert old["guest_session_token"] == "old-token"
    assert TIMESTAMP_Z.match(old["closed_at"])
    assert old["closed_by_role"] == "server"
    assert old["closed_by_actor_id"] == "shift-bar-1-server"

    new = asyncio.run(
        db.fetch_one(
            "SELECT status, guest_session_token, opened_at FROM table_sessions WHERE id = ?",
            (new_session_id,),
        )
    )
    assert new is not None
    assert new["status"] == "open"
    assert UUID4_HEX.match(new["guest_session_token"])
    assert new["guest_session_token"] != "old-token"
    assert new["opened_at"] == old["closed_at"]

    event = asyncio.run(
        db.fetch_one(
            "SELECT bar_id, table_id, table_session_id, action, actor_role, actor_id "
            "FROM table_session_events"
        )
    )
    assert event == {
        "bar_id": "bar-1",
        "table_id": "table-1",
        "table_session_id": "session-1",
        "action": "closed",
        "actor_role": "server",
        "actor_id": "shift-bar-1-server",
    }

    orders = asyncio.run(
        db.fetch_all(
            "SELECT o.id, o.status, otl.table_id, otl.table_session_id "
            "FROM orders o LEFT JOIN order_table_links otl ON otl.order_id = o.id "
            "ORDER BY o.id"
        )
    )
    assert [
        (row["id"], row["status"], row["table_id"], row["table_session_id"])
        for row in orders
    ] == [
        ("order-active", "served", "table-1", "session-1"),
        ("order-served", "served", "table-1", "session-1"),
        ("order-walkup", "pending", None, None),
    ]

    after = staff.get("/api/staff/tables").json()["tables"][0]
    assert after["active_order_count"] == 0
    assert after["session"]["id"] == new_session_id

    again = staff.post("/api/staff/tables/table-1/close-session")
    assert again.status_code == 200
    assert again.json()["closed_session_id"] == new_session_id


def test_admin_session_can_close_table_session_with_admin_audit_role(
    db: LocalDatabase,
) -> None:
    admin = _client(db)
    signup = admin.post(
        "/api/auth/signup",
        json={
            "email": "host@example.com",
            "password": "correct horse",
            "bar_name": "My Bar",
            "slug": "my-bar",
        },
    )
    assert signup.status_code == 201
    bar_id = signup.json()["bar"]["id"]
    _insert_table(db, "table-admin", bar_id, label="Patio 4", number="4")
    _insert_table_session(db, "session-admin", "table-admin", bar_id)

    response = admin.post("/api/staff/tables/table-admin/close-session")
    assert response.status_code == 200
    assert response.json()["closed_session"]["closed_by_role"] == "admin"
    session_row = asyncio.run(
        db.fetch_one(
            "SELECT closed_by_role, closed_by_actor_id FROM table_sessions "
            "WHERE id = 'session-admin'"
        )
    )
    assert session_row == {"closed_by_role": "admin", "closed_by_actor_id": None}
    event = asyncio.run(
        db.fetch_one("SELECT actor_role, actor_id FROM table_session_events")
    )
    assert event == {"actor_role": "admin", "actor_id": None}


def test_close_table_session_without_open_session_is_409_and_inserts_nothing(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-NOSESSION")
    _insert_table(db, "table-empty", "bar-1", label="Table 3", is_active=0)

    staff = _staff_client(db, "BAR1-CODE-NOSESSION")
    response = staff.post("/api/staff/tables/table-empty/close-session")
    assert response.status_code == 409
    assert response.json() == {"detail": "No open table session"}
    assert asyncio.run(db.fetch_all("SELECT id FROM table_sessions")) == []
    assert asyncio.run(db.fetch_all("SELECT id FROM table_session_events")) == []


def test_table_sessions_enforce_one_open_per_table(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_table(db, "table-1", "bar-1", label="Table 1")
    _insert_table_session(db, "session-1", "table-1", "bar-1")
    with pytest.raises(sqlite3.IntegrityError):
        _insert_table_session(db, "session-2", "table-1", "bar-1")


def test_staff_table_migration_is_idempotent() -> None:
    migrations = Path(__file__).resolve().parents[1] / "migrations"
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        for path in sorted(migrations.glob("*.sql")):
            conn.executescript(path.read_text(encoding="utf-8"))
        conn.executescript(
            (migrations / "202612281400_issue-352_staff_table_sessions.sql").read_text(
                encoding="utf-8"
            )
        )
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert {
            "tables",
            "table_sessions",
            "table_session_events",
            "order_table_links",
        } <= tables
    finally:
        conn.close()


class _ConcurrentCloseDb:
    """Wrap the DB so the first session close UPDATE races another close."""

    def __init__(self, inner: LocalDatabase, *, rotated: bool) -> None:
        self._inner = inner
        self._rotated = rotated
        self._fired = False

    async def execute(self, sql: str, params: tuple[object, ...] = ()) -> int:
        if not self._fired and sql.startswith("UPDATE table_sessions SET status = 'closed'"):
            self._fired = True
            await self._inner.execute(
                "UPDATE table_sessions SET status = 'closed', closed_at = ?, "
                "closed_by_role = 'bartender', closed_by_actor_id = 'shift-other' "
                "WHERE id = 'session-1'",
                ("2026-12-21T00:05:00Z",),
            )
            if self._rotated:
                await self._inner.execute(
                    "INSERT INTO table_sessions (id, bar_id, table_id, guest_session_token, "
                    "status, opened_at) VALUES ('session-winner', 'bar-1', 'table-1', "
                    "'winner-token', 'open', ?)",
                    ("2026-12-21T00:05:00Z",),
                )
                await self._inner.execute(
                    "INSERT INTO table_session_events (id, bar_id, table_id, "
                    "table_session_id, action, actor_role, actor_id, created_at) "
                    "VALUES ('event-winner', 'bar-1', 'table-1', 'session-1', 'closed', "
                    "'bartender', 'shift-other', ?)",
                    ("2026-12-21T00:05:00Z",),
                )
        return await self._inner.execute(sql, params)

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


@pytest.mark.parametrize("winner_rotated", [True, False])
def test_close_table_session_race_reuses_single_rotation(
    db: LocalDatabase, winner_rotated: bool
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-RACE")
    _insert_table(db, "table-1", "bar-1", label="Table 1", number="1")
    _insert_table_session(db, "session-1", "table-1", "bar-1", token="old-token")

    app = create_app()
    app.state.db = _ConcurrentCloseDb(db, rotated=winner_rotated)
    with TestClient(app) as client:
        login = client.post("/api/staff/session", json={"code": "BAR1-CODE-RACE"})
        assert login.status_code == 200
        response = client.post("/api/staff/tables/table-1/close-session")

    assert response.status_code == 200
    body = response.json()
    assert body["closed_session_id"] == "session-1"
    assert body["closed_session"]["closed_at"] == "2026-12-21T00:05:00Z"
    assert body["closed_session"]["closed_by_role"] == "bartender"
    assert body["table"]["session"]["status"] == "open"
    if winner_rotated:
        assert body["table"]["session"]["id"] == "session-winner"
    else:
        assert body["table"]["session"]["id"] != "session-1"
    open_rows = asyncio.run(
        db.fetch_all(
            "SELECT id FROM table_sessions WHERE bar_id = 'bar-1' "
            "AND table_id = 'table-1' AND status = 'open'"
        )
    )
    assert len(open_rows) == 1
    assert open_rows[0]["id"] == body["table"]["session"]["id"]
    old = asyncio.run(
        db.fetch_one(
            "SELECT status, closed_by_role, closed_by_actor_id FROM table_sessions "
            "WHERE id = 'session-1'"
        )
    )
    assert old == {
        "status": "closed",
        "closed_by_role": "bartender",
        "closed_by_actor_id": "shift-other",
    }
    events = asyncio.run(
        db.fetch_all(
            "SELECT id, actor_role, actor_id FROM table_session_events "
            "WHERE table_session_id = 'session-1' AND action = 'closed'"
        )
    )
    assert len(events) == 1
    assert events[0]["actor_role"] == "bartender"
    assert events[0]["actor_id"] == "shift-other"
    if winner_rotated:
        assert events[0]["id"] == "event-winner"
