from __future__ import annotations

import ast
import asyncio
import logging
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request

from local_db import LocalDatabase
from payments import (
    ALLOWED_PAYMENT_TRANSITIONS,
    PAYMENT_STATUSES,
    PAYMENT_TO_ORDER_STATUS,
    StubPaymentProvider,
    create_payment,
    fetch_order_payment_states,
    fetch_payment,
    fetch_payment_events,
    fetch_payment_for_order,
    payments_configured,
    resolve_payment_provider,
    transition_payment,
)

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "migrations"
MIGRATION_FILE = MIGRATIONS_DIR / "202612271800_issue-281_payments.sql"
NOW = "2026-12-27T12:00:00Z"
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

PAYMENT_INDEXES = {
    "idx_payments_bar_idempotency",
    "idx_payments_provider_payment",
    "idx_payments_provider_checkout",
    "idx_payments_bar_status",
    "idx_payment_events_provider_event",
    "idx_payment_events_payment_status",
    "idx_payment_events_payment",
}


def _insert_bar(
    db: LocalDatabase,
    bar_id: str,
    slug: str,
    *,
    payments_enabled: int = 1,
    currency: str = "USD",
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, currency, payments_enabled, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, "My Bar", currency, payments_enabled, NOW, NOW),
        )
    )


def _insert_order(
    db: LocalDatabase,
    order_id: str,
    bar_id: str,
    *,
    total_cents: int = 2400,
    payment_status: str = "unpaid",
    status: str = "pending",
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, status, payment_status, "
            "total_cents, created_at, updated_at) VALUES (?, ?, 'guest-1', ?, ?, ?, ?, ?)",
            (order_id, bar_id, status, payment_status, total_cents, NOW, NOW),
        )
    )


def _insert_payment(
    db: LocalDatabase,
    payment_id: str,
    bar_id: str,
    order_id: str,
    *,
    amount_cents: int = 100,
    currency: str = "USD",
    status: str = "unpaid",
    provider: str = "",
    provider_payment_id: str | None = None,
    provider_checkout_session_id: str | None = None,
    idempotency_key: str = "key-1",
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO payments (id, bar_id, order_id, amount_cents, currency, status, "
            "provider, provider_payment_id, provider_checkout_session_id, idempotency_key, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                payment_id,
                bar_id,
                order_id,
                amount_cents,
                currency,
                status,
                provider,
                provider_payment_id,
                provider_checkout_session_id,
                idempotency_key,
                NOW,
                NOW,
            ),
        )
    )


def _insert_event(
    db: LocalDatabase,
    event_id: str,
    bar_id: str,
    payment_id: str,
    status: str,
    *,
    provider_event_id: str | None = None,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
            "provider_event_id, created_at) VALUES (?, ?, ?, ?, 'system', ?, ?)",
            (event_id, bar_id, payment_id, status, provider_event_id, NOW),
        )
    )


def _insert_session(
    db: LocalDatabase,
    session_id: str,
    bar_id: str,
    order_id: str,
    *,
    status: str = "open",
    checkout_url: str | None = "https://checkout.example/session",
    expires_at: str | None = "2099-01-01T00:00:00Z",
    created_at: str = NOW,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO payment_sessions (id, bar_id, order_id, provider, amount_cents, "
            "currency, status, create_claim_token, checkout_url, expires_at, created_at, "
            "updated_at) VALUES (?, ?, ?, 'stub', 2400, 'USD', ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                bar_id,
                order_id,
                status,
                f"claim-{session_id}",
                checkout_url,
                expires_at,
                created_at,
                created_at,
            ),
        )
    )


def _count(db: LocalDatabase, table: str) -> int:
    row = asyncio.run(db.fetch_one(f"SELECT COUNT(*) AS count FROM {table}"))
    assert row is not None
    return row["count"]


def _order(db: LocalDatabase, order_id: str) -> dict:
    row = asyncio.run(db.fetch_one("SELECT * FROM orders WHERE id = ?", (order_id,)))
    assert row is not None
    return row


def _assert_error(exc_info: pytest.ExceptionInfo, status: int, detail: str) -> None:
    assert exc_info.value.status_code == status
    assert exc_info.value.detail == detail


def _payment_deps(db: LocalDatabase) -> tuple[str, str, dict]:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1, currency="CAD")
    _insert_order(db, "order-1", "bar-1", total_cents=2400)
    payment = asyncio.run(
        create_payment(db, "bar-1", "order-1", idempotency_key="key-1", now=NOW)
    )
    return "bar-1", "order-1", payment


def test_payment_migration_tables_constraints_and_idempotent(db: LocalDatabase) -> None:
    tables = {
        row["name"]
        for row in asyncio.run(
            db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'table'")
        )
    }
    assert {"payments", "payment_events"} <= tables

    indexes = {
        row["name"]
        for row in asyncio.run(
            db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'index'")
        )
    }
    assert indexes >= PAYMENT_INDEXES

    payment_columns = {
        row["name"] for row in asyncio.run(db.fetch_all("PRAGMA table_info(payments)"))
    }
    assert payment_columns == {
        "id",
        "bar_id",
        "order_id",
        "amount_cents",
        "currency",
        "status",
        "provider",
        "provider_payment_id",
        "provider_checkout_session_id",
        "idempotency_key",
        "created_at",
        "updated_at",
    }
    event_columns = {
        row["name"] for row in asyncio.run(db.fetch_all("PRAGMA table_info(payment_events)"))
    }
    assert event_columns == {
        "id",
        "bar_id",
        "payment_id",
        "status",
        "actor_role",
        "provider_event_id",
        "created_at",
    }

    sql = "\n".join(
        line
        for line in MIGRATION_FILE.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    )
    assert re.search(r"\b(update|alter|insert)\b", sql, re.IGNORECASE) is None

    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    for i in range(1, 8):
        _insert_order(db, f"order-{i}", "bar-1")
    _insert_order(db, "order-b2", "bar-2")

    invalid_rows = [
        ("p-neg", "bar-1", "order-1", -1, "USD", "unpaid", "", None, None, "k-neg"),
        ("p-cur", "bar-1", "order-1", 100, "US", "unpaid", "", None, None, "k-cur"),
        ("p-stat", "bar-1", "order-1", 100, "USD", "not_required", "", None, None, "k-st"),
        ("p-key", "bar-1", "order-1", 100, "USD", "unpaid", "", None, None, "   "),
        ("p-fk-bar", "missing-bar", "order-1", 100, "USD", "unpaid", "", None, None, "k-fk"),
        ("p-fk-ord", "bar-1", "missing-order", 100, "USD", "unpaid", "", None, None, "k-fk2"),
    ]
    for row in invalid_rows:
        with pytest.raises(sqlite3.IntegrityError):
            _insert_payment(db, *row[:3], amount_cents=row[3], currency=row[4], status=row[5],
                            provider=row[6], provider_payment_id=row[7],
                            provider_checkout_session_id=row[8], idempotency_key=row[9])

    _insert_payment(
        db, "p-1", "bar-1", "order-1", provider="stripe", provider_payment_id="pp_1",
        idempotency_key="k1",
    )
    with pytest.raises(sqlite3.IntegrityError):  # one payment per order
        _insert_payment(db, "p-dup-order", "bar-1", "order-1", idempotency_key="k2")
    with pytest.raises(sqlite3.IntegrityError):  # idempotency unique per bar
        _insert_payment(db, "p-dup-key", "bar-1", "order-2", idempotency_key="k1")
    with pytest.raises(sqlite3.IntegrityError):  # provider payment id unique
        _insert_payment(
            db, "p-dup-provider", "bar-1", "order-2", provider="stripe",
            provider_payment_id="pp_1", idempotency_key="k3",
        )

    _insert_payment(db, "p-b2", "bar-2", "order-b2", idempotency_key="k1")  # same key, other bar
    _insert_payment(db, "p-checkout", "bar-1", "order-3", provider_checkout_session_id="cs_1",
                    idempotency_key="k4")
    with pytest.raises(sqlite3.IntegrityError):  # checkout session unique per bar
        _insert_payment(db, "p-dup-cs", "bar-1", "order-4",
                        provider_checkout_session_id="cs_1", idempotency_key="k5")
    _insert_payment(db, "p-nulls-1", "bar-1", "order-4", idempotency_key="k6")
    _insert_payment(db, "p-nulls-2", "bar-1", "order-5", idempotency_key="k7")

    _insert_event(db, "e-1", "bar-1", "p-1", "unpaid")
    with pytest.raises(sqlite3.IntegrityError):  # one event per payment status
        _insert_event(db, "e-dup", "bar-1", "p-1", "unpaid")
    _insert_event(db, "e-2", "bar-1", "p-1", "paid", provider_event_id="evt_1")
    _insert_event(db, "e-3", "bar-1", "p-nulls-1", "unpaid")
    with pytest.raises(sqlite3.IntegrityError):  # provider event unique per bar
        _insert_event(db, "e-dup-evt", "bar-1", "p-nulls-1", "paid", provider_event_id="evt_1")
    _insert_event(db, "e-b2", "bar-2", "p-b2", "paid", provider_event_id="evt_1")
    with pytest.raises(sqlite3.IntegrityError):  # missing payment FK
        _insert_event(db, "e-fk", "bar-1", "missing-payment", "unpaid")

    _insert_order(db, "order-existing", "bar-1", payment_status="not_required")
    db.apply_migrations(MIGRATIONS_DIR)
    db.apply_migrations(MIGRATIONS_DIR)
    assert _order(db, "order-existing")["payment_status"] == "not_required"


def test_payment_constants_map_to_order_status() -> None:
    assert sorted(PAYMENT_STATUSES) == ["comped", "paid", "unpaid", "void"]
    assert set(PAYMENT_TO_ORDER_STATUS) == PAYMENT_STATUSES
    for status, order_status in PAYMENT_TO_ORDER_STATUS.items():
        assert status == order_status
    assert ALLOWED_PAYMENT_TRANSITIONS["unpaid"] == {"paid", "comped", "void"}
    for terminal in ("paid", "comped", "void"):
        assert not ALLOWED_PAYMENT_TRANSITIONS[terminal]

    tree = ast.parse((ROOT / "src" / "payments.py").read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "sqlite3" not in imported and "local_db" not in imported


def test_create_payment_records_payment_and_initial_event(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1, currency="CAD")
    _insert_order(db, "order-1", "bar-1", total_cents=2400)
    payment = asyncio.run(
        create_payment(
            db,
            "bar-1",
            "order-1",
            idempotency_key="key-1",
            provider="stripe",
            provider_payment_id="pp_1",
            provider_checkout_session_id="cs_1",
            actor_role="guest",
            now=NOW,
        )
    )
    assert UUID4_HEX.match(payment["id"])
    assert payment["bar_id"] == "bar-1"
    assert payment["order_id"] == "order-1"
    assert payment["amount_cents"] == 2400
    assert payment["currency"] == "CAD"
    assert payment["status"] == "unpaid"
    assert payment["provider"] == "stripe"
    assert payment["provider_payment_id"] == "pp_1"
    assert payment["provider_checkout_session_id"] == "cs_1"
    assert payment["idempotency_key"] == "key-1"
    assert payment["created_at"] == NOW
    assert payment["updated_at"] == NOW

    stored = asyncio.run(fetch_payment(db, "bar-1", payment["id"]))
    assert stored == payment
    assert asyncio.run(fetch_payment_for_order(db, "bar-1", "order-1")) == payment

    events = asyncio.run(fetch_payment_events(db, "bar-1", payment["id"]))
    assert len(events) == 1
    event = events[0]
    assert UUID4_HEX.match(event["id"])
    assert event["bar_id"] == "bar-1"
    assert event["payment_id"] == payment["id"]
    assert event["status"] == "unpaid"
    assert event["actor_role"] == "guest"
    assert event["provider_event_id"] is None
    assert event["created_at"] == NOW

    order = _order(db, "order-1")
    assert order["status"] == "pending"
    assert order["payment_status"] == "unpaid"
    assert order["updated_at"] == NOW


def test_create_payment_is_idempotent_and_rejects_conflicts(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-1", "bar-1")
    _insert_order(db, "order-2", "bar-1")
    first = asyncio.run(
        create_payment(db, "bar-1", "order-1", idempotency_key="key-1", now=NOW)
    )
    repeat = asyncio.run(
        create_payment(db, "bar-1", "order-1", idempotency_key="key-1", now=NOW)
    )
    assert repeat == first
    assert _count(db, "payments") == 1
    assert _count(db, "payment_events") == 1

    with pytest.raises(HTTPException) as exc:
        asyncio.run(create_payment(db, "bar-1", "order-2", idempotency_key="key-1"))
    _assert_error(exc, 409, "Idempotency key conflict")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(create_payment(db, "bar-1", "order-1", idempotency_key="key-2"))
    _assert_error(exc, 409, "Payment already exists")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(create_payment(db, "bar-1", "order-2", idempotency_key="   "))
    _assert_error(exc, 422, "Idempotency key is required")
    assert _count(db, "payments") == 1
    assert _count(db, "payment_events") == 1


def test_create_payment_respects_payments_enabled_and_order_scope(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-off", "off-bar", payments_enabled=0)
    _insert_order(db, "order-off", "bar-off", payment_status="not_required")
    _insert_bar(db, "bar-on", "on-bar", payments_enabled=1)
    _insert_order(db, "order-on", "bar-on", payment_status="unpaid")
    _insert_order(db, "order-paid", "bar-on", payment_status="paid")
    _insert_bar(db, "bar-other", "other-bar", payments_enabled=1)
    _insert_order(db, "order-other", "bar-other", payment_status="unpaid")

    for bar_id, order_id, status, detail in (
        ("bar-off", "order-off", 409, "Payments are disabled"),
        ("missing-bar", "order-on", 409, "Payments are disabled"),
        ("bar-on", "missing-order", 404, "Order not found"),
        ("bar-on", "order-other", 404, "Order not found"),
        ("bar-on", "order-paid", 409, "Order is not unpaid"),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(create_payment(db, bar_id, order_id, idempotency_key="key-1"))
        _assert_error(exc, status, detail)

    assert _count(db, "payments") == 0
    assert _count(db, "payment_events") == 0
    assert _order(db, "order-off")["payment_status"] == "not_required"


def test_fetch_order_payment_states_priority_tie_break_and_link_exposure(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    for order_id in (
        "order-active",
        "order-processing",
        "order-succeeded",
        "order-terminals",
        "order-other-bar",
    ):
        _insert_order(db, order_id, "bar-1" if order_id != "order-other-bar" else "bar-2")

    # Active sessions win over succeeded even when succeeded is newer.
    _insert_session(
        db,
        "s-active",
        "bar-1",
        "order-active",
        status="open",
        checkout_url="https://checkout.example/active",
        expires_at="2099-01-01T00:00:00Z",
        created_at="2026-12-27T11:00:00Z",
    )
    _insert_session(
        db,
        "s-active-succ",
        "bar-1",
        "order-active",
        status="succeeded",
        created_at="2026-12-27T12:00:00Z",
    )
    # Only `open` exposes checkout_url; processing keeps the state without the link.
    _insert_session(
        db,
        "s-processing",
        "bar-1",
        "order-processing",
        status="processing",
        checkout_url="https://checkout.example/processing",
        created_at=NOW,
    )
    # Succeeded wins over terminal attempts even when a terminal row is newer.
    _insert_session(
        db,
        "s-succ",
        "bar-1",
        "order-succeeded",
        status="succeeded",
        created_at="2026-12-27T10:00:00Z",
    )
    _insert_session(
        db,
        "s-late-failed",
        "bar-1",
        "order-succeeded",
        status="failed",
        created_at="2026-12-27T12:00:00Z",
    )
    # Newest terminal wins; same created_at breaks ties by newest rowid.
    _insert_session(
        db,
        "s-old",
        "bar-1",
        "order-terminals",
        status="failed",
        created_at="2026-12-27T09:00:00Z",
    )
    _insert_session(
        db,
        "s-tie-a",
        "bar-1",
        "order-terminals",
        status="expired",
        created_at="2026-12-27T10:00:00Z",
    )
    _insert_session(
        db,
        "s-tie-b",
        "bar-1",
        "order-terminals",
        status="cancelled",
        created_at="2026-12-27T10:00:00Z",
    )
    # Same order id in another bar must not be visible.
    _insert_session(db, "s-other", "bar-2", "order-other-bar", status="open")

    states = asyncio.run(
        fetch_order_payment_states(
            db,
            "bar-1",
            [
                "order-active",
                "order-processing",
                "order-succeeded",
                "order-terminals",
                "order-other-bar",
            ],
            now="2026-12-27T12:00:01Z",
        )
    )
    assert states["order-active"] == {
        "payment_state": "open",
        "checkout_url": "https://checkout.example/active",
        "expires_at": "2099-01-01T00:00:00Z",
    }
    assert states["order-processing"] == {
        "payment_state": "processing",
        "checkout_url": None,
        "expires_at": None,
    }
    assert states["order-succeeded"] == {
        "payment_state": "succeeded",
        "checkout_url": None,
        "expires_at": None,
    }
    assert states["order-terminals"] == {
        "payment_state": "cancelled",
        "checkout_url": None,
        "expires_at": None,
    }
    assert "order-other-bar" not in states

    # An open session is only active while expires_at is strictly in the future.
    expired = asyncio.run(
        fetch_order_payment_states(
            db, "bar-1", ["order-active"], now="2099-01-01T00:00:00Z"
        )
    )
    assert expired["order-active"] == {
        "payment_state": "open",
        "checkout_url": None,
        "expires_at": None,
    }


def test_create_payment_rejects_cancelled_and_served_orders(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    for status in ("cancelled", "served"):
        order_id = f"order-{status}"
        _insert_order(db, order_id, "bar-1", total_cents=2400, status=status)
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                create_payment(db, "bar-1", order_id, idempotency_key=f"key-{status}")
            )
        _assert_error(exc, 409, "Order is not payable")

    assert _count(db, "payments") == 0
    assert _count(db, "payment_events") == 0
    for status in ("cancelled", "served"):
        row = _order(db, f"order-{status}")
        assert row["status"] == status
        assert row["payment_status"] == "unpaid"
        assert row["updated_at"] == NOW


def test_create_payment_rejects_order_cancelled_after_read(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-race", "bar-1", total_cents=2400)

    class _CancelAfterReadDb:
        def __init__(self, inner: LocalDatabase) -> None:
            self._inner = inner
            self._raced = False

        async def fetch_one(self, sql, params=()):
            row = await self._inner.fetch_one(sql, params)
            if (
                not self._raced
                and sql.startswith(
                    "SELECT id, bar_id, total_cents, payment_status, status FROM orders"
                )
            ):
                self._raced = True
                await self._inner.execute(
                    "UPDATE orders SET status = 'cancelled' WHERE id = 'order-race'"
                )
            return row

        async def fetch_all(self, sql, params=()):
            return await self._inner.fetch_all(sql, params)

        async def execute(self, sql, params=()):
            return await self._inner.execute(sql, params)

        async def execute_many(self, statements) -> None:
            await self._inner.execute_many(statements)

        async def batch(self, statements) -> None:
            await self._inner.batch(statements)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            create_payment(
                _CancelAfterReadDb(db),
                "bar-1",
                "order-race",
                idempotency_key="race-key",
            )
        )
    _assert_error(exc, 409, "Order is not unpaid")
    assert _count(db, "payments") == 0
    assert _count(db, "payment_events") == 0
    row = _order(db, "order-race")
    assert row["status"] == "cancelled"
    assert row["payment_status"] == "unpaid"


def test_create_payment_normalizes_legacy_zero_total_orders(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-free", "bar-1", total_cents=0)
    _insert_order(db, "order-free-ledger", "bar-1", total_cents=0)
    _insert_payment(
        db,
        "pay-free",
        "bar-1",
        "order-free-ledger",
        amount_cents=0,
        idempotency_key="legacy-key",
    )
    _insert_event(db, "pe-free", "bar-1", "pay-free", "unpaid")
    moved_at = "2026-12-27T12:05:00Z"

    # Without a ledger row: order settles to paid, no ledger row/event is created.
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            create_payment(db, "bar-1", "order-free", idempotency_key="key-free", now=moved_at)
        )
    _assert_error(exc, 409, "Order is not unpaid")
    assert _order(db, "order-free")["payment_status"] == "paid"
    assert _order(db, "order-free")["updated_at"] == moved_at
    assert _count(db, "payments") == 1
    assert _count(db, "payment_events") == 1

    # Repeat is idempotent: no further writes.
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            create_payment(db, "bar-1", "order-free", idempotency_key="key-free", now=moved_at)
        )
    _assert_error(exc, 409, "Order is not unpaid")
    assert _order(db, "order-free")["payment_status"] == "paid"
    assert _order(db, "order-free")["updated_at"] == moved_at
    assert _count(db, "payments") == 1
    assert _count(db, "payment_events") == 1

    # Existing #281 ledger row: mirror paid and append exactly one paid event.
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            create_payment(
                db, "bar-1", "order-free-ledger", idempotency_key="key-ledger", now=moved_at
            )
        )
    _assert_error(exc, 409, "Order is not unpaid")
    assert _order(db, "order-free-ledger")["payment_status"] == "paid"
    assert _order(db, "order-free-ledger")["updated_at"] == moved_at
    ledger = asyncio.run(fetch_payment(db, "bar-1", "pay-free"))
    assert ledger is not None and ledger["status"] == "paid"
    events = asyncio.run(fetch_payment_events(db, "bar-1", "pay-free"))
    assert [event["status"] for event in events] == ["unpaid", "paid"]
    assert events[1]["actor_role"] == "system"

    # Repeating with the same key returns the settled ledger row.
    repeat = asyncio.run(
        create_payment(
            db, "bar-1", "order-free-ledger", idempotency_key="legacy-key", now=moved_at
        )
    )
    assert repeat["status"] == "paid"
    # A new key on the already-settled order is rejected without extra events.
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            create_payment(
                db, "bar-1", "order-free-ledger", idempotency_key="key-ledger-2", now=moved_at
            )
        )
    _assert_error(exc, 409, "Payment already exists")
    events = asyncio.run(fetch_payment_events(db, "bar-1", "pay-free"))
    assert [event["status"] for event in events] == ["unpaid", "paid"]
    assert _order(db, "order-free-ledger")["updated_at"] == moved_at


def test_transition_payment_updates_order_and_appends_event(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-1", "bar-1", total_cents=2400, status="pending")
    asyncio.run(
        db.execute(
            "INSERT INTO order_events (id, order_id, status, actor_role, created_at) "
            "VALUES ('oe-1', 'order-1', 'pending', 'guest', ?)",
            (NOW,),
        )
    )
    payment = asyncio.run(
        create_payment(
            db, "bar-1", "order-1", idempotency_key="key-1", actor_role="guest", now=NOW
        )
    )
    moved_at = "2026-12-27T12:01:00Z"
    updated = asyncio.run(
        transition_payment(
            db,
            "bar-1",
            payment["id"],
            "paid",
            actor_role="guest",
            provider_payment_id="pp_1",
            provider_checkout_session_id="cs_1",
            provider_event_id="evt_1",
            now=moved_at,
        )
    )
    assert updated["status"] == "paid"
    assert updated["updated_at"] == moved_at
    assert updated["provider_payment_id"] == "pp_1"
    assert updated["provider_checkout_session_id"] == "cs_1"
    assert updated["amount_cents"] == 2400
    assert updated["created_at"] == NOW

    order = _order(db, "order-1")
    assert order["payment_status"] == "paid"
    assert order["updated_at"] == moved_at
    assert order["status"] == "pending"
    assert _count(db, "order_events") == 1

    events = asyncio.run(fetch_payment_events(db, "bar-1", payment["id"]))
    assert [event["status"] for event in events] == ["unpaid", "paid"]
    assert events[0]["created_at"] == NOW
    assert events[1]["actor_role"] == "guest"
    assert events[1]["provider_event_id"] == "evt_1"
    assert events[1]["created_at"] == moved_at

    for target in ("comped", "void"):
        _insert_order(db, f"order-{target}", "bar-1")
        other = asyncio.run(
            create_payment(db, "bar-1", f"order-{target}", idempotency_key=f"key-{target}")
        )
        result = asyncio.run(transition_payment(db, "bar-1", other["id"], target))
        assert result["status"] == target
        assert TIMESTAMP_Z.match(result["updated_at"])
        assert _order(db, f"order-{target}")["payment_status"] == target
        assert _order(db, f"order-{target}")["status"] == "pending"
        assert _order(db, f"order-{target}")["updated_at"] == result["updated_at"]


def test_invalid_payment_transitions_return_409_and_leave_state_unchanged(
    db: LocalDatabase,
) -> None:
    bar_id, order_id, payment = _payment_deps(db)
    for target in ("not_required", "refunded", "unpaid"):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(transition_payment(db, bar_id, payment["id"], target))
        _assert_error(exc, 409, "Invalid payment transition")

    for terminal in ("paid", "comped", "void"):
        _insert_order(db, f"order-{terminal}", bar_id)
        pay = asyncio.run(
            create_payment(db, bar_id, f"order-{terminal}", idempotency_key=f"key-{terminal}")
        )
        asyncio.run(transition_payment(db, bar_id, pay["id"], terminal))
        before_payment = asyncio.run(fetch_payment(db, bar_id, pay["id"]))
        before_order = _order(db, f"order-{terminal}")
        before_events = asyncio.run(fetch_payment_events(db, bar_id, pay["id"]))
        for target in ("unpaid", "paid", "comped", "void"):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(transition_payment(db, bar_id, pay["id"], target))
            _assert_error(exc, 409, "Invalid payment transition")
        assert asyncio.run(fetch_payment(db, bar_id, pay["id"])) == before_payment
        assert _order(db, f"order-{terminal}") == before_order
        assert asyncio.run(fetch_payment_events(db, bar_id, pay["id"])) == before_events

    _insert_order(db, "order-dup", bar_id)
    dup = asyncio.run(
        create_payment(db, bar_id, "order-dup", idempotency_key="key-dup")
    )
    asyncio.run(
        transition_payment(db, bar_id, payment["id"], "paid", provider_event_id="evt-1")
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            transition_payment(db, bar_id, dup["id"], "paid", provider_event_id="evt-1")
        )
    _assert_error(exc, 409, "Duplicate provider event")
    dup_events = asyncio.run(fetch_payment_events(db, bar_id, dup["id"]))
    assert len(dup_events) == 1
    assert dup_events[0]["status"] == "unpaid"
    assert asyncio.run(fetch_payment(db, bar_id, dup["id"]))["status"] == "unpaid"
    assert _order(db, "order-dup")["payment_status"] == "unpaid"


def test_payments_are_bar_scoped(db: LocalDatabase) -> None:
    bar_id, order_id, payment = _payment_deps(db)
    _insert_bar(db, "bar-2", "other-bar", payments_enabled=1)
    _insert_order(db, "order-b2", "bar-2")

    assert asyncio.run(fetch_payment(db, "bar-2", payment["id"])) is None
    assert asyncio.run(fetch_payment_for_order(db, "bar-2", order_id)) is None
    assert asyncio.run(fetch_payment_events(db, "bar-2", payment["id"])) == []
    assert asyncio.run(fetch_payment(db, "bar-2", "missing")) is None
    assert asyncio.run(fetch_payment_for_order(db, bar_id, "missing")) is None

    with pytest.raises(HTTPException) as exc:
        asyncio.run(transition_payment(db, "bar-2", payment["id"], "paid"))
    _assert_error(exc, 404, "Payment not found")
    assert asyncio.run(fetch_payment(db, bar_id, payment["id"]))["status"] == "unpaid"
    assert _order(db, order_id)["payment_status"] == "unpaid"
    assert len(asyncio.run(fetch_payment_events(db, bar_id, payment["id"]))) == 1

    other = asyncio.run(
        create_payment(db, "bar-2", "order-b2", idempotency_key="key-1", now=NOW)
    )
    assert other["bar_id"] == "bar-2"
    assert asyncio.run(fetch_payment(db, "bar-2", other["id"])) == other


def test_transition_payment_batch_is_atomic(db: LocalDatabase) -> None:
    bar_id, order_id, payment = _payment_deps(db)

    class _FailingBatchDB:
        def __init__(self, inner: LocalDatabase) -> None:
            self._inner = inner

        async def fetch_all(self, sql, params=()):
            return await self._inner.fetch_all(sql, params)

        async def fetch_one(self, sql, params=()):
            return await self._inner.fetch_one(sql, params)

        async def execute(self, sql, params=()):
            return await self._inner.execute(sql, params)

        async def batch(self, statements):
            await self._inner.execute_many(
                [*statements, ("INSERT INTO payment_events (id) VALUES (?)", ("bad",))]
            )

    with pytest.raises(sqlite3.IntegrityError):
        asyncio.run(
            transition_payment(
                _FailingBatchDB(db),
                bar_id,
                payment["id"],
                "paid",
                provider_payment_id="pp_1",
                provider_event_id="evt_1",
            )
        )
    assert asyncio.run(fetch_payment(db, bar_id, payment["id"])) == payment
    assert _order(db, order_id)["payment_status"] == "unpaid"
    assert _order(db, order_id)["updated_at"] == NOW
    assert _count(db, "payment_events") == 1


class _SkipFetchOneDB:
    """Delegate to a real DB, hiding matching ``fetch_one`` pre-checks once each."""

    def __init__(self, inner: LocalDatabase, skip_substrings: tuple[str, ...] = ()) -> None:
        self._inner = inner
        self._skips = list(skip_substrings)

    async def fetch_all(self, sql, params=()):
        return await self._inner.fetch_all(sql, params)

    async def fetch_one(self, sql, params=()):
        for i, needle in enumerate(self._skips):
            if needle in sql:
                del self._skips[i]
                return None
        return await self._inner.fetch_one(sql, params)

    async def execute(self, sql, params=()):
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements):
        await self._inner.execute_many(statements)

    async def batch(self, statements):
        await self._inner.batch(statements)


def test_create_payment_repeat_after_transition_returns_existing(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    for status in ("paid", "comped", "void"):
        _insert_order(db, f"order-{status}", "bar-1")
        payment = asyncio.run(
            create_payment(db, "bar-1", f"order-{status}", idempotency_key=f"key-{status}", now=NOW)
        )
        moved = asyncio.run(
            transition_payment(
                db, "bar-1", payment["id"], status, provider_event_id=f"evt-{status}"
            )
        )
        repeat = asyncio.run(
            create_payment(
                db, "bar-1", f"order-{status}", idempotency_key=f"key-{status}", now=NOW
            )
        )
        assert repeat == moved
        assert repeat["status"] == status
        events = asyncio.run(fetch_payment_events(db, "bar-1", payment["id"]))
        assert [event["status"] for event in events] == ["unpaid", status]

        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                create_payment(db, "bar-1", f"order-{status}", idempotency_key="   ")
            )
        _assert_error(exc, 422, "Idempotency key is required")

        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                create_payment(db, "bar-1", f"order-{status}", idempotency_key="other-key")
            )
        _assert_error(exc, 409, "Payment already exists")


def test_create_payment_translates_insert_conflicts(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    for i in range(1, 5):
        _insert_order(db, f"order-{i}", "bar-1")
    first = asyncio.run(
        create_payment(
            db,
            "bar-1",
            "order-1",
            idempotency_key="key-1",
            provider="stripe",
            provider_payment_id="pp_1",
            provider_checkout_session_id="cs_1",
        )
    )

    # Concurrent retry with the same key and order: pre-checks miss, insert conflicts.
    raced = _SkipFetchOneDB(
        db,
        (
            "AND idempotency_key = ?",
            "SELECT id FROM payments WHERE bar_id = ? AND order_id = ?",
        ),
    )
    assert (
        asyncio.run(
            create_payment(raced, "bar-1", "order-1", idempotency_key="key-1")
        )
        == first
    )
    assert _count(db, "payments") == 1
    assert _count(db, "payment_events") == 1

    # Concurrent create for another order with the same key.
    raced = _SkipFetchOneDB(db, ("AND idempotency_key = ?",))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(create_payment(raced, "bar-1", "order-2", idempotency_key="key-1"))
    _assert_error(exc, 409, "Idempotency key conflict")

    # Concurrent create for the same order with a different key.
    raced = _SkipFetchOneDB(
        db, ("SELECT id FROM payments WHERE bar_id = ? AND order_id = ?",)
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(create_payment(raced, "bar-1", "order-1", idempotency_key="key-2"))
    _assert_error(exc, 409, "Payment already exists")

    # Deterministic duplicate provider identifiers fail the unique indexes.
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            create_payment(
                db,
                "bar-1",
                "order-2",
                idempotency_key="key-provider-payment",
                provider="stripe",
                provider_payment_id="pp_1",
            )
        )
    _assert_error(exc, 409, "Payment conflict")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            create_payment(
                db,
                "bar-1",
                "order-3",
                idempotency_key="key-checkout",
                provider="stripe",
                provider_checkout_session_id="cs_1",
            )
        )
    _assert_error(exc, 409, "Payment conflict")

    assert _count(db, "payments") == 1
    assert _count(db, "payment_events") == 1


def test_transition_preserves_existing_provider_ids(db: LocalDatabase) -> None:
    bar_id, _, _ = _payment_deps(db)
    _insert_order(db, "order-preserve", bar_id)
    payment = asyncio.run(
        create_payment(
            db,
            bar_id,
            "order-preserve",
            idempotency_key="key-preserve",
            provider="stripe",
            provider_payment_id="pp_keep",
            provider_checkout_session_id="cs_keep",
            now=NOW,
        )
    )
    updated = asyncio.run(transition_payment(db, bar_id, payment["id"], "paid"))
    assert updated["provider_payment_id"] == "pp_keep"
    assert updated["provider_checkout_session_id"] == "cs_keep"


def test_transition_maps_provider_id_conflicts_to_409(db: LocalDatabase) -> None:
    bar_id, order_id, payment = _payment_deps(db)
    _insert_order(db, "order-2", bar_id)
    other = asyncio.run(
        create_payment(db, bar_id, "order-2", idempotency_key="key-2", now=NOW)
    )
    asyncio.run(
        transition_payment(
            db,
            bar_id,
            payment["id"],
            "paid",
            provider_payment_id="pp_dup",
            provider_checkout_session_id="cs_dup",
        )
    )
    before_other = asyncio.run(fetch_payment(db, bar_id, other["id"]))
    before_order = _order(db, "order-2")
    before_events = asyncio.run(fetch_payment_events(db, bar_id, other["id"]))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            transition_payment(db, bar_id, other["id"], "paid", provider_payment_id="pp_dup")
        )
    _assert_error(exc, 409, "Payment conflict")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            transition_payment(
                db,
                bar_id,
                other["id"],
                "paid",
                provider_checkout_session_id="cs_dup",
            )
        )
    _assert_error(exc, 409, "Payment conflict")
    assert asyncio.run(fetch_payment(db, bar_id, other["id"])) == before_other
    assert _order(db, "order-2") == before_order
    assert asyncio.run(fetch_payment_events(db, bar_id, other["id"])) == before_events


def _fake_request(env: object | None = None) -> Request:
    scope: dict[str, object] = {"type": "http"}
    if env is not None:
        scope["env"] = env
    return Request(scope)  # type: ignore[arg-type]


@pytest.fixture
def clean_payment_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in ("PAYMENT_PROVIDER", "PAYMENT_PROVIDER_SECRET", "HOMEBAR_LOCAL_DB"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_payment_seam_reads_worker_binding_and_requires_secret(
    clean_payment_env: pytest.MonkeyPatch,
) -> None:
    monkeypatch = clean_payment_env
    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", "process-secret")
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/local.db")

    binding = SimpleNamespace(
        PAYMENT_PROVIDER="  StUb  ",
        PAYMENT_PROVIDER_SECRET="binding-secret",
        HOMEBAR_LOCAL_DB="/tmp/binding-local.db",
    )
    request = _fake_request(binding)
    provider = resolve_payment_provider(request)
    assert isinstance(provider, StubPaymentProvider)
    assert provider.name == "stub"
    assert provider.secret == "binding-secret"
    assert provider.is_configured() is True
    assert payments_configured(request) is True

    # Missing binding values fall back to the process environment.
    process_env = resolve_payment_provider(_fake_request())
    assert isinstance(process_env, StubPaymentProvider)
    assert process_env.secret == "process-secret"

    # Empty binding values also fall back to the process environment.
    partial_binding = _fake_request(
        SimpleNamespace(PAYMENT_PROVIDER="stub", PAYMENT_PROVIDER_SECRET="")
    )
    fallback = resolve_payment_provider(partial_binding)
    assert isinstance(fallback, StubPaymentProvider)
    assert fallback.secret == "process-secret"

    # An unknown provider binding overrides the valid process env and fails closed.
    assert resolve_payment_provider(
        _fake_request(SimpleNamespace(PAYMENT_PROVIDER="unknown"))
    ) is None

    # No secret anywhere: no provider and readiness false.
    monkeypatch.delenv("PAYMENT_PROVIDER_SECRET")
    assert resolve_payment_provider(
        _fake_request(SimpleNamespace(PAYMENT_PROVIDER="stub"))
    ) is None
    assert payments_configured(
        _fake_request(SimpleNamespace(PAYMENT_PROVIDER="stub"))
    ) is False

    # Whitespace-only secrets are treated as unset.
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", "   ")
    assert payments_configured(
        _fake_request(SimpleNamespace(PAYMENT_PROVIDER="stub"))
    ) is False


def test_payment_seam_fails_closed_for_missing_unknown_or_non_local_provider(
    clean_payment_env: pytest.MonkeyPatch,
) -> None:
    monkeypatch = clean_payment_env
    binding = SimpleNamespace(PAYMENT_PROVIDER="stub", PAYMENT_PROVIDER_SECRET="secret")
    # Without HOMEBAR_LOCAL_DB (production/default), the stub is never resolved.
    assert resolve_payment_provider(_fake_request(binding)) is None
    assert payments_configured(_fake_request(binding)) is False

    monkeypatch.setenv("HOMEBAR_LOCAL_DB", ":memory:")

    for binding in (
        SimpleNamespace(PAYMENT_PROVIDER_SECRET="secret"),  # missing name
        SimpleNamespace(PAYMENT_PROVIDER="", PAYMENT_PROVIDER_SECRET="secret"),
        SimpleNamespace(PAYMENT_PROVIDER="   ", PAYMENT_PROVIDER_SECRET="secret"),
        SimpleNamespace(PAYMENT_PROVIDER="stripe", PAYMENT_PROVIDER_SECRET="secret"),
        SimpleNamespace(PAYMENT_PROVIDER="stub2", PAYMENT_PROVIDER_SECRET="secret"),
        SimpleNamespace(PAYMENT_PROVIDER="stub"),
        SimpleNamespace(PAYMENT_PROVIDER="stub", PAYMENT_PROVIDER_SECRET=""),
    ):
        request = _fake_request(binding)
        assert resolve_payment_provider(request) is None
        assert payments_configured(request) is False

    assert resolve_payment_provider(_fake_request()) is None
    assert payments_configured(_fake_request()) is False

    configured = _fake_request(
        SimpleNamespace(PAYMENT_PROVIDER=" STUB ", PAYMENT_PROVIDER_SECRET="secret")
    )
    provider = resolve_payment_provider(configured)
    assert isinstance(provider, StubPaymentProvider)
    assert payments_configured(configured) is True


def test_stub_provider_repr_is_secret_free_and_checkout_has_no_side_effects(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "sk_test_do_not_leak_12345"
    provider = StubPaymentProvider(secret=secret)
    assert provider.name == "stub"
    assert provider.is_configured() is True
    assert StubPaymentProvider().is_configured() is False
    assert StubPaymentProvider(secret="").is_configured() is False

    rendered = repr(provider)
    assert secret not in rendered
    assert "secret" not in rendered
    assert "name='stub'" in rendered

    with caplog.at_level(logging.DEBUG):
        first = provider.create_checkout(order_id="order-1", total_cents=2400, currency="USD")
        second = provider.create_checkout(order_id="order-1", total_cents=2400, currency="USD")
    assert first == second
    assert first.startswith("stub://checkout/")
    assert "order-1" in first and "2400" in first and "USD" in first
    assert secret not in first
    assert not caplog.records


def test_transition_payment_lost_race_leaves_winner_state_unchanged(
    db: LocalDatabase,
) -> None:
    bar_id, order_id, payment = _payment_deps(db)

    class _RaceAfterReadDB:
        def __init__(self, inner: LocalDatabase) -> None:
            self._inner = inner
            self._raced = False

        async def fetch_one(self, sql, params=()):
            row = await self._inner.fetch_one(sql, params)
            if (
                not self._raced
                and sql.startswith("SELECT id, bar_id, order_id, amount_cents, currency, status")
            ):
                self._raced = True
                await self._inner.execute(
                    "UPDATE payments SET status = 'paid', updated_at = ? "
                    "WHERE id = ? AND bar_id = ?",
                    ("2026-12-27T12:02:00Z", payment["id"], bar_id),
                )
                await self._inner.execute(
                    "UPDATE orders SET payment_status = 'paid', updated_at = ? "
                    "WHERE id = ? AND bar_id = ?",
                    ("2026-12-27T12:02:00Z", order_id, bar_id),
                )
                await self._inner.execute(
                    "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
                    "provider_event_id, created_at) VALUES ('winner-event', ?, ?, 'paid', "
                    "'system', NULL, ?)",
                    (bar_id, payment["id"], "2026-12-27T12:02:00Z"),
                )
            return row

        async def fetch_all(self, sql, params=()):
            return await self._inner.fetch_all(sql, params)

        async def execute(self, sql, params=()):
            return await self._inner.execute(sql, params)

        async def execute_many(self, statements):
            await self._inner.execute_many(statements)

        async def batch(self, statements):
            await self._inner.batch(statements)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            transition_payment(_RaceAfterReadDB(db), bar_id, payment["id"], "paid")
        )
    _assert_error(exc, 409, "Invalid payment transition")
    winner = asyncio.run(fetch_payment(db, bar_id, payment["id"]))
    assert winner is not None and winner["status"] == "paid"
    assert _order(db, order_id)["payment_status"] == "paid"
    events = asyncio.run(fetch_payment_events(db, bar_id, payment["id"]))
    assert [event["status"] for event in events] == ["unpaid", "paid"]
    assert events[1]["id"] == "winner-event"


def test_transition_payment_duplicate_provider_event_race_fallback(db: LocalDatabase) -> None:
    bar_id, order_id, payment = _payment_deps(db)
    _insert_order(db, "order-2", bar_id)
    other = asyncio.run(
        create_payment(db, bar_id, "order-2", idempotency_key="key-2", now=NOW)
    )
    asyncio.run(
        transition_payment(db, bar_id, payment["id"], "paid", provider_event_id="evt-race")
    )
    before_payment = asyncio.run(fetch_payment(db, bar_id, other["id"]))
    before_order = _order(db, "order-2")
    before_events = asyncio.run(fetch_payment_events(db, bar_id, other["id"]))

    raced = _SkipFetchOneDB(
        db, ("FROM payment_events WHERE bar_id = ? AND provider_event_id = ?",)
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            transition_payment(
                raced, bar_id, other["id"], "paid", provider_event_id="evt-race"
            )
        )
    _assert_error(exc, 409, "Duplicate provider event")
    assert raced._skips == []
    assert asyncio.run(fetch_payment(db, bar_id, other["id"])) == before_payment
    assert _order(db, "order-2") == before_order
    assert asyncio.run(fetch_payment_events(db, bar_id, other["id"])) == before_events
    assert _order(db, order_id)["payment_status"] == "paid"
