from __future__ import annotations

import asyncio
import json
import re

import pytest
from fastapi.testclient import TestClient

from local_db import LocalDatabase

NOW = "2026-12-21T00:00:00Z"
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _insert_bar(
    db: LocalDatabase,
    bar_id: str,
    slug: str,
    *,
    payments_enabled: int = 0,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, "My Bar", "Cocktails at home", "USD", payments_enabled, NOW, NOW),
        )
    )


def _insert_drink(
    db: LocalDatabase,
    drink_id: str,
    bar_id: str,
    name: str,
    *,
    price_cents: int = 0,
    is_available: int = 1,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, name, price_cents, is_available, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (drink_id, bar_id, name, price_cents, is_available, NOW, NOW),
        )
    )


def _order_counts(db: LocalDatabase) -> tuple[int, int, int]:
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


def test_create_order_happy_path_snapshots_items_computes_total_and_writes_event(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni", price_cents=1200)

    response = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-1",
            "guest_name": "Alex",
            "note": "No ice",
            "items": [{"drink_id": "drink-negroni", "quantity": 2, "note": "extra orange"}],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {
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
    assert UUID4_HEX.match(body["id"])
    assert body["guest_name"] == "Alex"
    assert body["status"] == "pending"
    assert body["payment_status"] == "not_required"
    assert body["total_cents"] == 2400
    assert body["note"] == "No ice"
    assert TIMESTAMP_Z.match(body["created_at"])
    assert body["updated_at"] == body["created_at"]
    assert "guest_token" not in body and "bar_id" not in body
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert set(item) == {
        "id",
        "drink_id",
        "drink_name",
        "unit_price_cents",
        "quantity",
        "note",
    }
    assert UUID4_HEX.match(item["id"])
    assert item["drink_id"] == "drink-negroni"
    assert item["drink_name"] == "Negroni"
    assert item["unit_price_cents"] == 1200
    assert item["quantity"] == 2
    assert item["note"] == "extra orange"

    order = asyncio.run(db.fetch_one("SELECT * FROM orders WHERE id = ?", (body["id"],)))
    assert order is not None
    assert order["bar_id"] == "bar-1"
    assert order["guest_token"] == "guest-1"
    assert order["guest_name"] == "Alex"
    assert order["status"] == "pending"
    assert order["payment_status"] == "not_required"
    assert order["total_cents"] == 2400
    assert order["note"] == "No ice"
    assert order["created_at"] == body["created_at"]
    assert order["updated_at"] == body["created_at"]

    stored_item = asyncio.run(
        db.fetch_one("SELECT * FROM order_items WHERE order_id = ?", (body["id"],))
    )
    assert stored_item is not None
    assert stored_item["drink_name"] == "Negroni"
    assert stored_item["unit_price_cents"] == 1200
    assert stored_item["quantity"] == 2
    assert stored_item["note"] == "extra orange"

    events = asyncio.run(
        db.fetch_all("SELECT * FROM order_events WHERE order_id = ?", (body["id"],))
    )
    assert len(events) == 1
    assert events[0]["status"] == "pending"
    assert events[0]["actor_role"] == "guest"
    assert events[0]["created_at"] == body["created_at"]
    assert UUID4_HEX.match(events[0]["id"])


def test_create_order_ignores_client_supplied_price_total_status_and_payment_fields(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni", price_cents=1200)

    response = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-1",
            "price_cents": 1,
            "unit_price_cents": 1,
            "total_cents": 1,
            "status": "served",
            "payment_status": "paid",
            "items": [
                {
                    "drink_id": "drink-negroni",
                    "quantity": 1,
                    "drink_name": "Hacked",
                    "unit_price_cents": 1,
                    "price_cents": 1,
                }
            ],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "pending"
    assert body["payment_status"] == "not_required"
    assert body["total_cents"] == 1200
    assert body["items"][0]["drink_name"] == "Negroni"
    assert body["items"][0]["unit_price_cents"] == 1200

    order = asyncio.run(db.fetch_one("SELECT * FROM orders WHERE id = ?", (body["id"],)))
    assert order is not None
    assert order["total_cents"] == 1200
    assert order["status"] == "pending"
    assert order["payment_status"] == "not_required"
    stored_item = asyncio.run(
        db.fetch_one("SELECT * FROM order_items WHERE order_id = ?", (body["id"],))
    )
    assert stored_item is not None
    assert stored_item["drink_name"] == "Negroni"
    assert stored_item["unit_price_cents"] == 1200


def test_create_order_rejects_unavailable_drink(client: TestClient, db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-1", "bar-1", "Lager", price_cents=600, is_available=0)

    response = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Lager is not available",
        "unavailable_drink_ids": ["drink-1"],
    }
    assert _order_counts(db) == (0, 0, 0)


def test_create_order_names_all_unavailable_drinks(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-lager", "bar-1", "Lager", is_available=0)
    _insert_drink(db, "drink-wine", "bar-1", "Wine", is_available=0)
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni", price_cents=1200)

    response = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-1",
            "items": [
                {"drink_id": "drink-lager", "quantity": 1},
                {"drink_id": "drink-negroni", "quantity": 1},
                {"drink_id": "drink-lager", "quantity": 2},
                {"drink_id": "drink-wine", "quantity": 1},
            ],
        },
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Lager and Wine are not available",
        "unavailable_drink_ids": ["drink-lager", "drink-wine"],
    }
    assert _order_counts(db) == (0, 0, 0)


def test_create_order_names_three_unavailable_drinks(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-lager", "bar-1", "Lager", is_available=0)
    _insert_drink(db, "drink-wine", "bar-1", "Wine", is_available=0)
    _insert_drink(db, "drink-soda", "bar-1", "Soda", is_available=0)

    response = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-1",
            "items": [
                {"drink_id": "drink-lager", "quantity": 1},
                {"drink_id": "drink-wine", "quantity": 1},
                {"drink_id": "drink-soda", "quantity": 1},
            ],
        },
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Lager, Wine and Soda are not available",
        "unavailable_drink_ids": ["drink-lager", "drink-wine", "drink-soda"],
    }
    assert _order_counts(db) == (0, 0, 0)


def test_create_order_rejects_unknown_drink_before_unavailable(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-lager", "bar-1", "Lager", is_available=0)

    response = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-1",
            "items": [
                {"drink_id": "drink-lager", "quantity": 1},
                {"drink_id": "missing-drink", "quantity": 1},
            ],
        },
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Drink not found"}
    assert _order_counts(db) == (0, 0, 0)


def test_create_order_rejects_unknown_or_cross_bar_drink(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_drink(db, "drink-other", "bar-2", "Other Drink", price_cents=500)

    for drink_id in ("missing-drink", "drink-other"):
        response = client.post(
            "/api/bars/my-bar/orders",
            json={
                "guest_token": "guest-1",
                "items": [{"drink_id": drink_id, "quantity": 1}],
            },
        )
        assert response.status_code == 404
        assert response.json() == {"detail": "Drink not found"}

    assert _order_counts(db) == (0, 0, 0)


def test_create_order_rejects_empty_or_missing_items(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    base = {"guest_token": "guest-1"}

    for body in (base, {**base, "items": []}):
        response = client.post("/api/bars/my-bar/orders", json=body)
        assert response.status_code == 422
        assert "detail" in response.json()

    response = client.post(
        "/api/bars/my-bar/orders",
        json={**base, "items": [{"drink_id": "x", "quantity": 1}] * 101},
    )
    assert response.status_code == 422
    assert _order_counts(db) == (0, 0, 0)


def test_create_order_rejects_quantity_out_of_range(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)

    for quantity in (0, -1, 100, 1.5, "two"):
        response = client.post(
            "/api/bars/my-bar/orders",
            json={
                "guest_token": "guest-1",
                "items": [{"drink_id": "drink-1", "quantity": quantity}],
            },
        )
        assert response.status_code == 422, quantity
        assert "detail" in response.json()

    assert _order_counts(db) == (0, 0, 0)


def test_create_order_requires_non_blank_guest_token(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    items = [{"drink_id": "drink-1", "quantity": 1}]

    for body in (
        {"items": items},
        {"guest_token": "", "items": items},
        {"guest_token": "   ", "items": items},
        {"guest_token": "x" * 101, "items": items},
    ):
        response = client.post("/api/bars/my-bar/orders", json=body)
        assert response.status_code == 422
        assert "detail" in response.json()

    assert _order_counts(db) == (0, 0, 0)


def test_create_order_unknown_bar_returns_404(client: TestClient, db: LocalDatabase) -> None:
    response = client.post(
        "/api/bars/does-not-exist/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    )
    assert response.status_code == 404
    assert response.json() == {"detail": "Bar not found"}


def test_create_order_is_all_or_nothing_when_any_item_invalid(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-ok", "bar-1", "Negroni", price_cents=1200)
    _insert_drink(db, "drink-soldout", "bar-1", "Lager", price_cents=600, is_available=0)

    response = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-1",
            "items": [
                {"drink_id": "drink-ok", "quantity": 1},
                {"drink_id": "drink-soldout", "quantity": 1},
            ],
        },
    )

    assert response.status_code == 409
    assert _order_counts(db) == (0, 0, 0)


def test_create_order_payment_status_unpaid_when_payments_enabled(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)

    response = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    )

    assert response.status_code == 201
    assert response.json()["payment_status"] == "unpaid"


def test_create_order_accepts_boundary_quantities_and_free_drink(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-one", "bar-1", "Negroni", price_cents=1200)
    _insert_drink(db, "drink-free", "bar-1", "Sparkling Water", price_cents=0)

    response = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-1",
            "items": [
                {"drink_id": "drink-one", "quantity": 1},
                {"drink_id": "drink-one", "quantity": 99},
                {"drink_id": "drink-free", "quantity": 99},
            ],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["total_cents"] == 1200 * 100
    assert [item["quantity"] for item in body["items"]] == [1, 99, 99]
    assert [item["unit_price_cents"] for item in body["items"]] == [1200, 1200, 0]


def test_create_order_accepts_mixed_case_bar_slug(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-negroni", "bar-1", "Negroni", price_cents=1200)

    response = client.post(
        "/api/bars/MY-BAR/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-negroni", "quantity": 1}],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["total_cents"] == 1200
    order = asyncio.run(db.fetch_one("SELECT * FROM orders WHERE id = ?", (body["id"],)))
    assert order is not None
    assert order["bar_id"] == "bar-1"

@pytest.mark.parametrize(
    "overrides",
    [
        {"guest_token": "guest\ud800"},
        {"guest_name": "Alex\ud800"},
        {"note": "No ice\ud800"},
        {"items": [{"drink_id": "drink\ud800", "quantity": 1, "note": "x"}]},
        {"items": [{"drink_id": "drink-1", "quantity": 1, "note": "x\ud800"}]},
        {"guest_name": "x" * 101 + "\ud800"},
    ],
)
def test_create_order_rejects_non_utf8_encodable_strings(
    client: TestClient, db: LocalDatabase, overrides: dict
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    body = {
        "guest_token": "guest-1",
        "guest_name": "Alex",
        "note": "No ice",
        "items": [{"drink_id": "drink-1", "quantity": 1, "note": "x"}],
        **overrides,
    }

    response = _post_json_ascii(client, "/api/bars/my-bar/orders", body)

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid UTF-8 string"}
    assert _order_counts(db) == (0, 0, 0)
    assert _count(db, "server_errors") == 0


def test_zero_total_order_is_paid_when_payments_enabled_and_not_required_otherwise(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_drink(db, "drink-free", "bar-1", "Sparkling Water", price_cents=0)

    response = client.post(
        "/api/bars/my-bar/orders",
        json={"guest_token": "guest-1", "items": [{"drink_id": "drink-free", "quantity": 1}]},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["payment_status"] == "paid"
    assert body["total_cents"] == 0
    assert body["currency"] == "USD"
    assert body["price_exponent_mode"] == "legacy_100"
    assert body["payment_state"] is None
    assert body["checkout_url"] is None
    assert body["expires_at"] is None
    for table in ("payments", "payment_events", "payment_sessions"):
        assert _count(db, table) == 0
    stored = asyncio.run(
        db.fetch_one("SELECT payment_status FROM orders WHERE id = ?", (body["id"],))
    )
    assert stored == {"payment_status": "paid"}

    _insert_bar(db, "bar-2", "other-bar", payments_enabled=0)
    _insert_drink(db, "drink-free-2", "bar-2", "Sparkling Water", price_cents=0)
    disabled = client.post(
        "/api/bars/other-bar/orders",
        json={"guest_token": "guest-1", "items": [{"drink_id": "drink-free-2", "quantity": 1}]},
    )
    assert disabled.status_code == 201
    assert disabled.json()["payment_status"] == "not_required"


def test_order_snapshots_and_payment_session_fields_on_guest_endpoints(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    first = client.post(
        "/api/bars/my-bar/orders",
        json={"guest_token": "guest-1", "items": [{"drink_id": "drink-1", "quantity": 1}]},
    )
    assert first.status_code == 201
    first_id = first.json()["id"]
    assert first.json()["currency"] == "USD"
    assert first.json()["price_exponent_mode"] == "legacy_100"

    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'EUR', price_exponent_mode = 'minor_units' "
            "WHERE id = 'bar-1'"
        )
    )
    second = client.post(
        "/api/bars/my-bar/orders",
        json={"guest_token": "guest-1", "items": [{"drink_id": "drink-1", "quantity": 1}]},
    )
    assert second.json()["currency"] == "EUR"
    assert second.json()["price_exponent_mode"] == "minor_units"

    # Snapshots stay pinned to the order even after the bar changes modes again.
    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'minor_units' "
            "WHERE id = 'bar-1'"
        )
    )
    old = client.get(
        f"/api/bars/my-bar/orders/{first_id}", params={"guest_token": "guest-1"}
    ).json()
    assert old["currency"] == "USD"
    assert old["price_exponent_mode"] == "legacy_100"
    assert old["payment_state"] is None
    assert old["checkout_url"] is None
    assert old["expires_at"] is None

    # Legacy NULL snapshots fall back to bar currency and legacy_100 (never bar mode).
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, status, payment_status, "
            "total_cents, created_at, updated_at) VALUES ('order-legacy', 'bar-1', "
            "'guest-1', 'pending', 'not_required', 900, ?, ?)",
            (NOW, NOW),
        )
    )
    legacy = client.get(
        "/api/bars/my-bar/orders/order-legacy", params={"guest_token": "guest-1"}
    ).json()
    assert legacy["currency"] == "JPY"
    assert legacy["price_exponent_mode"] == "legacy_100"

    # Open + unexpired session exposes checkout_url/expires_at to the owning guest.
    asyncio.run(
        db.execute(
            "INSERT INTO payment_sessions (id, bar_id, order_id, provider, amount_cents, "
            "currency, status, create_claim_token, checkout_url, expires_at, created_at, "
            "updated_at) VALUES ('ps-1', 'bar-1', ?, 'stub', 1200, 'USD', 'open', "
            "'claim-1', 'https://checkout.example/abc', '2099-01-01T00:00:00Z', ?, ?)",
            (first_id, NOW, NOW),
        )
    )
    open_order = client.get(
        f"/api/bars/my-bar/orders/{first_id}", params={"guest_token": "guest-1"}
    ).json()
    assert open_order["payment_state"] == "open"
    assert open_order["checkout_url"] == "https://checkout.example/abc"
    assert open_order["expires_at"] == "2099-01-01T00:00:00Z"
    listed = client.get(
        "/api/bars/my-bar/orders", params={"guest_token": "guest-1"}
    ).json()["orders"]
    assert next(order for order in listed if order["id"] == first_id)["payment_state"] == "open"
    other_guest = client.get(
        "/api/bars/my-bar/orders", params={"guest_token": "someone-else"}
    )
    assert other_guest.status_code == 200
    assert other_guest.json() == {"orders": []}
    assert client.get(
        f"/api/bars/my-bar/orders/{first_id}", params={"guest_token": "someone-else"}
    ).status_code == 404

    # Expired open sessions keep payment_state but must not leak checkout_url/expires_at.
    asyncio.run(
        db.execute(
            "UPDATE payment_sessions SET expires_at = '2000-01-01T00:00:00Z' WHERE id = 'ps-1'"
        )
    )
    expired = client.get(
        f"/api/bars/my-bar/orders/{first_id}", params={"guest_token": "guest-1"}
    ).json()
    assert expired["payment_state"] == "open"
    assert expired["checkout_url"] is None
    assert expired["expires_at"] is None
