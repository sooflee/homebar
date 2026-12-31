from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from auth import SESSION_COOKIE, sign_session
from local_db import LocalDatabase

SECRET = "test-session-secret"
SIGNUP = {
    "email": "host@example.com",
    "password": "correct horse",
    "bar_name": "My Bar",
    "slug": "my-bar",
}


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)


def _signup(client: TestClient, **overrides) -> tuple[str, str]:
    response = client.post("/api/auth/signup", json={**SIGNUP, **overrides})
    assert response.status_code == 201
    body = response.json()
    token = response.cookies[SESSION_COOKIE]
    return body["bar"]["id"], token


def _auth(token: str) -> dict[str, str]:
    return {"Cookie": f"{SESSION_COOKIE}={token}"}


def _insert_order(
    db: LocalDatabase,
    order_id: str,
    bar_id: str,
    *,
    status: str = "pending",
    payment_status: str = "not_required",
    total_cents: int = 0,
    guest_name: str = "",
    note: str = "",
    created_at: str = "2026-12-21T00:00:00Z",
    updated_at: str | None = None,
    guest_token: str = "guest-secret",
    table_id: str | None = None,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, payment_status, "
            "total_cents, note, table_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                order_id,
                bar_id,
                guest_token,
                guest_name,
                status,
                payment_status,
                total_cents,
                note,
                table_id,
                created_at,
                updated_at or created_at,
            ),
        )
    )


def _insert_table(
    db: LocalDatabase,
    table_id: str,
    bar_id: str,
    label: str,
    *,
    qr_token: str | None = None,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO tables (id, bar_id, label, qr_token, is_active, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            (
                table_id,
                bar_id,
                label,
                qr_token or f"qr-{table_id}",
                "2026-12-21T00:00:00Z",
                "2026-12-21T00:00:00Z",
            ),
        )
    )


def _insert_drink(db: LocalDatabase, drink_id: str, bar_id: str, name: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, name, price_cents, is_available, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            (drink_id, bar_id, name, 1200, "2026-12-21T00:00:00Z", "2026-12-21T00:00:00Z"),
        )
    )


def _insert_item(
    db: LocalDatabase,
    item_id: str,
    order_id: str,
    *,
    drink_id: str | None = None,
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


def _insert_payment_action(
    db: LocalDatabase,
    event_id: str,
    bar_id: str,
    order_id: str,
    *,
    action: str,
    actor_role: str,
    reason: str = "",
    from_status: str = "unpaid",
    to_status: str | None = None,
    created_at: str = "2026-12-21T00:00:00Z",
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO payment_action_events (id, bar_id, order_id, action, "
            "from_status, to_status, actor_role, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event_id, bar_id, order_id, action, from_status,
                to_status or ("comped" if action == "comp" else "void"),
                actor_role, reason, created_at,
            ),
        )
    )


def test_list_orders_requires_admin_session(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = client.get("/api/admin/orders")
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}

    # Auth is enforced before query-parameter validation.
    for query in (
        "?status=bogus",
        "?limit=0",
        "?limit=101",
        "?offset=-1",
        "?table_id=x",
        f"?table_id={'x' * 101}",
        "?guest_name=x",
        f"?guest_name={'x' * 101}",
    ):
        response = client.get(f"/api/admin/orders{query}")
        assert response.status_code == 401, query
        assert response.json() == {"detail": "Not authenticated"}

    _, token = _signup(client)

    tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
    response = client.get("/api/admin/orders", headers=_auth(tampered))
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}

    expired = sign_session(
        {
            "sub": "user-1",
            "bar_id": "bar-1",
            "role": "admin",
            "iat": int(time.time()) - 1000,
            "exp": int(time.time()) - 1,
        },
        SECRET,
    )
    response = client.get("/api/admin/orders", headers=_auth(expired))
    assert response.status_code == 401

    assert client.post("/api/auth/logout").status_code == 204
    response = client.get("/api/admin/orders")
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}

    monkeypatch.delenv("SESSION_SECRET")
    response = client.get("/api/admin/orders", headers=_auth(token))
    assert response.status_code == 500
    assert response.json() == {"detail": "SESSION_SECRET is not configured"}


def test_list_orders_bar_scoped_newest_first_with_items_and_totals(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_one, token_one = _signup(client)
    bar_two, token_two = _signup(
        client, email="other@example.com", bar_name="Other Bar", slug="other-bar"
    )

    _insert_order(
        db,
        "order-a",
        bar_one,
        status="served",
        total_cents=2400,
        guest_name="Ada",
        note="no ice",
        created_at="2026-12-21T15:04:05Z",
        updated_at="2026-12-21T15:20:00Z",
    )
    _insert_drink(db, "drink-negroni", bar_one, "Negroni")
    _insert_item(
        db,
        "item-a",
        "order-a",
        drink_id="drink-negroni",
        drink_name="Negroni",
        unit_price_cents=1200,
        quantity=2,
        note="extra orange",
    )
    _insert_order(
        db, "order-b", bar_one, created_at="2026-12-21T15:04:05Z", total_cents=1200
    )
    _insert_order(
        db, "order-c", bar_one, created_at="2026-12-21T16:00:00Z", total_cents=1100
    )
    _insert_item(db, "item-c", "order-c", drink_name="Margarita", unit_price_cents=1100)
    _insert_order(db, "order-other", bar_two, created_at="2026-12-21T17:00:00Z")

    response = client.get("/api/admin/orders", headers=_auth(token_one))
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert [o["id"] for o in body["orders"]] == ["order-c", "order-b", "order-a"]

    order_a = body["orders"][2]
    assert set(order_a) == {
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
        "payment_action",
        "note",
        "created_at",
        "updated_at",
        "items",
    }
    assert "guest_token" not in order_a
    assert order_a["guest_name"] == "Ada"
    assert order_a["status"] == "served"
    assert order_a["payment_status"] == "not_required"
    assert order_a["total_cents"] == 2400
    assert order_a["note"] == "no ice"
    assert order_a["created_at"] == "2026-12-21T15:04:05Z"
    assert order_a["updated_at"] == "2026-12-21T15:20:00Z"
    assert order_a["items"] == [
        {
            "id": "item-a",
            "drink_id": "drink-negroni",
            "drink_name": "Negroni",
            "unit_price_cents": 1200,
            "quantity": 2,
            "note": "extra orange",
        }
    ]

    response_two = client.get("/api/admin/orders", headers=_auth(token_two))
    assert response_two.status_code == 200
    body_two = response_two.json()
    assert body_two["total"] == 1
    assert [o["id"] for o in body_two["orders"]] == ["order-other"]


def test_list_orders_includes_latest_payment_action(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_id, token = _signup(client)
    for order_id, status, payment_status, minute in (
        ("order-comp", "served", "comped", 1),
        ("order-void", "cancelled", "void", 2),
        ("order-empty", "served", "comped", 3),
        ("order-none", "served", "not_required", 4),
        ("order-multi", "cancelled", "void", 5),
    ):
        _insert_order(
            db, order_id, bar_id, status=status, payment_status=payment_status,
            created_at=f"2026-12-21T00:{minute:02d}:00Z",
        )
    for event_id, order_id, action, role, reason, created_at in (
        ("event-comp", "order-comp", "comp", "bartender", "Spilled drink",
         "2026-12-21T00:10:00Z"),
        ("event-void", "order-void", "void", "server", "Guest left",
         "2026-12-21T00:11:00Z"),
        ("event-empty", "order-empty", "comp", "admin", "", "2026-12-21T00:12:00Z"),
        ("event-multi-newer", "order-multi", "void", "server", "Newer reason",
         "2026-12-21T00:14:00Z"),
        ("event-multi-older", "order-multi", "comp", "bartender", "Older reason",
         "2026-12-21T00:13:00Z"),
    ):
        _insert_payment_action(
            db, event_id, bar_id, order_id, action=action, actor_role=role,
            reason=reason, created_at=created_at,
        )

    response = client.get("/api/admin/orders", headers=_auth(token))
    assert response.status_code == 200, response.text
    by_id = {order["id"]: order for order in response.json()["orders"]}
    expected = {
        "order-comp": {"action": "comp", "reason": "Spilled drink",
                       "actor_role": "bartender", "created_at": "2026-12-21T00:10:00Z"},
        "order-void": {"action": "void", "reason": "Guest left",
                       "actor_role": "server", "created_at": "2026-12-21T00:11:00Z"},
        "order-empty": {"action": "comp", "reason": "", "actor_role": "admin",
                        "created_at": "2026-12-21T00:12:00Z"},
        "order-none": None,
        "order-multi": {"action": "void", "reason": "Newer reason",
                        "actor_role": "server", "created_at": "2026-12-21T00:14:00Z"},
    }
    for order_id, action in expected.items():
        assert by_id[order_id]["payment_action"] == action
    assert set(by_id["order-comp"]["payment_action"]) == {
        "action", "reason", "actor_role", "created_at",
    }


def test_list_orders_payment_action_is_bar_scoped(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_a, token_a = _signup(client)
    bar_b, token_b = _signup(
        client, email="other@example.com", bar_name="Other Bar", slug="other-bar"
    )
    _insert_order(db, "order-a", bar_a)
    _insert_order(db, "order-b", bar_b)
    _insert_payment_action(
        db, "event-a-on-b", bar_a, "order-b",
        action="comp", actor_role="bartender", reason="Cross-bar leak",
    )

    response_b = client.get("/api/admin/orders", headers=_auth(token_b))
    assert response_b.status_code == 200, response_b.text
    orders_b = response_b.json()["orders"]
    assert [order["id"] for order in orders_b] == ["order-b"]
    assert orders_b[0]["payment_action"] is None

    response_a = client.get("/api/admin/orders", headers=_auth(token_a))
    assert response_a.status_code == 200, response_a.text
    orders_a = response_a.json()["orders"]
    assert [order["id"] for order in orders_a] == ["order-a"]
    assert orders_a[0]["payment_action"] is None


def test_list_orders_filters_by_status_and_date_range(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_id, token = _signup(client)
    _insert_order(db, "o-start", bar_id, created_at="2026-12-01T00:00:00Z", status="pending")
    _insert_order(db, "o-mid", bar_id, created_at="2026-12-01T12:00:00Z", status="served")
    _insert_order(db, "o-end", bar_id, created_at="2026-12-01T23:59:59Z", status="served")
    _insert_order(db, "o-next", bar_id, created_at="2026-12-02T00:00:00Z", status="served")

    def ids(query: str) -> list[str]:
        response = client.get(f"/api/admin/orders{query}", headers=_auth(token))
        assert response.status_code == 200, response.text
        return [o["id"] for o in response.json()["orders"]]

    assert ids("?status=served") == ["o-next", "o-end", "o-mid"]
    assert ids("?start=2026-12-01&end=2026-12-01") == ["o-end", "o-mid", "o-start"]
    assert ids("?start=2026-12-01") == ["o-next", "o-end", "o-mid", "o-start"]
    assert ids("?end=2026-12-01") == ["o-end", "o-mid", "o-start"]
    assert (
        ids("?start=2026-12-01T12:00:00Z&end=2026-12-01T23:59:59Z")
        == ["o-end", "o-mid"]
    )
    assert ids("?status=served&start=2026-12-01&end=2026-12-01") == ["o-end", "o-mid"]
    assert ids("?status=cancelled") == []
    empty = client.get("/api/admin/orders?status=cancelled", headers=_auth(token)).json()
    assert empty == {"orders": [], "total": 0, "limit": 20, "offset": 0}

    for query in (
        "?status=bogus",
        "?start=not-a-date",
        "?start=2026-13-01",
        "?end=2026-12-01T25:00:00Z",
        "?end=2026-12-01T00:00:00",
        "?start=2026-12-02&end=2026-12-01",
        "?start=2026-12-01T12:00:00Z&end=2026-12-01T11:59:59Z",
    ):
        response = client.get(f"/api/admin/orders{query}", headers=_auth(token))
        assert response.status_code == 422, query
        assert "detail" in response.json()


def test_list_orders_paginates_with_limit_offset_and_total(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_id, token = _signup(client)
    for i in range(5):
        _insert_order(
            db,
            f"order-{i}",
            bar_id,
            created_at=f"2026-12-21T0{i}:00:00Z",
        )

    pages = []
    for offset in (0, 2, 4):
        response = client.get(
            f"/api/admin/orders?limit=2&offset={offset}", headers=_auth(token)
        )
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 5
        assert body["limit"] == 2
        assert body["offset"] == offset
        pages.append([o["id"] for o in body["orders"]])
    assert pages == [["order-4", "order-3"], ["order-2", "order-1"], ["order-0"]]

    past_end = client.get("/api/admin/orders?offset=5", headers=_auth(token)).json()
    assert past_end["orders"] == []
    assert past_end["total"] == 5

    for query in (
        "?limit=0",
        "?limit=101",
        "?limit=abc",
        "?offset=-1",
        "?offset=9223372036854775808",
        "?offset=999999999999999999999999",
    ):
        response = client.get(f"/api/admin/orders{query}", headers=_auth(token))
        assert response.status_code == 422, query
        assert "detail" in response.json()


def test_list_orders_full_page_stays_within_d1_parameter_limit(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    bar_id, token = _signup(client)
    for i in range(100):
        order_id = f"order-{i:03d}"
        _insert_order(db, order_id, bar_id, created_at=f"2026-12-21T00:00:{i % 60:02d}Z")
        _insert_item(db, f"item-{i:03d}", order_id)

    original_fetch_all = db.fetch_all

    async def bounded_fetch_all(sql, params=()):
        assert len(params) <= 100, f"statement binds {len(params)} params (D1 max 100)"
        return await original_fetch_all(sql, params)

    monkeypatch.setattr(db, "fetch_all", bounded_fetch_all)
    response = client.get("/api/admin/orders?limit=100", headers=_auth(token))
    assert response.status_code == 200
    body = response.json()
    assert len(body["orders"]) == 100
    assert all(len(order["items"]) == 1 for order in body["orders"])


def test_list_orders_items_remain_consistent_if_new_order_arrives_between_queries(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    bar_id, token = _signup(client)
    _insert_order(db, "order-old", bar_id, created_at="2026-12-21T10:00:00Z")
    _insert_item(db, "item-old", "order-old")

    original_fetch_all = db.fetch_all
    calls = 0

    async def drifting_fetch_all(sql, params=()):
        nonlocal calls
        calls += 1
        result = await original_fetch_all(sql, params)
        if calls == 1:
            # A guest submits a newer order after the first query returns.
            await db.execute(
                "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
                "payment_status, total_cents, note, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "order-new",
                    bar_id,
                    "guest-secret",
                    "",
                    "pending",
                    "not_required",
                    1200,
                    "",
                    "2026-12-22T00:00:00Z",
                    "2026-12-22T00:00:00Z",
                ),
            )
            await db.execute(
                "INSERT INTO order_items (id, order_id, drink_id, drink_name, "
                "unit_price_cents, quantity, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("item-new", "order-new", None, "Negroni", 1200, 1, ""),
            )
        return result

    monkeypatch.setattr(db, "fetch_all", drifting_fetch_all)
    response = client.get("/api/admin/orders", headers=_auth(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert [o["id"] for o in body["orders"]] == ["order-old"]
    assert body["orders"][0]["items"] == [
        {
            "id": "item-old",
            "drink_id": None,
            "drink_name": "Negroni",
            "unit_price_cents": 1200,
            "quantity": 1,
            "note": "",
        }
    ]


def test_list_orders_empty_bar_returns_empty_list(
    client: TestClient, db: LocalDatabase
) -> None:
    _, token = _signup(client)
    response = client.get("/api/admin/orders", headers=_auth(token))
    assert response.status_code == 200
    assert response.json() == {"orders": [], "total": 0, "limit": 20, "offset": 0}


def test_list_orders_same_second_ties_use_reverse_insertion_order(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_id, token = _signup(client)
    timestamp = "2026-12-21T15:04:05Z"
    _insert_order(db, "order-z", bar_id, created_at=timestamp)
    _insert_item(db, "item-z1", "order-z", drink_name="Negroni")
    _insert_item(db, "item-z2", "order-z", drink_name="Margarita")
    _insert_order(db, "order-a", bar_id, created_at=timestamp)
    _insert_item(db, "item-a1", "order-a", drink_name="Old Fashioned")

    response = client.get("/api/admin/orders", headers=_auth(token))
    assert response.status_code == 200
    body = response.json()
    assert [o["id"] for o in body["orders"]] == ["order-a", "order-z"]
    assert "order_seq" not in body["orders"][0]
    assert set(body["orders"][0]) == {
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
        "payment_action",
        "note",
        "created_at",
        "updated_at",
        "items",
    }
    assert [item["id"] for item in body["orders"][0]["items"]] == ["item-a1"]
    assert [item["id"] for item in body["orders"][1]["items"]] == ["item-z1", "item-z2"]

    first = client.get("/api/admin/orders?limit=1&offset=0", headers=_auth(token))
    second = client.get("/api/admin/orders?limit=1&offset=1", headers=_auth(token))
    assert [o["id"] for o in first.json()["orders"]] == ["order-a"]
    assert [o["id"] for o in second.json()["orders"]] == ["order-z"]


def test_list_orders_filters_by_table_and_walkup(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_id, token = _signup(client)
    _insert_table(db, "table-a", bar_id, "1")
    _insert_table(db, "table-b", bar_id, "2")
    _insert_order(
        db,
        "order-a-served",
        bar_id,
        status="served",
        table_id="table-a",
        created_at="2026-12-21T10:00:00Z",
    )
    _insert_order(
        db,
        "order-a-pending",
        bar_id,
        status="pending",
        table_id="table-a",
        created_at="2026-12-21T11:00:00Z",
    )
    _insert_order(
        db,
        "order-b",
        bar_id,
        status="served",
        table_id="table-b",
        created_at="2026-12-21T12:00:00Z",
    )
    _insert_order(
        db,
        "order-walkup-1",
        bar_id,
        status="pending",
        created_at="2026-12-21T13:00:00Z",
    )
    _insert_order(
        db,
        "order-walkup-2",
        bar_id,
        status="served",
        created_at="2026-12-21T14:00:00Z",
    )

    def body(query: str) -> dict:
        response = client.get(f"/api/admin/orders{query}", headers=_auth(token))
        assert response.status_code == 200, response.text
        return response.json()

    table_a = body("?table_id=table-a")
    assert table_a["total"] == 2
    assert [o["id"] for o in table_a["orders"]] == ["order-a-pending", "order-a-served"]
    assert all(o["table_id"] == "table-a" for o in table_a["orders"])
    assert all(o["table_label"] == "1" for o in table_a["orders"])

    for alias in ("walkup", "unassigned"):
        tableless = body(f"?table_id={alias}")
        assert tableless["total"] == 2, alias
        assert [o["id"] for o in tableless["orders"]] == [
            "order-walkup-2",
            "order-walkup-1",
        ], alias
        assert all(o["table_id"] is None for o in tableless["orders"]), alias

    combined = body("?table_id=table-a&status=served")
    assert combined["total"] == 1
    assert [o["id"] for o in combined["orders"]] == ["order-a-served"]

    dated = body("?table_id=table-a&start=2026-12-21&end=2026-12-21")
    assert dated["total"] == 2
    dated_one_day = body("?table_id=table-a&start=2026-12-21T10:30:00Z")
    assert [o["id"] for o in dated_one_day["orders"]] == ["order-a-pending"]

    page_one = body("?table_id=table-a&limit=1&offset=0")
    assert page_one["total"] == 2
    assert [o["id"] for o in page_one["orders"]] == ["order-a-pending"]
    page_two = body("?table_id=table-a&limit=1&offset=1")
    assert page_two["total"] == 2
    assert [o["id"] for o in page_two["orders"]] == ["order-a-served"]

    for unknown in ("?table_id=missing", "?table_id=", "?table_id=table-c"):
        empty = body(unknown)
        assert empty["orders"] == [], unknown
        assert empty["total"] == 0, unknown


def test_list_orders_table_filter_is_bar_scoped(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_a, token_a = _signup(client)
    bar_b, token_b = _signup(
        client, email="other@example.com", bar_name="Other Bar", slug="other-bar"
    )
    _insert_table(db, "table-a", bar_a, "1")
    _insert_table(db, "table-b", bar_b, "1")
    _insert_order(db, "order-a", bar_a, table_id="table-a")
    _insert_order(db, "order-b", bar_b, table_id="table-b")

    cross = client.get("/api/admin/orders?table_id=table-a", headers=_auth(token_b))
    assert cross.status_code == 200
    assert cross.json() == {"orders": [], "total": 0, "limit": 20, "offset": 0}

    own_a = client.get("/api/admin/orders?table_id=table-a", headers=_auth(token_a))
    assert own_a.status_code == 200
    assert [o["id"] for o in own_a.json()["orders"]] == ["order-a"]
    assert own_a.json()["total"] == 1

    own_b = client.get("/api/admin/orders?table_id=table-b", headers=_auth(token_b))
    assert own_b.status_code == 200
    assert [o["id"] for o in own_b.json()["orders"]] == ["order-b"]
    assert own_b.json()["total"] == 1


def test_list_orders_rejects_overlong_table_id(
    client: TestClient, db: LocalDatabase
) -> None:
    _, token = _signup(client)
    response = client.get(f"/api/admin/orders?table_id={'x' * 101}", headers=_auth(token))
    assert response.status_code == 422
    assert "detail" in response.json()


def test_list_orders_includes_table_metadata(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_id, token = _signup(client)
    _insert_drink(db, "drink-negroni", bar_id, "Negroni")
    asyncio.run(
        db.execute(
            "INSERT INTO tables (id, bar_id, label, qr_token, is_active, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            (
                "table-1",
                bar_id,
                "4",
                "qr-admin-table",
                "2026-12-21T00:00:00Z",
                "2026-12-21T00:00:00Z",
            ),
        )
    )
    created = client.post(
        "/api/bars/_tables/qr-admin-table/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-negroni", "quantity": 1}],
        },
    )
    assert created.status_code == 201
    response = client.get("/api/admin/orders", headers=_auth(token))
    assert response.status_code == 200
    orders = response.json()["orders"]
    assert [order["id"] for order in orders] == [created.json()["id"]]
    assert orders[0]["table_id"] == "table-1"
    assert orders[0]["table_label"] == "4"


def test_list_orders_searches_guest_name_case_insensitive_substring(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_id, token = _signup(client)
    bar_other, _ = _signup(
        client, email="other@example.com", bar_name="Other Bar", slug="other-bar"
    )
    _insert_order(db, "o-ada-lovelace", bar_id, guest_name="Ada Lovelace")
    _insert_order(db, "o-ada", bar_id, guest_name="ada")
    _insert_order(db, "o-percent", bar_id, guest_name="Grace % Hopper")
    _insert_order(db, "o-underscore", bar_id, guest_name="under_score")
    _insert_order(db, "o-bob", bar_id, guest_name="Bob")
    _insert_order(db, "o-empty", bar_id, guest_name="")
    _insert_order(db, "o-other-bar", bar_other, guest_name="Ada Other")

    def body(query: str) -> dict:
        response = client.get(f"/api/admin/orders{query}", headers=_auth(token))
        assert response.status_code == 200, response.text
        return response.json()

    ada = body("?guest_name=ada")
    assert ada["total"] == 2
    assert sorted(o["id"] for o in ada["orders"]) == ["o-ada", "o-ada-lovelace"]

    trimmed = body("?guest_name=%20ADA%20")
    assert trimmed["total"] == 2
    assert sorted(o["id"] for o in trimmed["orders"]) == ["o-ada", "o-ada-lovelace"]

    for blank in ("?guest_name=", "?guest_name=%20%20%20", "?guest_name"):
        result = body(blank)
        assert result["total"] == 6, blank
        assert len(result["orders"]) == 6, blank

    percent = body("?guest_name=%25")
    assert [o["id"] for o in percent["orders"]] == ["o-percent"]
    assert percent["total"] == 1

    underscore = body("?guest_name=_")
    assert [o["id"] for o in underscore["orders"]] == ["o-underscore"]
    assert underscore["total"] == 1

    no_match = body("?guest_name=nobody")
    assert no_match["orders"] == []
    assert no_match["total"] == 0

    overlong = client.get(f"/api/admin/orders?guest_name={'x' * 101}", headers=_auth(token))
    assert overlong.status_code == 422
    assert "detail" in overlong.json()


def test_list_orders_guest_name_search_uses_sqlite_lower_folding(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_id, token = _signup(client)
    _insert_order(db, "o-elodie", bar_id, guest_name="Élodie")

    response = client.get(
        "/api/admin/orders", params={"guest_name": "Élodie"}, headers=_auth(token)
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["total"] == 1
    assert [o["id"] for o in data["orders"]] == ["o-elodie"]


def test_list_orders_guest_name_search_combines_with_filters_and_pagination(
    client: TestClient, db: LocalDatabase
) -> None:
    bar_a, token_a = _signup(client)
    bar_b, token_b = _signup(
        client, email="other@example.com", bar_name="Other Bar", slug="other-bar"
    )
    _insert_table(db, "table-a", bar_a, "1")
    _insert_table(db, "table-b", bar_a, "2")
    _insert_order(
        db,
        "order-ada-one",
        bar_a,
        guest_name="Ada One",
        status="served",
        table_id="table-a",
        created_at="2026-12-01T10:00:00Z",
    )
    _insert_order(
        db,
        "order-ada-two",
        bar_a,
        guest_name="Ada Two",
        status="pending",
        table_id="table-a",
        created_at="2026-12-01T11:00:00Z",
    )
    _insert_order(
        db,
        "order-ada-three",
        bar_a,
        guest_name="Ada Three",
        status="served",
        table_id="table-b",
        created_at="2026-12-02T12:00:00Z",
    )
    _insert_order(
        db,
        "order-ada-four",
        bar_a,
        guest_name="Bob Ada",
        status="served",
        table_id="table-a",
        created_at="2026-12-02T13:00:00Z",
    )
    _insert_order(
        db,
        "order-ada-other",
        bar_b,
        guest_name="Ada Other",
        status="served",
        created_at="2026-12-02T14:00:00Z",
    )

    def body(query: str, token: str = token_a) -> dict:
        response = client.get(f"/api/admin/orders{query}", headers=_auth(token))
        assert response.status_code == 200, response.text
        return response.json()

    all_ada = body("?guest_name=ada")
    assert all_ada["total"] == 4
    assert [o["id"] for o in all_ada["orders"]] == [
        "order-ada-four",
        "order-ada-three",
        "order-ada-two",
        "order-ada-one",
    ]

    other_bar = body("?guest_name=ada", token_b)
    assert other_bar["total"] == 1
    assert [o["id"] for o in other_bar["orders"]] == ["order-ada-other"]

    served = body("?guest_name=ada&status=served")
    assert served["total"] == 3
    assert [o["id"] for o in served["orders"]] == [
        "order-ada-four",
        "order-ada-three",
        "order-ada-one",
    ]

    table_a = body("?guest_name=ada&table_id=table-a")
    assert table_a["total"] == 3
    assert [o["id"] for o in table_a["orders"]] == [
        "order-ada-four",
        "order-ada-two",
        "order-ada-one",
    ]

    combined = body(
        "?guest_name=ada&status=served&table_id=table-a"
        "&start=2026-12-02&end=2026-12-02"
    )
    assert combined["total"] == 1
    assert [o["id"] for o in combined["orders"]] == ["order-ada-four"]

    page_one = body("?guest_name=ada&limit=2&offset=0")
    assert page_one["total"] == 4
    assert page_one["limit"] == 2
    assert page_one["offset"] == 0
    assert [o["id"] for o in page_one["orders"]] == ["order-ada-four", "order-ada-three"]

    page_two = body("?guest_name=ada&limit=2&offset=2")
    assert page_two["total"] == 4
    assert [o["id"] for o in page_two["orders"]] == ["order-ada-two", "order-ada-one"]

    walkup = body("?guest_name=ada&table_id=walkup")
    assert walkup["orders"] == []
    assert walkup["total"] == 0
