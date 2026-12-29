from __future__ import annotations

import asyncio
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from local_db import LocalDatabase

NOW = "2026-12-21T00:00:00Z"
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")
TABLE_ORDER_KEYS = {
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


def _insert_bar(db: LocalDatabase, bar_id: str, slug: str, name: str = "My Bar") -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
            (bar_id, slug, name, "", "USD", NOW, NOW),
        )
    )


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


def _count(db: LocalDatabase, table: str) -> int:
    row = asyncio.run(db.fetch_one(f"SELECT COUNT(*) AS count FROM {table}"))
    assert row is not None
    return row["count"]


def test_migration_adds_tables_table_and_order_table_id(db: LocalDatabase) -> None:
    table_columns = {
        row["name"]
        for row in asyncio.run(db.fetch_all("PRAGMA table_info(tables)"))
    }
    assert {
        "id",
        "bar_id",
        "label",
        "qr_token",
        "is_active",
        "created_at",
        "updated_at",
    } <= table_columns
    order_columns = {
        row["name"]
        for row in asyncio.run(db.fetch_all("PRAGMA table_info(orders)"))
    }
    assert "table_id" in order_columns

    _insert_bar(db, "bar-1", "my-bar")
    _insert_table(db, "table-1", "bar-1", "4", "token-1")
    with pytest.raises(sqlite3.IntegrityError):
        _insert_table(db, "table-2", "bar-1", "5", "token-1")


def test_active_qr_resolves_bar_menu_and_table_metadata(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar", name="The Home Bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_table(db, "table-1", "bar-1", "4", "qr-active")

    response = client.get("/api/bars/_tables/qr-active")

    assert response.status_code == 200
    body = response.json()
    assert body["bar"]["slug"] == "my-bar"
    assert body["bar"]["name"] == "The Home Bar"
    assert body["table"] == {"id": "table-1", "label": "4"}
    assert [drink["name"] for drink in body["drinks"]] == ["Negroni"]
    assert "qr_token" not in response.text


def test_table_menu_empty_and_bar_isolation(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "bar-one", name="One")
    _insert_bar(db, "bar-2", "bar-two", name="Two")
    _insert_bar(db, "bar-3", "bar-three-empty", name="Three")
    _insert_drink(db, "drink-1", "bar-1", "Negroni")
    _insert_drink(db, "drink-2", "bar-2", "Secret Drink")
    _insert_table(db, "table-1", "bar-1", "4", "qr-bar-one")
    _insert_table(db, "table-2", "bar-2", "9", "qr-bar-two")
    _insert_table(db, "table-3", "bar-3", "1", "qr-bar-three-empty")

    one = client.get("/api/bars/_tables/qr-bar-one")
    assert one.status_code == 200
    assert [drink["name"] for drink in one.json()["drinks"]] == ["Negroni"]
    assert "Secret Drink" not in one.text

    two = client.get("/api/bars/_tables/qr-bar-two")
    assert two.status_code == 200
    assert [drink["name"] for drink in two.json()["drinks"]] == ["Secret Drink"]
    assert "Negroni" not in two.text

    empty = client.get("/api/bars/_tables/qr-bar-three-empty")
    assert empty.status_code == 200
    assert empty.json()["drinks"] == []
    assert empty.json()["categories"] == []
    assert empty.json()["table"] == {"id": "table-3", "label": "1"}


def test_invalid_and_inactive_qr_return_clear_errors(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_table(db, "table-inactive", "bar-1", "12", "qr-inactive", is_active=0)

    unknown = client.get("/api/bars/_tables/does-not-exist")
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "Table not found"}

    inactive = client.get("/api/bars/_tables/qr-inactive")
    assert inactive.status_code == 410
    assert inactive.json() == {"detail": "Table is unavailable"}

    long_token = client.get(f"/api/bars/_tables/{'x' * 101}")
    assert long_token.status_code == 404
    assert long_token.json() == {"detail": "Table not found"}

    inactive_order = client.post(
        "/api/bars/_tables/qr-inactive/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    )
    assert inactive_order.status_code == 410
    assert _count(db, "orders") == 0

    inactive_list = client.get(
        "/api/bars/_tables/qr-inactive/orders", params={"guest_token": "guest-1"}
    )
    assert inactive_list.status_code == 410
    assert inactive_list.json() == {"detail": "Table is unavailable"}

    inactive_status = client.get(
        "/api/bars/_tables/qr-inactive/orders/order-1",
        params={"guest_token": "guest-1"},
    )
    assert inactive_status.status_code == 410
    assert inactive_status.json() == {"detail": "Table is unavailable"}

    unknown_list = client.get(
        "/api/bars/_tables/does-not-exist/orders", params={"guest_token": "guest-1"}
    )
    assert unknown_list.status_code == 404
    assert unknown_list.json() == {"detail": "Table not found"}

    unknown_status = client.get(
        "/api/bars/_tables/does-not-exist/orders/order-1",
        params={"guest_token": "guest-1"},
    )
    assert unknown_status.status_code == 404
    assert unknown_status.json() == {"detail": "Table not found"}


def test_table_order_derives_bar_and_table_server_side_and_ignores_tampering(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar", name="My Bar")
    _insert_bar(db, "bar-2", "other-bar", name="Other Bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_table(db, "table-1", "bar-1", "4", "qr-table-1")
    _insert_table(db, "table-other", "bar-1", "5", "qr-table-other")
    _insert_table(db, "table-bar2", "bar-2", "1", "qr-bar-2")

    response = client.post(
        "/api/bars/_tables/qr-table-1/orders",
        json={
            "guest_token": "guest-1",
            "guest_name": "Alex",
            "bar_id": "bar-2",
            "table_id": "table-bar2",
            "slug": "other-bar",
            "status": "served",
            "items": [{"drink_id": "drink-1", "quantity": 2, "note": "no ice"}],
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == TABLE_ORDER_KEYS - {"status_history"}
    assert body["table_id"] == "table-1"
    assert body["table_label"] == "4"
    assert body["total_cents"] == 2400
    assert body["status"] == "pending"
    assert "bar_id" not in body

    stored = asyncio.run(db.fetch_one("SELECT * FROM orders WHERE id = ?", (body["id"],)))
    assert stored is not None
    assert stored["bar_id"] == "bar-1"
    assert stored["table_id"] == "table-1"
    assert stored["guest_token"] == "guest-1"

    status = client.get(
        f"/api/bars/_tables/qr-table-1/orders/{body['id']}",
        params={"guest_token": "guest-1"},
    )
    assert status.status_code == 200
    status_body = status.json()
    assert set(status_body) == TABLE_ORDER_KEYS
    assert status_body["table_id"] == "table-1"
    assert status_body["table_label"] == "4"

    slug_status = client.get(
        f"/api/bars/my-bar/orders/{body['id']}", params={"guest_token": "guest-1"}
    )
    assert slug_status.status_code == 404
    assert slug_status.json() == {"detail": "Order not found"}


def test_table_order_rejects_other_bar_drink_and_unavailable_drink(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni")
    _insert_drink(db, "drink-bar2", "bar-2", "Other Drink")
    _insert_drink(db, "drink-soldout", "bar-1", "Sold Out", is_available=0)
    _insert_table(db, "table-1", "bar-1", "4", "qr-table-1")

    foreign = client.post(
        "/api/bars/_tables/qr-table-1/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-bar2", "quantity": 1}],
        },
    )
    assert foreign.status_code == 404
    assert foreign.json() == {"detail": "Drink not found"}

    unavailable = client.post(
        "/api/bars/_tables/qr-table-1/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-soldout", "quantity": 1}],
        },
    )
    assert unavailable.status_code == 409
    assert unavailable.json()["unavailable_drink_ids"] == ["drink-soldout"]
    assert _count(db, "orders") == 0


def test_table_orders_isolated_across_guests_tables_and_bars(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni")
    _insert_drink(db, "drink-2", "bar-2", "Other Negroni")
    _insert_table(db, "table-a", "bar-1", "4", "qr-table-a")
    _insert_table(db, "table-b", "bar-1", "5", "qr-table-b")
    _insert_table(db, "table-c", "bar-2", "1", "qr-table-c")

    order_a = client.post(
        "/api/bars/_tables/qr-table-a/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    ).json()
    order_b = client.post(
        "/api/bars/_tables/qr-table-b/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 2}],
        },
    ).json()
    order_c = client.post(
        "/api/bars/_tables/qr-table-c/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-2", "quantity": 1}],
        },
    ).json()
    assert UUID4_HEX.match(order_a["id"])

    listed = client.get(
        "/api/bars/_tables/qr-table-a/orders", params={"guest_token": "guest-1"}
    )
    assert listed.status_code == 200
    assert [order["id"] for order in listed.json()["orders"]] == [order_a["id"]]
    assert listed.json()["orders"][0]["table_label"] == "4"

    cases = [
        ("qr-table-a", order_b["id"], "guest-1"),
        ("qr-table-a", order_a["id"], "guest-2"),
        ("qr-table-a", order_c["id"], "guest-1"),
        ("qr-table-b", order_a["id"], "guest-1"),
        ("qr-table-c", order_a["id"], "guest-1"),
        ("qr-table-c", order_c["id"], "guest-2"),
    ]
    for token, order_id, guest_token in cases:
        response = client.get(
            f"/api/bars/_tables/{token}/orders/{order_id}",
            params={"guest_token": guest_token},
        )
        assert response.status_code == 404, (token, order_id, guest_token)
        assert response.json() == {"detail": "Order not found"}

    other_guest = client.get(
        "/api/bars/_tables/qr-table-a/orders", params={"guest_token": "guest-2"}
    )
    assert other_guest.status_code == 200
    assert other_guest.json() == {"orders": []}

    cross_bar_slug = client.get(
        f"/api/bars/other-bar/orders/{order_a['id']}", params={"guest_token": "guest-1"}
    )
    assert cross_bar_slug.status_code == 404

    for token in ("", "   ", "x" * 101):
        invalid = client.get(
            "/api/bars/_tables/qr-table-a/orders", params={"guest_token": token}
        )
        assert invalid.status_code == 422
        assert invalid.json() == {"detail": "Invalid guest_token"}
        invalid_status = client.get(
            f"/api/bars/_tables/qr-table-a/orders/{order_a['id']}",
            params={"guest_token": token},
        )
        assert invalid_status.status_code == 422


def test_table_order_flag_off_stays_not_required_without_provider_calls(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    from payments import StubPaymentProvider

    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-table-orders-test.db")
    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", "stub-secret")
    monkeypatch.delenv("PAYMENTS_KILL_SWITCH", raising=False)
    calls: list[str] = []

    def forbidden_create_checkout(self, **kwargs):
        calls.append("create_checkout")
        raise AssertionError("provider must not be called while payments are disabled")

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", forbidden_create_checkout)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_table(db, "table-1", "bar-1", "4", "qr-table-1")
    created = client.post(
        "/api/bars/_tables/qr-table-1/orders",
        json={"guest_token": "guest-1", "items": [{"drink_id": "drink-1", "quantity": 2}]},
    )
    assert created.status_code == 201
    body = created.json()
    assert (
        body["payment_status"],
        body["table_id"],
        body["total_cents"],
        body["currency"],
    ) == ("not_required", "table-1", 2400, "USD")
    checkout = client.post(
        f"/api/bars/_tables/qr-table-1/orders/{body['id']}/checkout-session",
        json={"guest_token": "guest-1"},
    )
    assert (checkout.status_code, checkout.json()) == (
        409, {"detail": "Payments are disabled"},
    )
    assert calls == []
    assert _count(db, "payments") == 0
    assert _count(db, "payment_sessions") == 0
    stored = asyncio.run(
        db.fetch_one("SELECT payment_status FROM orders WHERE id = ?", (body["id"],))
    )
    assert stored == {"payment_status": "not_required"}


def test_table_order_payment_status_and_snapshots_follow_bar_config(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    asyncio.run(db.execute(
        "UPDATE bars SET payments_enabled = 1, currency = 'CAD', "
        "price_exponent_mode = 'minor_units' WHERE id = 'bar-1'"
    ))
    _insert_drink(db, "drink-1", "bar-1", "Poutine", price_cents=1250)
    _insert_drink(db, "drink-free", "bar-1", "Tap Water", price_cents=0)
    _insert_table(db, "table-1", "bar-1", "4", "qr-table-1")
    paid = client.post(
        "/api/bars/_tables/qr-table-1/orders",
        json={"guest_token": "guest-1", "items": [{"drink_id": "drink-1", "quantity": 2}]},
    )
    assert paid.status_code == 201
    body = paid.json()
    assert (
        body["payment_status"],
        body["total_cents"],
        body["currency"],
        body["price_exponent_mode"],
        body["table_id"],
    ) == ("unpaid", 2500, "CAD", "minor_units", "table-1")
    free = client.post(
        "/api/bars/_tables/qr-table-1/orders",
        json={"guest_token": "guest-2", "items": [{"drink_id": "drink-free", "quantity": 1}]},
    )
    assert free.status_code == 201
    free_body = free.json()
    assert (
        free_body["payment_status"],
        free_body["total_cents"],
        free_body["currency"],
        free_body["table_id"],
    ) == ("paid", 0, "CAD", "table-1")

    # Mutate bar config after order creation; snapshots must remain authoritative.
    asyncio.run(db.execute(
        "UPDATE bars SET currency = 'USD', price_exponent_mode = 'legacy_100' "
        "WHERE id = 'bar-1'"
    ))
    for order_id, payment_status in (
        (body["id"], "unpaid"),
        (free_body["id"], "paid"),
    ):
        stored = asyncio.run(db.fetch_one(
            "SELECT currency, price_exponent_mode, payment_status, table_id "
            "FROM orders WHERE id = ?",
            (order_id,),
        ))
        assert stored == {
            "currency": "CAD", "price_exponent_mode": "minor_units",
            "payment_status": payment_status, "table_id": "table-1",
        }
    assert _count(db, "payments") == 0
    assert _count(db, "payment_sessions") == 0


def test_existing_slug_order_has_no_table_metadata(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni")

    created = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    )
    assert created.status_code == 201
    assert created.json()["table_id"] is None
    assert created.json()["table_label"] is None

    fetched = client.get(
        f"/api/bars/my-bar/orders/{created.json()['id']}",
        params={"guest_token": "guest-1"},
    )
    assert fetched.status_code == 200
    assert fetched.json()["table_id"] is None
    assert fetched.json()["table_label"] is None


def test_table_routes_do_not_shadow_bar_slug_named_tables(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-tables", "tables", name="Tables Bar")
    _insert_bar(db, "bar-other", "other-bar")
    _insert_drink(db, "drink-1", "bar-tables", "Negroni")
    _insert_drink(db, "drink-2", "bar-other", "Other Drink")
    _insert_table(db, "table-other", "bar-other", "9", "orders")

    menu = client.get("/api/bars/tables")
    assert menu.status_code == 200
    assert menu.json()["bar"]["slug"] == "tables"
    assert [drink["name"] for drink in menu.json()["drinks"]] == ["Negroni"]
    assert "table" not in menu.json()

    created = client.post(
        "/api/bars/tables/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    )
    assert created.status_code == 201
    assert created.json()["table_id"] is None
    assert created.json()["table_label"] is None

    listed = client.get(
        "/api/bars/tables/orders", params={"guest_token": "guest-1"}
    )
    assert listed.status_code == 200
    assert [order["id"] for order in listed.json()["orders"]] == [created.json()["id"]]
    assert listed.json()["orders"][0]["table_label"] is None

    # The underscored table namespace still resolves a QR token literally named "orders".
    other_table = client.get("/api/bars/_tables/orders")
    assert other_table.status_code == 200
    assert other_table.json()["bar"]["slug"] == "other-bar"
    assert other_table.json()["table"] == {"id": "table-other", "label": "9"}
