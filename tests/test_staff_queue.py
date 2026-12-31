from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable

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
    "table_id",
    "table_label",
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


def test_staff_orders_include_table_metadata_for_table_orders(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-TABLE")
    asyncio.run(
        db.execute(
            "INSERT INTO tables (id, bar_id, label, qr_token, is_active, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            ("table-1", "bar-1", "4", "qr-table", NOW, NOW),
        )
    )
    staff = _staff_client(db, "BAR1-CODE-TABLE")

    created = staff.post(
        "/api/bars/_tables/qr-table/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-negroni", "quantity": 1}],
        },
    )
    assert created.status_code == 201
    order_id = created.json()["id"]

    listed = staff.get("/api/staff/orders")
    assert listed.status_code == 200
    orders = listed.json()["orders"]
    assert [order["id"] for order in orders] == [order_id]
    assert orders[0]["table_id"] == "table-1"
    assert orders[0]["table_label"] == "4"

    patched = staff.patch(f"/api/staff/orders/{order_id}", json={"status": "accepted"})
    assert patched.status_code == 200
    assert patched.json()["table_id"] == "table-1"
    assert patched.json()["table_label"] == "4"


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
    label: str,
    qr_token: str,
    *,
    is_active: int = 1,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO tables (id, bar_id, label, qr_token, is_active, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (table_id, bar_id, label, qr_token, is_active, NOW, NOW),
        )
    )


def test_staff_orders_filter_by_table_and_detail_authz(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "bar-one")
    _insert_bar(db, "bar-2", "bar-two")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni")
    _insert_drink(db, "drink-secret", "bar-2", "Secret")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-FILTER")
    _insert_shift_code(db, "bar-2", "BAR2-CODE-FILTER", role="server")
    _insert_table(db, "table-a", "bar-1", "4", "qr-a")
    _insert_table(db, "table-b", "bar-1", "5", "qr-b")
    _insert_table(db, "table-c", "bar-2", "9", "qr-c")

    table_order = _client(db).post(
        "/api/bars/_tables/qr-a/orders",
        json={
            "guest_token": "guest-table",
            "guest_name": "Table Guest",
            "items": [{"drink_id": "drink-negroni", "quantity": 1}],
        },
    )
    assert table_order.status_code == 201
    table_order_id = table_order.json()["id"]
    walkup = _client(db).post(
        "/api/bars/bar-one/orders",
        json={
            "guest_token": "guest-walkup",
            "guest_name": "Walk-up Guest",
            "items": [{"drink_id": "drink-negroni", "quantity": 1}],
        },
    )
    assert walkup.status_code == 201
    walkup_id = walkup.json()["id"]
    other_bar = _client(db).post(
        "/api/bars/_tables/qr-c/orders",
        json={
            "guest_token": "guest-bar2",
            "items": [{"drink_id": "drink-secret", "quantity": 1}],
        },
    )
    assert other_bar.status_code == 201

    anonymous = _client(db)
    assert anonymous.get("/api/staff/tables").status_code == 401
    assert anonymous.get("/api/staff/orders", params={"table_id": "table-a"}).status_code == 401
    assert anonymous.get(f"/api/staff/orders/{table_order_id}").status_code == 401

    staff = _staff_client(db, "BAR1-CODE-FILTER")
    tables = staff.get("/api/staff/tables")
    assert tables.status_code == 200
    assert tables.json() == {
        "tables": [
            {
                "id": "table-a",
                "label": "4",
                "is_active": True,
                "session_epoch": 0,
                "session_closed_at": None,
                "active_order_count": 1,
            },
            {
                "id": "table-b",
                "label": "5",
                "is_active": True,
                "session_epoch": 0,
                "session_closed_at": None,
                "active_order_count": 0,
            },
        ]
    }

    by_table = staff.get("/api/staff/orders", params={"table_id": "table-a"})
    assert by_table.status_code == 200
    assert [order["id"] for order in by_table.json()["orders"]] == [table_order_id]
    assert by_table.json()["orders"][0]["table_label"] == "4"

    unassigned = staff.get("/api/staff/orders", params={"table_id": "unassigned"})
    assert unassigned.status_code == 200
    assert [order["id"] for order in unassigned.json()["orders"]] == [walkup_id]
    assert unassigned.json()["orders"][0]["table_id"] is None
    assert unassigned.json()["orders"][0]["table_label"] is None

    empty_table = staff.get(
        "/api/staff/orders", params={"status": "all", "table_id": "table-b"}
    )
    assert empty_table.status_code == 200
    assert empty_table.json()["orders"] == []

    detail = staff.get(f"/api/staff/orders/{table_order_id}")
    assert detail.status_code == 200
    assert set(detail.json()) == ORDER_KEYS
    assert detail.json()["table_id"] == "table-a"
    assert detail.json()["table_label"] == "4"
    assert staff.get(f"/api/staff/orders/{walkup_id}").json()["table_id"] is None

    other_staff = _staff_client(db, "BAR2-CODE-FILTER")
    assert other_staff.get(f"/api/staff/orders/{table_order_id}").status_code == 404
    assert [t["id"] for t in other_staff.get("/api/staff/tables").json()["tables"]] == [
        "table-c"
    ]


def test_staff_close_table_session_rotates_visit_and_preserves_history(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "bar-one")
    _insert_bar(db, "bar-2", "bar-two")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-CLOSE")
    _insert_shift_code(db, "bar-2", "BAR2-CODE-CLOSE")
    _insert_table(db, "table-a", "bar-1", "4", "qr-a")
    _insert_table(db, "table-c", "bar-2", "9", "qr-c")

    guest = _client(db)
    old_order = guest.post(
        "/api/bars/_tables/qr-a/orders",
        json={
            "guest_token": "guest-1",
            "guest_name": "Old Visit",
            "items": [{"drink_id": "drink-negroni", "quantity": 1}],
        },
    )
    assert old_order.status_code == 201
    old_order_id = old_order.json()["id"]
    walkup = _client(db).post(
        "/api/bars/bar-one/orders",
        json={
            "guest_token": "guest-walkup",
            "guest_name": "Walk-up Guest",
            "items": [{"drink_id": "drink-negroni", "quantity": 1}],
        },
    )
    assert walkup.status_code == 201
    walkup_id = walkup.json()["id"]

    anonymous = _client(db)
    assert anonymous.post("/api/staff/tables/table-a/close").status_code == 401

    staff = _staff_client(db, "BAR1-CODE-CLOSE")
    other_staff = _staff_client(db, "BAR2-CODE-CLOSE")
    assert other_staff.post("/api/staff/tables/table-a/close").status_code == 404
    assert staff.post("/api/staff/tables/missing/close").status_code == 404

    blocked = staff.post("/api/staff/tables/table-a/close")
    assert blocked.status_code == 409
    assert blocked.json() == {"detail": "Table has active orders"}
    row = asyncio.run(
        db.fetch_one(
            "SELECT session_epoch, session_closed_at FROM tables WHERE id = ?",
            ("table-a",),
        )
    )
    assert row == {"session_epoch": 0, "session_closed_at": None}
    assert _count(db, "table_session_events") == 0

    for target in ("accepted", "preparing", "ready", "served"):
        response = staff.patch(f"/api/staff/orders/{old_order_id}", json={"status": target})
        assert response.status_code == 200

    closed = staff.post("/api/staff/tables/table-a/close")
    assert closed.status_code == 200
    closed_table = closed.json()["table"]
    assert closed_table["id"] == "table-a"
    assert closed_table["session_epoch"] == 1
    assert TIMESTAMP_Z.match(closed_table["session_closed_at"])
    assert closed_table["active_order_count"] == 0

    event = asyncio.run(
        db.fetch_one(
            "SELECT bar_id, table_id, action, session_epoch, actor_role, actor_id, "
            "created_at FROM table_session_events WHERE table_id = ?",
            ("table-a",),
        )
    )
    assert event is not None
    assert event["bar_id"] == "bar-1"
    assert event["action"] == "closed"
    assert event["session_epoch"] == 1
    assert event["actor_role"] == "bartender"
    assert event["actor_id"] == "shift-bar-1-bartender"
    assert TIMESTAMP_Z.match(event["created_at"])

    stored = asyncio.run(
        db.fetch_one(
            "SELECT status, table_id, table_session_epoch FROM orders WHERE id = ?",
            (old_order_id,),
        )
    )
    assert stored == {"status": "served", "table_id": "table-a", "table_session_epoch": 0}
    history = staff.get("/api/staff/orders", params={"status": "all"})
    assert old_order_id in [order["id"] for order in history.json()["orders"]]

    # Walk-up orders keep working untouched by the table session close.
    unassigned_ids = [
        order["id"]
        for order in staff.get(
            "/api/staff/orders", params={"table_id": "unassigned"}
        ).json()["orders"]
    ]
    assert walkup_id in unassigned_ids

    old_list = guest.get("/api/bars/_tables/qr-a/orders", params={"guest_token": "guest-1"})
    assert old_list.status_code == 200
    assert old_list.json() == {"orders": []}
    old_status = guest.get(
        f"/api/bars/_tables/qr-a/orders/{old_order_id}", params={"guest_token": "guest-1"}
    )
    assert old_status.status_code == 404

    new_order = guest.post(
        "/api/bars/_tables/qr-a/orders",
        json={
            "guest_token": "guest-1",
            "guest_name": "New Visit",
            "items": [{"drink_id": "drink-negroni", "quantity": 2}],
        },
    )
    assert new_order.status_code == 201
    new_order_id = new_order.json()["id"]
    assert new_order.json()["table_id"] == "table-a"
    assert new_order.json()["table_label"] == "4"
    new_stored = asyncio.run(
        db.fetch_one(
            "SELECT table_session_epoch FROM orders WHERE id = ?", (new_order_id,)
        )
    )
    assert new_stored == {"table_session_epoch": 1}
    new_list = guest.get("/api/bars/_tables/qr-a/orders", params={"guest_token": "guest-1"})
    assert [order["id"] for order in new_list.json()["orders"]] == [new_order_id]
    new_status = guest.get(
        f"/api/bars/_tables/qr-a/orders/{new_order_id}", params={"guest_token": "guest-1"}
    )
    assert new_status.status_code == 200

    # A new active order in the new visit blocks closing again.
    assert staff.post("/api/staff/tables/table-a/close").status_code == 409
    cancelled = staff.patch(
        f"/api/staff/orders/{new_order_id}", json={"status": "cancelled"}
    )
    assert cancelled.status_code == 200
    assert staff.post("/api/staff/tables/table-a/close").json()["table"]["session_epoch"] == 2


def test_staff_close_inactive_table_rejected_without_mutation(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "bar-one")
    _insert_bar(db, "bar-2", "bar-two")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-INACTIVE")
    _insert_shift_code(db, "bar-2", "BAR2-CODE-INACTIVE")
    _insert_table(db, "table-inactive", "bar-1", "12", "qr-inactive", is_active=0)
    _insert_table(db, "table-other", "bar-2", "9", "qr-other")

    anonymous = _client(db)
    assert anonymous.post("/api/staff/tables/table-inactive/close").status_code == 401

    staff = _staff_client(db, "BAR1-CODE-INACTIVE")
    other_staff = _staff_client(db, "BAR2-CODE-INACTIVE")
    assert other_staff.post("/api/staff/tables/table-inactive/close").status_code == 404
    assert staff.post("/api/staff/tables/table-other/close").status_code == 404
    assert staff.post("/api/staff/tables/missing/close").status_code == 404

    rejected = staff.post("/api/staff/tables/table-inactive/close")
    assert rejected.status_code == 409
    assert rejected.json() == {"detail": "Table is inactive"}
    row = asyncio.run(
        db.fetch_one(
            "SELECT is_active, session_epoch, session_closed_at, updated_at "
            "FROM tables WHERE id = ?",
            ("table-inactive",),
        )
    )
    assert row == {
        "is_active": 0,
        "session_epoch": 0,
        "session_closed_at": None,
        "updated_at": NOW,
    }
    assert _count(db, "table_session_events") == 0

    # The inactive guard takes precedence over the active-orders guard.
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
            "payment_status, total_cents, note, table_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'pending', 'not_required', 0, '', ?, ?, ?)",
            (
                "order-inactive",
                "bar-1",
                "guest-inactive",
                "Inactive Guest",
                "table-inactive",
                NOW,
                NOW,
            ),
        )
    )
    still_rejected = staff.post("/api/staff/tables/table-inactive/close")
    assert still_rejected.status_code == 409
    assert still_rejected.json() == {"detail": "Table is inactive"}
    row = asyncio.run(
        db.fetch_one(
            "SELECT session_epoch, session_closed_at, updated_at FROM tables WHERE id = ?",
            ("table-inactive",),
        )
    )
    assert row == {"session_epoch": 0, "session_closed_at": None, "updated_at": NOW}
    assert _count(db, "table_session_events") == 0


def test_admin_session_can_close_table_session(db: LocalDatabase) -> None:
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
    table = admin.post("/api/admin/tables", json={"label": "7"})
    assert table.status_code == 201
    table_body = table.json()["table"]
    category = admin.post(
        "/api/staff/menu/categories", json={"name": "Classics", "sort_order": 0}
    )
    assert category.status_code == 201
    drink = admin.post(
        "/api/staff/menu/drinks",
        json={
            "name": "Negroni",
            "category_id": category.json()["category"]["id"],
            "price_cents": 1200,
        },
    )
    assert drink.status_code == 201

    created = _client(db).post(
        f"/api/bars/_tables/{table_body['qr_token']}/orders",
        json={
            "guest_token": "guest-admin-table",
            "items": [{"drink_id": drink.json()["drink"]["id"], "quantity": 1}],
        },
    )
    assert created.status_code == 201
    order_id = created.json()["id"]
    for target in ("accepted", "preparing", "ready", "served"):
        response = admin.patch(
            f"/api/staff/orders/{order_id}", json={"status": target}
        )
        assert response.status_code == 200

    closed = admin.post(f"/api/staff/tables/{table_body['id']}/close")
    assert closed.status_code == 200
    assert closed.json()["table"]["session_epoch"] == 1
    event = asyncio.run(
        db.fetch_one(
            "SELECT actor_role, actor_id FROM table_session_events WHERE table_id = ?",
            (table_body["id"],),
        )
    )
    assert event == {"actor_role": "admin", "actor_id": None}


class _RacingTableCloseDatabase:
    """Run a concurrent write right before close's guarded batch."""

    def __init__(
        self,
        inner: LocalDatabase,
        before_batch: Callable[[LocalDatabase], Awaitable[None]],
    ) -> None:
        self._inner = inner
        self._before_batch = before_batch
        self._injected = False

    async def fetch_all(self, sql, params=()):
        return await self._inner.fetch_all(sql, params)

    async def fetch_one(self, sql, params=()):
        return await self._inner.fetch_one(sql, params)

    async def execute(self, sql, params=()):
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements):
        return await self._inner.execute_many(statements)

    async def batch(self, statements):
        if not self._injected:
            self._injected = True
            await self._before_batch(self._inner)
        await self._inner.batch(statements)


def _close_race_client(db: LocalDatabase, code: str) -> tuple[TestClient, object]:
    _insert_bar(db, "bar-1", "bar-one")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni")
    _insert_shift_code(db, "bar-1", code)
    _insert_table(db, "table-a", "bar-1", "4", "qr-a")
    app = create_app()
    app.state.db = db
    client = TestClient(app)
    login = client.post("/api/staff/session", json={"code": code})
    assert login.status_code == 200
    return client, app


def test_close_table_session_rechecks_active_orders_in_guarded_batch(
    db: LocalDatabase,
) -> None:
    client, app = _close_race_client(db, "BAR1-CODE-RACE-ORDER")

    async def inject_active_order(inner: LocalDatabase) -> None:
        await inner.execute(
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
            "payment_status, total_cents, note, table_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'pending', 'not_required', 0, '', ?, ?, ?)",
            ("order-race", "bar-1", "guest-race", "Race Guest", "table-a", NOW, NOW),
        )

    app.state.db = _RacingTableCloseDatabase(db, inject_active_order)
    blocked = client.post("/api/staff/tables/table-a/close")
    assert blocked.status_code == 409
    assert blocked.json() == {"detail": "Table has active orders"}
    row = asyncio.run(
        db.fetch_one(
            "SELECT session_epoch, session_closed_at FROM tables WHERE id = ?",
            ("table-a",),
        )
    )
    assert row == {"session_epoch": 0, "session_closed_at": None}
    assert _count(db, "table_session_events") == 0


def test_close_table_session_rejects_concurrent_epoch_advance_and_keeps_one_event(
    db: LocalDatabase,
) -> None:
    client, app = _close_race_client(db, "BAR1-CODE-RACE-EPOCH")

    async def advance_epoch(inner: LocalDatabase) -> None:
        await inner.execute(
            "UPDATE tables SET session_epoch = session_epoch + 1, "
            "session_closed_at = ?, updated_at = ? WHERE id = ?",
            (NOW, NOW, "table-a"),
        )
        await inner.execute(
            "INSERT INTO table_session_events (id, bar_id, table_id, action, "
            "session_epoch, actor_role, actor_id, created_at) "
            "VALUES (?, ?, ?, 'closed', ?, ?, ?, ?)",
            ("concurrent-event", "bar-1", "table-a", 1, "server", "shift-other", NOW),
        )

    app.state.db = _RacingTableCloseDatabase(db, advance_epoch)
    blocked = client.post("/api/staff/tables/table-a/close")
    assert blocked.status_code == 409
    assert blocked.json() == {"detail": "Table session changed — refresh and retry"}
    row = asyncio.run(
        db.fetch_one(
            "SELECT session_epoch, session_closed_at FROM tables WHERE id = ?",
            ("table-a",),
        )
    )
    assert row == {"session_epoch": 1, "session_closed_at": NOW}
    events = asyncio.run(
        db.fetch_all("SELECT id, session_epoch FROM table_session_events")
    )
    assert events == [{"id": "concurrent-event", "session_epoch": 1}]
