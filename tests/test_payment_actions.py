from __future__ import annotations

import asyncio
import json
import re

import pytest
from fastapi.testclient import TestClient

from auth import SESSION_COOKIE, hash_shift_code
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
PAYMENT_EVENT_KEYS = {
    "id",
    "bar_id",
    "order_id",
    "action",
    "from_status",
    "to_status",
    "actor_role",
    "reason",
    "created_at",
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
    payments_enabled: int = 1,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, name, "Cocktails at home", "USD", payments_enabled, NOW, NOW),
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
    payment_status: str = "unpaid",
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
    drink_name: str = "Negroni",
    unit_price_cents: int = 1200,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO order_items (id, order_id, drink_id, drink_name, unit_price_cents, "
            "quantity, note) VALUES (?, ?, NULL, ?, ?, 1, '')",
            (item_id, order_id, drink_name, unit_price_cents),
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


def _assert_single_payment_event(
    db: LocalDatabase,
    *,
    bar_id: str,
    order_id: str,
    action: str,
    to_status: str,
    actor_role: str,
    reason: str,
    created_at: str,
) -> None:
    events = asyncio.run(db.fetch_all("SELECT * FROM payment_action_events"))
    assert len(events) == 1
    event = events[0]
    assert set(event) == PAYMENT_EVENT_KEYS
    assert UUID4_HEX.match(event["id"])
    assert event["bar_id"] == bar_id
    assert event["order_id"] == order_id
    assert event["action"] == action
    assert event["from_status"] == "unpaid"
    assert event["to_status"] == to_status
    assert event["actor_role"] == actor_role
    assert event["reason"] == reason
    assert event["created_at"] == created_at


def _post_json_ascii(client: TestClient, path: str, body: dict):
    """Send JSON with ``\\uXXXX`` escapes (httpx's json= uses ensure_ascii=False)."""
    return client.post(
        path,
        content=json.dumps(body).encode("ascii"),
        headers={"Content-Type": "application/json"},
    )


def test_comp_and_void_from_unpaid_update_order_and_append_audit_event(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0001", "bartender")
    _insert_order(
        db,
        "order-comp",
        "bar-1",
        status="accepted",
        guest_name="Alex",
        guest_token="guest-secret-token",
        created_at="2026-12-21T00:00:01Z",
        total_cents=2400,
        note="No ice",
        payment_status="unpaid",
    )
    _insert_item(db, "item-comp", "order-comp")
    _insert_event(db, "event-comp", "order-comp", "accepted", "bartender")
    client = _staff_client(db, "BAR1-CODE-0001")

    response = client.post(
        "/api/staff/orders/order-comp/payment",
        json={"action": "comp", "reason": "  spilled drink  "},
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == ORDER_KEYS
    assert body["id"] == "order-comp"
    assert body["payment_status"] == "comped"
    assert body["status"] == "accepted"
    assert body["guest_name"] == "Alex"
    assert body["total_cents"] == 2400
    assert body["note"] == "No ice"
    assert body["created_at"] == "2026-12-21T00:00:01Z"
    assert TIMESTAMP_Z.match(body["updated_at"])
    assert body["updated_at"] != "2026-12-21T00:00:01Z"
    assert [item["id"] for item in body["items"]] == ["item-comp"]
    assert "guest_token" not in response.text
    assert "bar_id" not in response.text

    order = asyncio.run(
        db.fetch_one("SELECT * FROM orders WHERE id = 'order-comp'")
    )
    assert order is not None
    assert order["payment_status"] == "comped"
    assert order["status"] == "accepted"
    assert order["total_cents"] == 2400
    assert order["note"] == "No ice"
    assert order["guest_name"] == "Alex"
    assert order["guest_token"] == "guest-secret-token"
    assert order["created_at"] == "2026-12-21T00:00:01Z"
    assert order["updated_at"] == body["updated_at"]
    _assert_single_payment_event(
        db,
        bar_id="bar-1",
        order_id="order-comp",
        action="comp",
        to_status="comped",
        actor_role="bartender",
        reason="spilled drink",
        created_at=body["updated_at"],
    )
    events = asyncio.run(
        db.fetch_all("SELECT status FROM order_events WHERE order_id = 'order-comp'")
    )
    assert [event["status"] for event in events] == ["accepted"]

    guest = _client(db)
    status_history = guest.get(
        "/api/bars/my-bar/orders/order-comp", params={"guest_token": "guest-secret-token"}
    ).json()["status_history"]
    assert [entry["status"] for entry in status_history] == ["accepted"]

    _insert_order(db, "order-void", "bar-1", status="pending", payment_status="unpaid")
    voided = client.post(
        "/api/staff/orders/order-void/payment", json={"action": "void"}
    )
    assert voided.status_code == 200
    assert voided.json()["payment_status"] == "void"
    rows = asyncio.run(
        db.fetch_all("SELECT * FROM payment_action_events ORDER BY created_at ASC, rowid ASC")
    )
    assert len(rows) == 2
    assert rows[1]["order_id"] == "order-void"
    assert rows[1]["action"] == "void"
    assert rows[1]["from_status"] == "unpaid"
    assert rows[1]["to_status"] == "void"
    assert rows[1]["actor_role"] == "bartender"
    assert rows[1]["reason"] == ""
    assert rows[1]["created_at"] == voided.json()["updated_at"]


def test_comp_updates_existing_payment_ledger_and_events(db: LocalDatabase) -> None:
    from payments import create_payment

    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-PAY")
    _insert_order(db, "order-ledger", "bar-1", payment_status="unpaid", total_cents=1200)
    payment = asyncio.run(
        create_payment(db, "bar-1", "order-ledger", idempotency_key="key-ledger", now=NOW)
    )
    client = _staff_client(db, "BAR1-CODE-PAY")
    response = client.post(
        "/api/staff/orders/order-ledger/payment", json={"action": "comp"}
    )
    assert response.status_code == 200
    assert response.json()["payment_status"] == "comped"
    ledger = asyncio.run(
        db.fetch_one("SELECT status FROM payments WHERE id = ?", (payment["id"],))
    )
    assert ledger["status"] == "comped"
    order_row = asyncio.run(
        db.fetch_one("SELECT payment_status FROM orders WHERE id = 'order-ledger'")
    )
    assert order_row["payment_status"] == "comped"
    statuses = [
        row["status"]
        for row in asyncio.run(
            db.fetch_all(
                "SELECT status FROM payment_events WHERE payment_id = ? ORDER BY rowid",
                (payment["id"],),
            )
        )
    ]
    assert statuses == ["unpaid", "comped"]


def test_staff_roles_and_admin_can_comp_or_void(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-BARTENDER", "bartender")
    _insert_shift_code(db, "bar-1", "BAR1-SERVER", "server")
    bartender = _staff_client(db, "BAR1-BARTENDER")
    server = _staff_client(db, "BAR1-SERVER")

    for role, client, action, to_status in (
        ("bartender", bartender, "comp", "comped"),
        ("server", server, "void", "void"),
    ):
        order_id = f"order-{role}"
        _insert_order(db, order_id, "bar-1", payment_status="unpaid")
        response = client.post(
            f"/api/staff/orders/{order_id}/payment", json={"action": action}
        )
        assert response.status_code == 200
        assert response.json()["payment_status"] == to_status
        event = asyncio.run(
            db.fetch_one(
                "SELECT action, actor_role, to_status FROM payment_action_events "
                "WHERE order_id = ?",
                (order_id,),
            )
        )
        assert event is not None
        assert event["action"] == action
        assert event["actor_role"] == role
        assert event["to_status"] == to_status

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
    _insert_order(db, "order-admin", admin_bar_id, payment_status="unpaid")
    response = admin.post(
        "/api/staff/orders/order-admin/payment",
        json={"action": "comp", "reason": "host comp"},
    )
    assert response.status_code == 200
    assert response.json()["payment_status"] == "comped"
    event = asyncio.run(
        db.fetch_one(
            "SELECT * FROM payment_action_events WHERE order_id = 'order-admin'"
        )
    )
    assert event is not None
    assert event["bar_id"] == admin_bar_id
    assert event["action"] == "comp"
    assert event["actor_role"] == "admin"
    assert event["reason"] == "host comp"


def test_invalid_payment_transitions_return_409_without_writes(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0003")
    client = _staff_client(db, "BAR1-CODE-0003")

    created_at = "2026-01-01T00:00:00Z"
    order_ids: list[str] = []
    for index, status in enumerate(("not_required", "paid", "comped", "void")):
        for action in ("comp", "void"):
            order_id = f"order-{index}-{action}"
            order_ids.append(order_id)
            _insert_order(
                db,
                order_id,
                "bar-1",
                payment_status=status,
                created_at=created_at,
                updated_at=created_at,
            )
            _insert_event(db, f"event-{index}-{action}", order_id, "pending")
            response = client.post(
                f"/api/staff/orders/{order_id}/payment", json={"action": action}
            )
            assert response.status_code == 409
            assert response.json() == {"detail": "Invalid payment transition"}
            order = asyncio.run(
                db.fetch_one(
                    "SELECT payment_status, updated_at FROM orders WHERE id = ?",
                    (order_id,),
                )
            )
            assert order is not None
            assert order["payment_status"] == status
            assert order["updated_at"] == created_at
    assert asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events"))["n"] == 0
    assert (
        asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM order_events"))["n"]
        == len(order_ids)
    )


def test_unknown_or_cross_bar_order_returns_404(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0004")
    _insert_order(
        db,
        "order-other",
        "bar-2",
        payment_status="unpaid",
        created_at="2026-01-01T00:00:00Z",
    )
    client = _staff_client(db, "BAR1-CODE-0004")

    for order_id in ("order-other", "missing-order"):
        response = client.post(
            f"/api/staff/orders/{order_id}/payment", json={"action": "comp"}
        )
        assert response.status_code == 404
        assert response.json() == {"detail": "Order not found"}

    order = asyncio.run(
        db.fetch_one(
            "SELECT payment_status, updated_at FROM orders WHERE id = 'order-other'"
        )
    )
    assert order is not None
    assert order["payment_status"] == "unpaid"
    assert order["updated_at"] == "2026-01-01T00:00:00Z"
    assert asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events"))["n"] == 0


def test_payment_action_validates_body_and_rejects_non_utf8(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0005")
    _insert_order(
        db,
        "order-1",
        "bar-1",
        payment_status="unpaid",
        created_at="2026-01-01T00:00:00Z",
    )
    anonymous = _client(db)
    response = anonymous.post(
        "/api/staff/orders/order-1/payment", json={"action": "comp"}
    )
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}

    client = _staff_client(db, "BAR1-CODE-0005")
    for payload in (
        {},
        {"action": "refund"},
        {"action": "comp", "reason": "x" * 201},
        {"action": "comp", "reason": 123},
    ):
        response = client.post("/api/staff/orders/order-1/payment", json=payload)
        assert response.status_code == 422

    non_utf8 = _post_json_ascii(
        client, "/api/staff/orders/order-1/payment", {"action": "comp", "reason": "\ud800"}
    )
    assert non_utf8.status_code == 422
    assert non_utf8.json() == {"detail": "Invalid UTF-8 string"}

    order = asyncio.run(
        db.fetch_one(
            "SELECT payment_status, updated_at FROM orders WHERE id = 'order-1'"
        )
    )
    assert order is not None
    assert order["payment_status"] == "unpaid"
    assert order["updated_at"] == "2026-01-01T00:00:00Z"
    assert asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events"))["n"] == 0


class _RacingDb:
    """Run a callback once, after the endpoint reads an order's payment status."""

    def __init__(self, inner: LocalDatabase, on_order_read) -> None:
        self._inner = inner
        self._on_order_read = on_order_read
        self._raced: set[str] = set()

    async def fetch_one(self, sql: str, params=()):
        row = await self._inner.fetch_one(sql, params)
        if sql.startswith("SELECT id, bar_id, payment_status FROM orders"):
            order_id = params[0]
            if order_id not in self._raced:
                self._raced.add(order_id)
                await self._on_order_read(self._inner, order_id)
        return row

    async def fetch_all(self, sql: str, params=()):
        return await self._inner.fetch_all(sql, params)

    async def execute(self, sql: str, params=()) -> int:
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements) -> None:
        await self._inner.execute_many(statements)

    async def batch(self, statements) -> None:
        await self._inner.batch(statements)


class _FailingAuditDb:
    """Fail any batch containing a payment_action_events insert to test transactional rollback."""

    def __init__(self, inner: LocalDatabase) -> None:
        self._inner = inner

    async def fetch_one(self, sql: str, params=()):
        return await self._inner.fetch_one(sql, params)

    async def fetch_all(self, sql: str, params=()):
        return await self._inner.fetch_all(sql, params)

    async def execute(self, sql: str, params=()) -> int:
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements) -> None:
        await self._inner.execute_many(statements)

    async def batch(self, statements) -> None:
        items = list(statements)
        if any("INSERT INTO payment_action_events" in sql for sql, _ in items):
            await self._inner.execute_many(
                [*items, ("INSERT INTO payment_action_events (id) VALUES (?)", ("bad",))]
            )
            raise AssertionError("failing batch did not raise")
        await self._inner.batch(items)


def test_payment_action_rolls_back_order_when_audit_insert_fails(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0007")
    _insert_order(db, "order-audit-fail", "bar-1", payment_status="unpaid")
    client = _client(_FailingAuditDb(db))
    login = client.post("/api/staff/session", json={"code": "BAR1-CODE-0007"})
    assert login.status_code == 200

    response = client.post(
        "/api/staff/orders/order-audit-fail/payment", json={"action": "comp"}
    )
    assert response.status_code == 500

    order = asyncio.run(
        db.fetch_one(
            "SELECT payment_status FROM orders WHERE id = 'order-audit-fail'"
        )
    )
    assert order is not None and order["payment_status"] == "unpaid"
    assert asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events"))["n"] == 0


def test_payment_action_does_not_duplicate_audit_row_on_same_action_race(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    import payments

    fixed = "2026-12-21T00:00:00Z"
    monkeypatch.setattr(payments, "utc_now", lambda: fixed)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0008")
    _insert_order(db, "order-same-action", "bar-1", payment_status="unpaid")

    async def rival_comp(inner: LocalDatabase, order_id: str) -> None:
        await inner.execute(
            "UPDATE orders SET payment_status = 'comped', updated_at = ? WHERE id = ?",
            (fixed, order_id),
        )
        await inner.execute(
            "INSERT INTO payment_action_events (id, bar_id, order_id, action, from_status, "
            "to_status, actor_role, reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "payment-winner",
                "bar-1",
                order_id,
                "comp",
                "unpaid",
                "comped",
                "bartender",
                "",
                fixed,
            ),
        )

    client = _client(_RacingDb(db, rival_comp))
    login = client.post("/api/staff/session", json={"code": "BAR1-CODE-0008"})
    assert login.status_code == 200

    response = client.post(
        "/api/staff/orders/order-same-action/payment", json={"action": "comp"}
    )
    assert response.status_code == 409
    events = asyncio.run(db.fetch_all("SELECT id FROM payment_action_events"))
    assert [event["id"] for event in events] == ["payment-winner"]
    reviews = asyncio.run(db.fetch_all("SELECT id FROM payment_review_events"))
    assert reviews == []


def test_payment_action_does_not_overwrite_concurrent_payment_change(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0006")
    _insert_order(db, "order-race", "bar-1", payment_status="unpaid")
    _insert_order(db, "order-race-deleted", "bar-1", payment_status="unpaid")

    async def rival_payment(inner: LocalDatabase, order_id: str) -> None:
        await inner.execute(
            "UPDATE orders SET payment_status = 'void', updated_at = ? WHERE id = ?",
            ("2026-12-21T00:00:05Z", order_id),
        )
        await inner.execute(
            "INSERT INTO payment_action_events (id, bar_id, order_id, action, from_status, "
            "to_status, actor_role, reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "payment-race",
                "bar-1",
                order_id,
                "void",
                "unpaid",
                "void",
                "bartender",
                "",
                "2026-12-21T00:00:05Z",
            ),
        )

    async def rival_delete(inner: LocalDatabase, order_id: str) -> None:
        await inner.execute("DELETE FROM orders WHERE id = ?", (order_id,))

    async def on_read(inner: LocalDatabase, order_id: str) -> None:
        if order_id == "order-race":
            await rival_payment(inner, order_id)
        else:
            await rival_delete(inner, order_id)

    racing_db = _RacingDb(db, on_read)
    client = _client(racing_db)
    login = client.post("/api/staff/session", json={"code": "BAR1-CODE-0006"})
    assert login.status_code == 200

    response = client.post(
        "/api/staff/orders/order-race/payment", json={"action": "comp"}
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Invalid payment transition"}
    order = asyncio.run(
        db.fetch_one(
            "SELECT payment_status, updated_at FROM orders WHERE id = 'order-race'"
        )
    )
    assert order is not None
    assert order["payment_status"] == "void"
    assert order["updated_at"] == "2026-12-21T00:00:05Z"
    events = asyncio.run(db.fetch_all("SELECT id FROM payment_action_events"))
    assert [event["id"] for event in events] == ["payment-race"]

    missing = client.post(
        "/api/staff/orders/order-race-deleted/payment", json={"action": "comp"}
    )
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Order not found"}
    assert asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events"))["n"] == 1


def test_payment_action_reconciles_ledger_created_after_order_read(
    db: LocalDatabase,
) -> None:
    from payments import create_payment

    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_shift_code(db, "bar-1", "BAR1-CODE-RACE-LEDGER")
    _insert_order(db, "order-race-ledger", "bar-1", payment_status="unpaid", total_cents=900)

    async def rival_create(inner: LocalDatabase, order_id: str) -> None:
        await create_payment(
            inner,
            "bar-1",
            order_id,
            idempotency_key="rival-key",
            now="2026-12-21T00:00:01Z",
        )

    class _ToggleRacingDb(_RacingDb):
        def __init__(self, inner, order_id):
            super().__init__(inner, lambda _db, _oid: None)
            self._target_order = order_id

        async def fetch_one(self, sql: str, params=()):
            row = await self._inner.fetch_one(sql, params)
            if (
                sql.startswith("SELECT id, bar_id, payment_status FROM orders")
                and params[0] == self._target_order
            ):
                await rival_create(self._inner, self._target_order)
                self._target_order = ""
            return row

    client = _client(_ToggleRacingDb(db, "order-race-ledger"))
    login = client.post("/api/staff/session", json={"code": "BAR1-CODE-RACE-LEDGER"})
    assert login.status_code == 200
    response = client.post(
        "/api/staff/orders/order-race-ledger/payment", json={"action": "comp"}
    )
    assert response.status_code == 200
    assert response.json()["payment_status"] == "comped"
    ledger = asyncio.run(
        db.fetch_one(
            "SELECT id, status FROM payments WHERE order_id = ?", ("order-race-ledger",)
        )
    )
    assert ledger is not None and ledger["status"] == "comped"
    statuses = [
        row["status"]
        for row in asyncio.run(
            db.fetch_all(
                "SELECT status FROM payment_events WHERE payment_id = ? ORDER BY rowid",
                (ledger["id"],),
            )
        )
    ]
    assert statuses == ["unpaid", "comped"]


def test_payment_action_rejects_same_second_ledger_transition(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    import routes_staff
    from payments import create_payment, transition_payment

    fixed = "2026-12-21T00:00:00Z"
    monkeypatch.setattr(routes_staff, "utc_now", lambda: fixed)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_shift_code(db, "bar-1", "BAR1-CODE-RACE-TX")
    _insert_order(db, "order-race-tx", "bar-1", payment_status="unpaid", total_cents=800)
    payment = asyncio.run(
        create_payment(db, "bar-1", "order-race-tx", idempotency_key="tx-key", now=fixed)
    )

    async def rival_transition(inner: LocalDatabase, order_id: str) -> None:
        await transition_payment(
            inner, "bar-1", payment["id"], "comped", actor_role="system", now=fixed
        )

    class _TransitionRaceDb(_RacingDb):
        def __init__(self, inner, order_id):
            super().__init__(inner, lambda _db, _oid: None)
            self._target_order = order_id

        async def fetch_one(self, sql: str, params=()):
            row = await self._inner.fetch_one(sql, params)
            if (
                sql.startswith("SELECT id, bar_id, payment_status FROM orders")
                and params[0] == self._target_order
            ):
                await rival_transition(self._inner, self._target_order)
                self._target_order = ""
            return row

    client = _client(_TransitionRaceDb(db, "order-race-tx"))
    login = client.post("/api/staff/session", json={"code": "BAR1-CODE-RACE-TX"})
    assert login.status_code == 200
    response = client.post(
        "/api/staff/orders/order-race-tx/payment", json={"action": "comp"}
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Invalid payment transition"}
    assert asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events"))["n"] == 0
    ledger = asyncio.run(
        db.fetch_one("SELECT status FROM payments WHERE id = ?", (payment["id"],))
    )
    assert ledger is not None and ledger["status"] == "comped"


def test_create_payment_rejects_race_with_committed_payment_action(
    db: LocalDatabase,
) -> None:
    from fastapi import HTTPException

    from payments import create_payment, record_order_payment_action

    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-create-race", "bar-1", payment_status="unpaid", total_cents=700)

    class _ActionRaceDb:
        def __init__(self, inner: LocalDatabase) -> None:
            self._inner = inner
            self._raced = False

        async def fetch_one(self, sql: str, params=()):
            row = await self._inner.fetch_one(sql, params)
            if (
                not self._raced
                and sql.startswith(
                    "SELECT id, bar_id, total_cents, payment_status, status FROM orders"
                )
            ):
                self._raced = True
                await record_order_payment_action(
                    self._inner,
                    "bar-1",
                    "order-create-race",
                    "comp",
                    actor_role="bartender",
                    now=NOW,
                )
            return row

        async def fetch_all(self, sql: str, params=()):
            return await self._inner.fetch_all(sql, params)

        async def execute(self, sql: str, params=()):
            return await self._inner.execute(sql, params)

        async def execute_many(self, statements) -> None:
            await self._inner.execute_many(statements)

        async def batch(self, statements) -> None:
            await self._inner.batch(statements)

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            create_payment(
                _ActionRaceDb(db), "bar-1", "order-create-race", idempotency_key="race-key"
            )
        )
    assert excinfo.value.status_code == 409
    assert asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM payments"))["n"] == 0
    assert asyncio.run(db.fetch_one("SELECT COUNT(*) AS n FROM payment_events"))["n"] == 0
    order = asyncio.run(
        db.fetch_one(
            "SELECT payment_status FROM orders WHERE id = 'order-create-race'"
        )
    )
    assert order is not None and order["payment_status"] == "comped"


def test_void_cancels_order_and_writes_one_cancelled_event(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-VOID")
    client = _staff_client(db, "BAR1-CODE-VOID")

    for status in ("pending", "accepted", "preparing"):
        order_id = f"order-{status}"
        _insert_order(
            db, order_id, "bar-1", status=status, payment_status="unpaid", total_cents=1200
        )
        _insert_event(db, f"ev-{status}", order_id, status, "guest")
        response = client.post(
            f"/api/staff/orders/{order_id}/payment", json={"action": "void"}
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "cancelled"
        assert body["payment_status"] == "void"
        order = asyncio.run(
            db.fetch_one(
                "SELECT status, payment_status, updated_at FROM orders WHERE id = ?",
                (order_id,),
            )
        )
        assert order == {
            "status": "cancelled",
            "payment_status": "void",
            "updated_at": body["updated_at"],
        }
        events = asyncio.run(
            db.fetch_all(
                "SELECT status, actor_role, created_at FROM order_events "
                "WHERE order_id = ? ORDER BY rowid",
                (order_id,),
            )
        )
        assert [event["status"] for event in events] == [status, "cancelled"]
        assert events[-1]["actor_role"] == "bartender"
        assert events[-1]["created_at"] == body["updated_at"]


def test_comp_and_void_cancel_active_payment_sessions_only(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-SESS")
    client = _staff_client(db, "BAR1-CODE-SESS")

    def _session(session_id: str, order_id: str, status: str) -> None:
        asyncio.run(
            db.execute(
                "INSERT INTO payment_sessions (id, bar_id, order_id, provider, amount_cents, "
                "currency, status, create_claim_token, checkout_url, expires_at, created_at, "
                "updated_at) VALUES (?, 'bar-1', ?, 'stub', 1200, 'USD', ?, ?, "
                "'https://checkout.example/session', '2099-01-01T00:00:00Z', ?, ?)",
                (session_id, order_id, status, f"claim-{session_id}", NOW, NOW),
            )
        )

    for action in ("comp", "void"):
        for status in ("creating", "open", "processing"):
            order_id = f"order-{action}-{status}"
            _insert_order(
                db, order_id, "bar-1", payment_status="unpaid", total_cents=1200
            )
            session_id = f"ps-{action}-{status}"
            _session(session_id, order_id, status)
            response = client.post(
                f"/api/staff/orders/{order_id}/payment", json={"action": action}
            )
            assert response.status_code == 200
            body = response.json()
            assert body["payment_state"] == "cancelled"
            session = asyncio.run(
                db.fetch_one(
                    "SELECT status, updated_at FROM payment_sessions WHERE id = ?",
                    (session_id,),
                )
            )
            assert session == {
                "status": "cancelled",
                "updated_at": body["updated_at"],
            }

        terminal_order = f"order-{action}-terminal"
        _insert_order(
            db, terminal_order, "bar-1", payment_status="unpaid", total_cents=1200
        )
        terminal_statuses = ("failed", "expired", "cancelled", "succeeded")
        for status in terminal_statuses:
            _session(f"ps-{action}-{status}", terminal_order, status)
        response = client.post(
            f"/api/staff/orders/{terminal_order}/payment", json={"action": action}
        )
        assert response.status_code == 200
        for status in terminal_statuses:
            session = asyncio.run(
                db.fetch_one(
                    "SELECT status, updated_at FROM payment_sessions WHERE id = ?",
                    (f"ps-{action}-{status}",),
                )
            )
            assert session == {"status": status, "updated_at": NOW}


def test_void_rejects_ready_and_served_orders_without_writes(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-VOID-409")
    client = _staff_client(db, "BAR1-CODE-VOID-409")
    created_at = "2026-01-01T00:00:00Z"

    for status in ("ready", "served"):
        order_id = f"order-{status}"
        _insert_order(
            db,
            order_id,
            "bar-1",
            status=status,
            payment_status="unpaid",
            total_cents=1200,
            created_at=created_at,
            updated_at=created_at,
        )
        _insert_event(db, f"ev-{status}", order_id, status)
        asyncio.run(
            db.execute(
                "INSERT INTO payment_sessions (id, bar_id, order_id, provider, amount_cents, "
                "currency, status, create_claim_token, checkout_url, expires_at, created_at, "
                "updated_at) VALUES (?, 'bar-1', ?, 'stub', 1200, 'USD', 'open', ?, "
                "'https://checkout.example/session', '2099-01-01T00:00:00Z', ?, ?)",
                (f"ps-{status}", order_id, f"claim-{status}", created_at, created_at),
            )
        )
        response = client.post(
            f"/api/staff/orders/{order_id}/payment", json={"action": "void"}
        )
        assert response.status_code == 409
        assert response.json() == {"detail": "Invalid payment transition"}
        order = asyncio.run(
            db.fetch_one(
                "SELECT status, payment_status, updated_at FROM orders WHERE id = ?",
                (order_id,),
            )
        )
        assert order == {
            "status": status,
            "payment_status": "unpaid",
            "updated_at": created_at,
        }
        session = asyncio.run(
            db.fetch_one(
                "SELECT status, updated_at FROM payment_sessions WHERE id = ?",
                (f"ps-{status}",),
            )
        )
        assert session == {"status": "open", "updated_at": created_at}
        order_events = asyncio.run(
            db.fetch_all(
                "SELECT status FROM order_events WHERE order_id = ? ORDER BY rowid",
                (order_id,),
            )
        )
        assert [event["status"] for event in order_events] == [status]

    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events")
    ) == {"n": 0}


def _insert_payment_session(
    db: LocalDatabase,
    session_id: str,
    order_id: str,
    *,
    status: str,
    bar_id: str = "bar-1",
    provider_session_id: str | None = None,
    expire_attempts: int = 0,
    expire_next_attempt_at: str | None = None,
    expire_first_failed_at: str | None = None,
    expire_last_error_code: str | None = None,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO payment_sessions (id, bar_id, order_id, provider, "
            "provider_session_id, amount_cents, currency, status, provider_expire_pending, "
            "expire_attempts, expire_next_attempt_at, expire_first_failed_at, "
            "expire_last_error_code, create_claim_token, checkout_url, expires_at, "
            "created_at, updated_at) VALUES (?, ?, ?, 'stub', ?, 1200, 'USD', ?, 0, ?, ?, ?, "
            "?, ?, 'https://checkout.example/session', '2099-01-01T00:00:00Z', ?, ?)",
            (
                session_id,
                bar_id,
                order_id,
                provider_session_id,
                status,
                expire_attempts,
                expire_next_attempt_at,
                expire_first_failed_at,
                expire_last_error_code,
                f"claim-{session_id}",
                NOW,
                NOW,
            ),
        )
    )


@pytest.mark.parametrize("action", ["comp", "void"])
def test_payment_action_only_arms_expire_for_open_provider_sessions(
    db: LocalDatabase, action: str
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-EXPIRE")
    client = _staff_client(db, "BAR1-CODE-EXPIRE")
    stale = "2026-01-01T00:00:00Z"

    cases: list[tuple[str, str, str | None, str]] = [
        (
            "open-provider",
            "open",
            f"cs-{action}-open",
            "cancelled",
        ),
        ("processing-provider", "processing", f"cs-{action}-processing", "cancelled"),
        ("open-no-provider", "open", None, "cancelled"),
        ("creating", "creating", None, "cancelled"),
        ("succeeded", "succeeded", f"cs-{action}-succeeded", "succeeded"),
    ]
    for name, session_status, provider_session_id, expected_status in cases:
        order_id = f"order-{action}-{name}"
        session_id = f"ps-{action}-{name}"
        _insert_order(
            db, order_id, "bar-1", payment_status="unpaid", total_cents=1200
        )
        _insert_payment_session(
            db,
            session_id,
            order_id,
            status=session_status,
            provider_session_id=provider_session_id,
            expire_attempts=3,
            expire_next_attempt_at=stale,
            expire_first_failed_at=stale,
            expire_last_error_code="http_500",
        )
        response = client.post(
            f"/api/staff/orders/{order_id}/payment", json={"action": action}
        )
        assert response.status_code == 200
        row = asyncio.run(
            db.fetch_one(
                "SELECT * FROM payment_sessions WHERE id = ?", (session_id,)
            )
        )
        assert row is not None
        assert row["status"] == expected_status
        if name == "open-provider":
            assert row["provider_expire_pending"] == 1
            assert row["expire_attempts"] == 0
            assert row["expire_next_attempt_at"] == response.json()["updated_at"]
            assert row["expire_first_failed_at"] is None
            assert row["expire_last_error_code"] is None
        elif name == "succeeded":
            assert row["provider_expire_pending"] == 0
            assert row["updated_at"] == NOW
        else:
            assert row["provider_expire_pending"] == 0


@pytest.mark.parametrize("action", ["comp", "void"])
def test_lost_race_to_settlement_mirrors_review_and_preserves_paid(
    db: LocalDatabase, action: str
) -> None:
    from payments import create_payment, transition_payment

    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-SETTLE-RACE")
    order_id = f"order-settle-{action}"
    session_id = f"ps-settle-{action}"
    paid_at = "2026-12-21T00:00:05Z"
    _insert_order(
        db, order_id, "bar-1", payment_status="unpaid", total_cents=1200
    )
    payment = asyncio.run(
        create_payment(
            db, "bar-1", order_id, idempotency_key=f"key-settle-{action}", now=NOW
        )
    )

    async def rival_settlement(inner: LocalDatabase, raced_order_id: str) -> None:
        await transition_payment(
            inner, "bar-1", payment["id"], "paid", actor_role="system", now=paid_at
        )
        await inner.execute(
            "INSERT INTO payment_sessions (id, bar_id, order_id, provider, "
            "provider_session_id, amount_cents, currency, status, create_claim_token, "
            "checkout_url, expires_at, created_at, updated_at) VALUES (?, 'bar-1', ?, "
            "'stub', ?, 1200, 'USD', 'succeeded', ?, 'https://checkout.example/session', "
            "'2099-01-01T00:00:00Z', ?, ?)",
            (
                session_id,
                raced_order_id,
                f"cs-settle-{action}",
                f"claim-{session_id}",
                NOW,
                NOW,
            ),
        )

    client = _client(_RacingDb(db, rival_settlement))
    login = client.post("/api/staff/session", json={"code": "BAR1-CODE-SETTLE-RACE"})
    assert login.status_code == 200
    response = client.post(
        f"/api/staff/orders/{order_id}/payment", json={"action": action}
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Invalid payment transition"}

    order = asyncio.run(
        db.fetch_one(
            "SELECT status, payment_status, updated_at FROM orders WHERE id = ?",
            (order_id,),
        )
    )
    assert order == {
        "status": "pending",
        "payment_status": "paid",
        "updated_at": paid_at,
    }
    ledger = asyncio.run(
        db.fetch_one("SELECT status FROM payments WHERE id = ?", (payment["id"],))
    )
    assert ledger == {"status": "paid"}
    session = asyncio.run(
        db.fetch_one(
            "SELECT status, provider_expire_pending, updated_at FROM payment_sessions "
            "WHERE id = ?",
            (session_id,),
        )
    )
    assert session == {
        "status": "succeeded",
        "provider_expire_pending": 0,
        "updated_at": NOW,
    }
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events")
    ) == {"n": 0}
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM order_events")
    ) == {"n": 0}
    reviews = asyncio.run(
        db.fetch_all(
            "SELECT * FROM payment_review_events WHERE order_id = ?", (order_id,)
        )
    )
    assert len(reviews) == 1
    review = reviews[0]
    assert UUID4_HEX.match(review["id"])
    assert review["bar_id"] == "bar-1"
    assert review["order_id"] == order_id
    assert review["payment_session_id"] == session_id
    assert review["source"] == "comp_void"
    assert review["reason"] == "settlement_race"
    assert review["resolution_status"] == "open"
    assert TIMESTAMP_Z.match(review["created_at"])


def test_comp_void_settlement_review_dedupes_per_order_and_keeps_orders_distinct(
    db: LocalDatabase,
) -> None:
    from fastapi import HTTPException

    from payments import record_order_payment_action

    _insert_bar(db, "bar-1", "my-bar")
    for index in ("a", "b"):
        order_id = f"order-{index}"
        _insert_order(
            db, order_id, "bar-1", payment_status="paid", total_cents=1200
        )
        _insert_payment_session(
            db,
            f"ps-{index}",
            order_id,
            status="succeeded",
            provider_session_id=f"cs-{index}",
        )

    for order_id, action in (
        ("order-a", "comp"),
        ("order-a", "comp"),
        ("order-a", "void"),
        ("order-b", "comp"),
    ):
        with pytest.raises(HTTPException) as excinfo:
            asyncio.run(
                record_order_payment_action(
                    db, "bar-1", order_id, action, actor_role="bartender", now=NOW
                )
            )
        assert excinfo.value.status_code == 409

    reviews = asyncio.run(
        db.fetch_all(
            "SELECT order_id, payment_session_id, source, reason "
            "FROM payment_review_events ORDER BY order_id ASC"
        )
    )
    assert reviews == [
        {
            "order_id": "order-a",
            "payment_session_id": "ps-a",
            "source": "comp_void",
            "reason": "settlement_race",
        },
        {
            "order_id": "order-b",
            "payment_session_id": "ps-b",
            "source": "comp_void",
            "reason": "settlement_race",
        },
    ]


def test_void_lost_to_status_advance_returns_409_without_review_or_writes(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-ADVANCE-RACE")
    _insert_order(
        db, "order-advance", "bar-1", status="pending", payment_status="unpaid",
        total_cents=1200,
    )
    _insert_event(db, "ev-pending", "order-advance", "pending")

    async def rival_served(inner: LocalDatabase, order_id: str) -> None:
        await inner.execute(
            "UPDATE orders SET status = 'served', updated_at = ? WHERE id = ?",
            ("2026-12-21T00:00:05Z", order_id),
        )
        await inner.execute(
            "INSERT INTO order_events (id, order_id, status, actor_role, created_at) "
            "VALUES ('ev-served', ?, 'served', 'bartender', ?)",
            (order_id, "2026-12-21T00:00:05Z"),
        )

    client = _client(_RacingDb(db, rival_served))
    login = client.post("/api/staff/session", json={"code": "BAR1-CODE-ADVANCE-RACE"})
    assert login.status_code == 200
    response = client.post(
        "/api/staff/orders/order-advance/payment", json={"action": "void"}
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Invalid payment transition"}
    order = asyncio.run(
        db.fetch_one(
            "SELECT status, payment_status, updated_at FROM orders WHERE id = ?",
            ("order-advance",),
        )
    )
    assert order == {
        "status": "served",
        "payment_status": "unpaid",
        "updated_at": "2026-12-21T00:00:05Z",
    }
    events = asyncio.run(
        db.fetch_all(
            "SELECT status FROM order_events WHERE order_id = ? ORDER BY rowid",
            ("order-advance",),
        )
    )
    assert [event["status"] for event in events] == ["pending", "served"]
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events")
    ) == {"n": 0}
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_review_events")
    ) == {"n": 0}


def test_patch_cancel_unpaid_redirects_regardless_of_bar_payments_flag(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=0)
    _insert_shift_code(db, "bar-1", "BAR1-CODE-PATCH-OFF")
    _insert_order(
        db,
        "order-unpaid-off",
        "bar-1",
        status="pending",
        payment_status="unpaid",
        total_cents=1200,
    )
    client = _staff_client(db, "BAR1-CODE-PATCH-OFF")
    response = client.patch(
        "/api/staff/orders/order-unpaid-off", json={"status": "cancelled"}
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert "POST /api/staff/orders/order-unpaid-off/payment" in detail
    assert "void" in detail
    order = asyncio.run(
        db.fetch_one(
            "SELECT status, payment_status FROM orders WHERE id = ?",
            ("order-unpaid-off",),
        )
    )
    assert order == {"status": "pending", "payment_status": "unpaid"}
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM order_events")
    ) == {"n": 0}


def test_legacy_cancelled_void_recovery_cancels_and_arms_open_session(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-LEGACY-SESSION")
    _insert_order(
        db,
        "order-legacy-session",
        "bar-1",
        status="cancelled",
        payment_status="unpaid",
        total_cents=1200,
    )
    _insert_event(db, "ev-pending", "order-legacy-session", "pending")
    _insert_event(db, "ev-cancelled", "order-legacy-session", "cancelled", "staff")
    _insert_payment_session(
        db,
        "ps-legacy-session",
        "order-legacy-session",
        status="open",
        provider_session_id="cs-legacy-session",
        expire_attempts=2,
        expire_next_attempt_at="2026-01-01T00:00:00Z",
        expire_first_failed_at="2026-01-01T00:00:00Z",
        expire_last_error_code="http_500",
    )
    client = _staff_client(db, "BAR1-CODE-LEGACY-SESSION")
    response = client.post(
        "/api/staff/orders/order-legacy-session/payment", json={"action": "void"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "cancelled"
    assert body["payment_status"] == "void"
    events = asyncio.run(
        db.fetch_all(
            "SELECT status FROM order_events WHERE order_id = ? ORDER BY rowid",
            ("order-legacy-session",),
        )
    )
    assert [event["status"] for event in events] == ["pending", "cancelled"]
    session = asyncio.run(
        db.fetch_one(
            "SELECT * FROM payment_sessions WHERE id = ?", ("ps-legacy-session",)
        )
    )
    assert session is not None
    assert session["status"] == "cancelled"
    assert session["provider_expire_pending"] == 1
    assert session["expire_attempts"] == 0
    assert session["expire_next_attempt_at"] == body["updated_at"]
    assert session["expire_first_failed_at"] is None
    assert session["expire_last_error_code"] is None
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events")
    ) == {"n": 1}
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_review_events")
    ) == {"n": 0}


@pytest.mark.parametrize("action", ["comp", "void"])
def test_payment_action_rejects_existing_target_payment_event_without_writes(
    db: LocalDatabase, action: str
) -> None:
    from payments import create_payment

    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-TARGET-EVENT")
    order_id = f"order-target-event-{action}"
    target = "comped" if action == "comp" else "void"
    _insert_order(db, order_id, "bar-1", payment_status="unpaid", total_cents=1200)
    payment = asyncio.run(
        create_payment(
            db, "bar-1", order_id, idempotency_key=f"key-target-{action}", now=NOW
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
            "provider_event_id, created_at) VALUES (?, 'bar-1', ?, ?, 'system', NULL, ?)",
            (f"pe-target-{action}", payment["id"], target, NOW),
        )
    )
    client = _staff_client(db, "BAR1-CODE-TARGET-EVENT")
    response = client.post(
        f"/api/staff/orders/{order_id}/payment", json={"action": action}
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Invalid payment transition"}
    order = asyncio.run(
        db.fetch_one(
            "SELECT status, payment_status, updated_at FROM orders WHERE id = ?",
            (order_id,),
        )
    )
    assert order == {"status": "pending", "payment_status": "unpaid", "updated_at": NOW}
    ledger = asyncio.run(
        db.fetch_one(
            "SELECT status, updated_at FROM payments WHERE id = ?", (payment["id"],)
        )
    )
    assert ledger == {"status": "unpaid", "updated_at": NOW}
    statuses = [
        row["status"]
        for row in asyncio.run(
            db.fetch_all(
                "SELECT status FROM payment_events WHERE payment_id = ? ORDER BY rowid",
                (payment["id"],),
            )
        )
    ]
    assert statuses == ["unpaid", target]
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events")
    ) == {"n": 0}
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM order_events")
    ) == {"n": 0}
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_review_events")
    ) == {"n": 0}


@pytest.mark.parametrize("action", ["comp", "void"])
def test_comp_void_zero_total_normalization_race_creates_no_review(
    db: LocalDatabase, action: str
) -> None:
    from payments import normalize_legacy_zero_total_order

    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-ZERO-RACE")
    order_id = f"order-zero-race-{action}"
    payment_id = f"pay-zero-race-{action}"
    normalized_at = "2026-12-21T00:00:05Z"
    _insert_order(db, order_id, "bar-1", payment_status="unpaid", total_cents=0)
    asyncio.run(
        db.execute(
            "INSERT INTO payments (id, bar_id, order_id, amount_cents, currency, status, "
            "provider, provider_payment_id, provider_checkout_session_id, "
            "idempotency_key, created_at, updated_at) "
            "VALUES (?, 'bar-1', ?, 0, 'USD', 'unpaid', '', NULL, NULL, ?, ?, ?)",
            (payment_id, order_id, f"key-zero-race-{action}", NOW, NOW),
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
            "provider_event_id, created_at) "
            "VALUES (?, 'bar-1', ?, 'unpaid', 'system', NULL, ?)",
            (f"pe-zero-race-{action}", payment_id, NOW),
        )
    )

    async def rival_normalize(inner: LocalDatabase, raced_order_id: str) -> None:
        assert await normalize_legacy_zero_total_order(
            inner, "bar-1", raced_order_id, now=normalized_at
        )

    client = _client(_RacingDb(db, rival_normalize))
    login = client.post("/api/staff/session", json={"code": "BAR1-CODE-ZERO-RACE"})
    assert login.status_code == 200
    response = client.post(
        f"/api/staff/orders/{order_id}/payment", json={"action": action}
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Invalid payment transition"}
    order = asyncio.run(
        db.fetch_one(
            "SELECT status, payment_status, updated_at FROM orders WHERE id = ?",
            (order_id,),
        )
    )
    assert order == {
        "status": "pending",
        "payment_status": "paid",
        "updated_at": normalized_at,
    }
    ledger = asyncio.run(
        db.fetch_one("SELECT status FROM payments WHERE id = ?", (payment_id,))
    )
    assert ledger == {"status": "paid"}
    statuses = [
        row["status"]
        for row in asyncio.run(
            db.fetch_all(
                "SELECT status FROM payment_events WHERE payment_id = ? ORDER BY rowid",
                (payment_id,),
            )
        )
    ]
    assert statuses == ["unpaid", "paid"]
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events")
    ) == {"n": 0}
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_review_events")
    ) == {"n": 0}


@pytest.mark.parametrize("resolution_status", ["resolved", "ignored"])
def test_comp_void_settlement_race_review_via_admin_api_and_replay_no_reopen(
    db: LocalDatabase, resolution_status: str
) -> None:
    from fastapi import HTTPException

    from payments import record_order_payment_action

    admin = _client(db)
    signup = admin.post(
        "/api/auth/signup",
        json={
            "email": "race-host@example.com",
            "password": "correct horse",
            "bar_name": "Race Bar",
            "slug": "race-bar",
        },
    )
    assert signup.status_code == 201
    bar_id = signup.json()["bar"]["id"]
    token = signup.cookies[SESSION_COOKIE]
    headers = {"Cookie": f"{SESSION_COOKIE}={token}"}
    order_id = "order-admin-race"
    session_id = "ps-admin-race"
    paid_at = "2026-12-21T00:00:05Z"
    _insert_order(db, order_id, bar_id, payment_status="unpaid", total_cents=1200)
    _insert_payment_session(
        db,
        session_id,
        order_id,
        status="succeeded",
        bar_id=bar_id,
        provider_session_id="cs-admin-race",
    )

    async def rival_settlement(inner: LocalDatabase, raced_order_id: str) -> None:
        await inner.execute(
            "UPDATE orders SET payment_status = 'paid', updated_at = ? WHERE id = ?",
            (paid_at, raced_order_id),
        )

    racing = _client(_RacingDb(db, rival_settlement))
    response = racing.post(
        f"/api/staff/orders/{order_id}/payment",
        json={"action": "comp"},
        headers=headers,
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Invalid payment transition"}

    listing = admin.get("/api/admin/payment-reviews", headers=headers)
    assert listing.status_code == 200
    reviews = listing.json()["payment_reviews"]
    assert len(reviews) == 1
    review = reviews[0]
    assert review["order_id"] == order_id
    assert review["payment_session_id"] == session_id
    assert review["source"] == "comp_void"
    assert review["reason"] == "settlement_race"
    assert review["resolution_status"] == "open"
    review_id = review["id"]

    open_list = admin.get("/api/admin/payment-reviews?status=open", headers=headers)
    assert open_list.status_code == 200
    assert [row["id"] for row in open_list.json()["payment_reviews"]] == [review_id]

    patched = admin.patch(
        f"/api/admin/payment-reviews/{review_id}",
        json={"resolution_status": resolution_status},
        headers=headers,
    )
    assert patched.status_code == 200
    resolved_body = patched.json()
    assert resolved_body["resolution_status"] == resolution_status
    resolved_at = resolved_body["resolved_at"]
    assert resolved_at is not None and resolved_at.endswith("Z")

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            record_order_payment_action(
                db, bar_id, order_id, "comp", actor_role="admin", now=NOW
            )
        )
    assert excinfo.value.status_code == 409
    after = admin.get("/api/admin/payment-reviews", headers=headers)
    assert after.status_code == 200
    after_reviews = after.json()["payment_reviews"]
    assert len(after_reviews) == 1
    assert after_reviews[0]["id"] == review_id
    assert after_reviews[0]["resolution_status"] == resolution_status
    assert after_reviews[0]["resolved_at"] == resolved_at


def test_inflight_staff_comp_endpoint_during_provider_create_arms_expire(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    from payments import StubPaymentProvider

    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-test.db")
    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", "test-stub-provider-secret")
    monkeypatch.delenv("PAYMENTS_KILL_SWITCH", raising=False)

    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-INFLIGHT-COMP")
    _insert_order(db, "order-inflight-comp", "bar-1", total_cents=1200)
    checkout_client = _staff_client(db, "BAR1-CODE-INFLIGHT-COMP")
    payment_client = _staff_client(db, "BAR1-CODE-INFLIGHT-COMP")

    def comp_during_checkout(self, **kwargs) -> dict:
        order_id = kwargs["order_id"]
        payment_response = payment_client.post(
            f"/api/staff/orders/{order_id}/payment", json={"action": "comp"}
        )
        assert payment_response.status_code == 200
        return {
            "provider_session_id": f"stub_cs_{kwargs['payment_session_id']}",
            "checkout_url": f"stub://checkout/{order_id}",
            "expires_at": "2099-01-01T00:00:00Z",
        }

    monkeypatch.setattr(
        StubPaymentProvider, "create_checkout", comp_during_checkout
    )
    response = checkout_client.post(
        "/api/staff/orders/order-inflight-comp/checkout-session"
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Order is not unpaid"}
    row = asyncio.run(
        db.fetch_one(
            "SELECT id, status, provider_session_id, checkout_url, "
            "provider_expire_pending, expire_attempts, expire_next_attempt_at, "
            "expire_first_failed_at, expire_last_error_code FROM payment_sessions"
        )
    )
    assert row is not None
    assert row["status"] == "cancelled"
    assert row["provider_session_id"] == f"stub_cs_{row['id']}"
    assert row["checkout_url"] is not None
    assert row["provider_expire_pending"] == 1
    assert row["expire_attempts"] == 0
    assert TIMESTAMP_Z.match(row["expire_next_attempt_at"])
    assert row["expire_first_failed_at"] is None
    assert row["expire_last_error_code"] is None
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_action_events")
    ) == {"n": 1}
    assert asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS n FROM payment_review_events")
    ) == {"n": 0}
