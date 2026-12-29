from __future__ import annotations

import ast
import asyncio
import contextlib
import json
import logging
import re
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from local_db import LocalDatabase
from payments import (
    ALLOWED_PAYMENT_TRANSITIONS,
    PAYMENT_STATUSES,
    PAYMENT_TO_ORDER_STATUS,
    PaymentConfigError,
    PaymentProviderError,
    StripeProvider,
    StubPaymentProvider,
    create_payment,
    fetch_order_payment_states,
    fetch_payment,
    fetch_payment_events,
    fetch_payment_for_order,
    map_provider_session_status,
    payments_configured,
    payments_kill_switch_active,
    reconcile_processing_sessions,
    resolve_payment_provider,
    resolve_payments_reconcile_minutes,
    retry_pending_expires,
    run_scheduled_payments,
    transition_payment,
    validate_public_base_url,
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
    provider: str = "stub",
    provider_session_id: str | None = None,
    amount_cents: int = 2400,
    currency: str = "USD",
    status: str = "open",
    checkout_url: str | None = "https://checkout.example/session",
    expires_at: str | None = "2099-01-01T00:00:00Z",
    created_at: str = NOW,
    provider_expire_pending: int = 0,
    expire_attempts: int = 0,
    expire_next_attempt_at: str | None = None,
    expire_first_failed_at: str | None = None,
    expire_last_error_code: str | None = None,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO payment_sessions (id, bar_id, order_id, provider, "
            "provider_session_id, amount_cents, currency, status, "
            "provider_expire_pending, expire_attempts, expire_next_attempt_at, "
            "expire_first_failed_at, expire_last_error_code, create_claim_token, "
            "checkout_url, expires_at, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                bar_id,
                order_id,
                provider,
                provider_session_id,
                amount_cents,
                currency,
                status,
                provider_expire_pending,
                expire_attempts,
                expire_next_attempt_at,
                expire_first_failed_at,
                expire_last_error_code,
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
    for name in (
        "PAYMENT_PROVIDER",
        "PAYMENT_PROVIDER_SECRET",
        "STRIPE_SECRET_KEY",
        "STRIPE_WEBHOOK_SECRET",
        "PAYMENTS_KILL_SWITCH",
        "PAYMENTS_RECONCILE_MINUTES",
        "PUBLIC_BASE_URL",
        "HOMEBAR_LOCAL_DB",
    ):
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

    kwargs = {
        "order_id": "order-1",
        "amount_cents": 2400,
        "currency": "USD",
        "idempotency_key": "checkout:order-1:ps-1",
        "success_url": "https://bar.example/orders/order-1",
        "cancel_url": "https://bar.example/orders/order-1",
        "metadata": {"order_id": "order-1", "payment_session_id": "ps-1"},
    }
    with caplog.at_level(logging.DEBUG):
        first = provider.create_checkout(payment_session_id="ps-1", **kwargs)
        retry = provider.create_checkout(payment_session_id="ps-1", **kwargs)
        second = provider.create_checkout(
            payment_session_id="ps-2",
            **{**kwargs, "idempotency_key": "checkout:order-1:ps-2"},
        )
    assert first == retry
    assert set(first) == {"provider_session_id", "checkout_url", "expires_at"}
    assert first["provider_session_id"] == "stub_cs_ps-1"
    assert second["provider_session_id"] == "stub_cs_ps-2"
    assert first["provider_session_id"] != second["provider_session_id"]
    assert first["checkout_url"] == "stub://checkout/ps-1"
    assert second["checkout_url"] == "stub://checkout/ps-2"
    assert first["expires_at"].endswith("Z")
    assert secret not in repr(first)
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


def _session_row(db: LocalDatabase, session_id: str) -> dict:
    row = asyncio.run(
        db.fetch_one("SELECT * FROM payment_sessions WHERE id = ?", (session_id,))
    )
    assert row is not None
    return row


def _review_rows(db: LocalDatabase, *, source: str) -> list[dict]:
    return asyncio.run(
        db.fetch_all(
            "SELECT * FROM payment_review_events WHERE source = ? ORDER BY created_at",
            (source,),
        )
    )


def test_stripe_provider_resolution_requires_secrets_and_public_base_url(
    clean_payment_env: pytest.MonkeyPatch,
) -> None:
    monkeypatch = clean_payment_env
    monkeypatch.setenv("PAYMENT_PROVIDER", "stripe")
    assert resolve_payment_provider(_fake_request()) is None
    assert payments_configured(_fake_request()) is False

    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_secret")
    assert resolve_payment_provider(_fake_request()) is None
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test_secret")
    assert resolve_payment_provider(_fake_request()) is None

    for invalid in (
        "",
        "not-a-url",
        "ftp://bar.example",
        "https://bar.example/path",
        "https://bar.example?x=1",
        "https://user:pass@bar.example",
        "https://bar.example#frag",
    ):
        monkeypatch.setenv("PUBLIC_BASE_URL", invalid)
        assert resolve_payment_provider(_fake_request()) is None
        assert payments_configured(_fake_request()) is False

    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bar.example/")
    provider = resolve_payment_provider(_fake_request())
    assert isinstance(provider, StripeProvider)
    assert provider.name == "stripe"
    assert provider.public_base_url == "https://bar.example"
    assert provider.is_configured() is True
    assert payments_configured(_fake_request()) is True
    rendered = repr(provider)
    assert "sk_test_secret" not in rendered
    assert "whsec_test_secret" not in rendered

    binding = SimpleNamespace(
        PAYMENT_PROVIDER=" STRIPE ",
        STRIPE_SECRET_KEY="sk_binding",
        STRIPE_WEBHOOK_SECRET="whsec_binding",
        PUBLIC_BASE_URL="http://localhost:8100",
    )
    bound = resolve_payment_provider(_fake_request(binding))
    assert isinstance(bound, StripeProvider)
    assert bound.public_base_url == "http://localhost:8100"


def test_public_base_url_and_kill_switch_and_reconcile_minutes(
    clean_payment_env: pytest.MonkeyPatch,
) -> None:
    monkeypatch = clean_payment_env
    assert validate_public_base_url("https://ok.example:8443") == "https://ok.example:8443"
    assert validate_public_base_url("https://ok.example/") == "https://ok.example"
    assert validate_public_base_url("https://[bad") is None
    assert validate_public_base_url("https://ok.example:99999") is None

    assert payments_kill_switch_active(_fake_request()) is False
    for value in ("0", "false", "off", "no"):
        monkeypatch.setenv("PAYMENTS_KILL_SWITCH", value)
        assert payments_kill_switch_active(_fake_request()) is False
    for value in ("1", "true", "yes", "unexpected"):
        monkeypatch.setenv("PAYMENTS_KILL_SWITCH", value)
        assert payments_kill_switch_active(_fake_request()) is True

    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", "stub-secret")
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", ":memory:")
    monkeypatch.setenv("PAYMENTS_KILL_SWITCH", "1")
    assert resolve_payment_provider(_fake_request()) is not None
    assert payments_configured(_fake_request()) is False
    monkeypatch.setenv("PAYMENTS_KILL_SWITCH", "0")
    assert payments_configured(_fake_request()) is True

    assert resolve_payments_reconcile_minutes(_fake_request()) == 15
    monkeypatch.setenv("PAYMENTS_RECONCILE_MINUTES", "5")
    assert resolve_payments_reconcile_minutes(_fake_request()) == 5
    for invalid in ("0", "-1", "abc", "1441"):
        monkeypatch.setenv("PAYMENTS_RECONCILE_MINUTES", invalid)
        with pytest.raises(PaymentConfigError):
            resolve_payments_reconcile_minutes(_fake_request())


def test_stub_provider_expire_and_retrieve_contract() -> None:
    provider = StubPaymentProvider(secret="stub-secret")
    created = provider.create_checkout(
        order_id="order-1",
        payment_session_id="ps-1",
        amount_cents=2400,
        currency="usd",
        idempotency_key="checkout:order-1:ps-1",
        success_url="https://bar.example/s",
        cancel_url="https://bar.example/c",
        metadata={"payment_session_id": "ps-1"},
    )
    retrieved = provider.retrieve_session(created["provider_session_id"])
    assert retrieved == {
        "status": "open",
        "payment_status": "unpaid",
        "payment_intent_status": None,
        "amount_cents": 2400,
        "currency": "USD",
    }
    assert provider.expire_session(created["provider_session_id"]) is None
    expired = provider.retrieve_session(created["provider_session_id"])
    assert expired["status"] == "expired"
    assert expired["payment_status"] == "unpaid"
    assert expired["payment_intent_status"] == "canceled"
    with pytest.raises(PaymentProviderError) as exc:
        provider.expire_session("stub_cs_missing")
    assert exc.value.status_code == 404
    with pytest.raises(PaymentProviderError) as missing:
        provider.retrieve_session("stub_cs_missing")
    assert missing.value.status_code == 404


def test_stripe_provider_extended_contract_with_injected_transport() -> None:
    requests: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        requests.append((method, url, headers, body))
        if method == "POST" and url.endswith("/v1/checkout/sessions"):
            payload = body.decode() if body else ""
            session_key = "attempt1" if "payment_session_id%5D=ps-1" in payload else "attempt2"
            return (
                200,
                json.dumps(
                    {
                        "id": f"cs_test_{session_key}",
                        "url": f"https://checkout.stripe.test/{session_key}",
                        "expires_at": 1767225600,
                    }
                ).encode(),
            )
        if url.endswith("/expire"):
            return 200, b'{"id": "cs_test_attempt1", "status": "expired"}'
        return (
            200,
            json.dumps(
                {
                    "status": "complete",
                    "payment_status": "paid",
                    "payment_intent": {"status": "succeeded"},
                    "amount_total": 2400,
                    "currency": "usd",
                }
            ).encode(),
        )

    provider = StripeProvider(
        secret_key="sk_test_secret",
        webhook_secret="whsec_test_secret",
        public_base_url="https://bar.example",
        transport=transport,
    )
    kwargs = {
        "order_id": "order-1",
        "amount_cents": 2400,
        "currency": "USD",
        "success_url": "https://bar.example/orders/order-1",
        "cancel_url": "https://bar.example/orders/order-1",
        "metadata": {"source": "test"},
    }
    first = provider.create_checkout(
        payment_session_id="ps-1",
        idempotency_key="checkout:order-1:ps-1",
        **kwargs,
    )
    second = provider.create_checkout(
        payment_session_id="ps-2",
        idempotency_key="checkout:order-1:ps-2",
        **kwargs,
    )
    assert first["provider_session_id"] != second["provider_session_id"]
    assert first["checkout_url"].startswith("https://checkout.stripe.test/")
    assert first["expires_at"] == "2026-01-01T00:00:00Z"

    create_method, create_url, create_headers, create_body = requests[0]
    assert create_method == "POST"
    assert create_url == "https://api.stripe.com/v1/checkout/sessions"
    assert create_headers["Authorization"] == "Bearer sk_test_secret"
    assert create_headers["Idempotency-Key"] == "checkout:order-1:ps-1"
    form = parse_qs(create_body.decode() if create_body else "")
    assert form["mode"] == ["payment"]
    assert form["line_items[0][price_data][unit_amount]"] == ["2400"]
    assert form["line_items[0][price_data][currency]"] == ["usd"]
    assert form["metadata[order_id]"] == ["order-1"]
    assert form["metadata[payment_session_id]"] == ["ps-1"]
    assert form["metadata[source]"] == ["test"]

    retrieved = provider.retrieve_session("cs_test_attempt1")
    assert retrieved == {
        "status": "complete",
        "payment_status": "paid",
        "payment_intent_status": "succeeded",
        "amount_cents": 2400,
        "currency": "USD",
    }
    assert requests[-1][0] == "GET"
    assert requests[-1][1] == (
        "https://api.stripe.com/v1/checkout/sessions/cs_test_attempt1"
        "?expand%5B%5D=payment_intent"
    )
    assert provider.expire_session("cs_test_attempt1") is None
    assert requests[-1][0] == "POST"
    assert requests[-1][1] == "https://api.stripe.com/v1/checkout/sessions/cs_test_attempt1/expire"
    assert "sk_test_secret" not in repr(provider)
    assert "whsec_test_secret" not in repr(provider)


def test_stripe_provider_errors_are_sanitized_and_classified() -> None:
    secret = "sk_test_never_leak"
    responses = [
        (400, b'{"error": {"code": "invalid_request_error", "message": "bad"}}'),
        (500, b'{"error": {"type": "api_error"}}'),
    ]

    def transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        return responses.pop(0)

    provider = StripeProvider(
        secret_key=secret,
        webhook_secret="whsec_never_leak",
        public_base_url="https://bar.example",
        transport=transport,
    )
    with pytest.raises(PaymentProviderError) as bad:
        provider.expire_session("cs_1")
    assert bad.value.status_code == 400
    assert bad.value.code == "invalid_request_error"
    assert bad.value.retryable is False
    assert secret not in str(bad.value)
    with pytest.raises(PaymentProviderError) as server:
        provider.expire_session("cs_1")
    assert server.value.status_code == 500
    assert server.value.retryable is True
    assert secret not in str(server.value)

    def failing_transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        raise TimeoutError("timed out with secret maybe")

    network_provider = StripeProvider(
        secret_key=secret,
        webhook_secret="whsec_never_leak",
        public_base_url="https://bar.example",
        transport=failing_transport,
    )
    with pytest.raises(PaymentProviderError) as network:
        network_provider.retrieve_session("cs_1")
    assert network.value.retryable is True
    assert network.value.code == "network_error"
    assert "secret" not in str(network.value)


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (
            {
                "status": "complete",
                "payment_status": "paid",
                "payment_intent_status": None,
            },
            "success",
        ),
        (
            {
                "status": "complete",
                "payment_status": "unpaid",
                "payment_intent_status": "succeeded",
            },
            "success",
        ),
        (
            {
                "status": "expired",
                "payment_status": "unpaid",
                "payment_intent_status": None,
            },
            "expired",
        ),
        (
            {
                "status": "complete",
                "payment_status": "unpaid",
                "payment_intent_status": "canceled",
            },
            "failed",
        ),
        (
            {
                "status": "complete",
                "payment_status": "unpaid",
                "payment_intent_status": "requires_payment_method",
            },
            "failed",
        ),
        (
            {
                "status": "complete",
                "payment_status": "unpaid",
                "payment_intent_status": "processing",
            },
            "processing",
        ),
        (
            {
                "status": "open",
                "payment_status": "unpaid",
                "payment_intent_status": "requires_action",
            },
            "processing",
        ),
        (
            {
                "status": "complete",
                "payment_status": "unpaid",
                "payment_intent_status": "requires_confirmation",
            },
            "processing",
        ),
        ({"status": "weird", "payment_status": "paid"}, "ambiguous"),
    ],
)
def test_map_provider_session_status(result: dict, expected: str) -> None:
    assert map_provider_session_status(result) == expected


class _FakeProvider:
    def __init__(
        self,
        *,
        name: str = "stub",
        expire_error: BaseException | None = None,
        retrieve_result: dict | None = None,
        retrieve_error: BaseException | None = None,
    ) -> None:
        self.name = name
        self.expire_error = expire_error
        self.retrieve_result = retrieve_result
        self.retrieve_error = retrieve_error
        self.expire_calls: list[str] = []
        self.retrieve_calls: list[str] = []

    def is_configured(self) -> bool:
        return True

    def expire_session(self, provider_session_id: str) -> None:
        self.expire_calls.append(provider_session_id)
        if self.expire_error is not None:
            raise self.expire_error

    def retrieve_session(self, provider_session_id: str) -> dict:
        self.retrieve_calls.append(provider_session_id)
        if self.retrieve_error is not None:
            raise self.retrieve_error
        assert self.retrieve_result is not None
        return self.retrieve_result


def _expire_fixture(db: LocalDatabase, *, status: str = "cancelled") -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-1", "bar-1")
    _insert_session(
        db,
        "ps-1",
        "bar-1",
        "order-1",
        status=status,
        provider_session_id="stub_cs_ps-1",
        provider_expire_pending=1,
        expire_next_attempt_at=NOW,
    )


@pytest.mark.parametrize(
    "error",
    [None, PaymentProviderError("gone", status_code=404, retryable=False)],
)
def test_expire_maintenance_success_or_404_clears_without_review(
    db: LocalDatabase, error: PaymentProviderError | None
) -> None:
    _expire_fixture(db)
    provider = _FakeProvider(expire_error=error)
    counts = asyncio.run(retry_pending_expires(db, provider, now=NOW))
    assert counts["cleared"] == 1
    assert provider.expire_calls == ["stub_cs_ps-1"]
    row = _session_row(db, "ps-1")
    assert row["provider_expire_pending"] == 0
    assert row["expire_next_attempt_at"] is None
    assert row["expire_first_failed_at"] is None
    assert row["expire_last_error_code"] is None
    assert _review_rows(db, source="expire") == []


def test_expire_maintenance_non_retryable_400_clears_and_reviews(
    db: LocalDatabase,
) -> None:
    _expire_fixture(db)
    provider = _FakeProvider(
        expire_error=PaymentProviderError(
            "bad", status_code=400, code="invalid_session", retryable=False
        )
    )
    counts = asyncio.run(retry_pending_expires(db, provider, now=NOW))
    assert counts["review"] == 1
    row = _session_row(db, "ps-1")
    assert row["provider_expire_pending"] == 0
    assert row["expire_next_attempt_at"] is None
    assert row["expire_first_failed_at"] is None
    assert row["expire_last_error_code"] == "invalid_session"
    reviews = _review_rows(db, source="expire")
    assert len(reviews) == 1
    assert reviews[0]["reason"] == "expire_failure"
    assert reviews[0]["order_id"] == "order-1"
    assert reviews[0]["payment_session_id"] == "ps-1"
    assert "invalid_session" in reviews[0]["detail"]


def test_expire_maintenance_retryable_failures_backoff_and_cap(
    db: LocalDatabase,
) -> None:
    _expire_fixture(db)
    provider = _FakeProvider(
        expire_error=PaymentProviderError("busy", status_code=500, retryable=True)
    )
    first = asyncio.run(retry_pending_expires(db, provider, now=NOW))
    assert first["retrying"] == 1
    row = _session_row(db, "ps-1")
    assert row["provider_expire_pending"] == 1
    assert row["expire_attempts"] == 1
    assert row["expire_next_attempt_at"] == "2026-12-27T12:02:00Z"
    assert row["expire_first_failed_at"] == NOW
    assert row["expire_last_error_code"] == "http_500"
    assert _review_rows(db, source="expire") == []

    early = asyncio.run(retry_pending_expires(db, provider, now="2026-12-27T12:01:00Z"))
    assert early["checked"] == 0
    assert len(provider.expire_calls) == 1

    second = asyncio.run(retry_pending_expires(db, provider, now="2026-12-27T12:02:00Z"))
    assert second["retrying"] == 1
    row = _session_row(db, "ps-1")
    assert row["expire_attempts"] == 2
    assert row["expire_next_attempt_at"] == "2026-12-27T12:06:00Z"
    assert row["expire_first_failed_at"] == NOW

    asyncio.run(
        db.execute(
            "UPDATE payment_sessions SET expire_attempts = 7, "
            "expire_next_attempt_at = ? WHERE id = 'ps-1'",
            (NOW,),
        )
    )
    capped = asyncio.run(retry_pending_expires(db, provider, now=NOW))
    assert capped["review"] == 1
    row = _session_row(db, "ps-1")
    assert row["provider_expire_pending"] == 0
    assert row["expire_next_attempt_at"] is None
    assert row["expire_first_failed_at"] is None
    assert len(_review_rows(db, source="expire")) == 1


def test_expire_maintenance_24_hour_cap_and_never_expires_succeeded(
    db: LocalDatabase,
) -> None:
    _expire_fixture(db)
    asyncio.run(
        db.execute(
            "UPDATE payment_sessions SET expire_first_failed_at = ? WHERE id = 'ps-1'",
            ("2026-12-26T11:59:59Z",),
        )
    )
    provider = _FakeProvider(
        expire_error=PaymentProviderError("busy", status_code=503, retryable=True)
    )
    counts = asyncio.run(retry_pending_expires(db, provider, now=NOW))
    assert counts["review"] == 1
    row = _session_row(db, "ps-1")
    assert row["provider_expire_pending"] == 0
    assert len(_review_rows(db, source="expire")) == 1

    _insert_order(db, "order-2", "bar-1")
    _insert_session(
        db,
        "ps-2",
        "bar-1",
        "order-2",
        status="succeeded",
        provider_session_id="stub_cs_ps-2",
        provider_expire_pending=1,
        expire_next_attempt_at=NOW,
    )
    provider2 = _FakeProvider()
    asyncio.run(retry_pending_expires(db, provider2, now=NOW))
    assert provider2.expire_calls == []
    assert _session_row(db, "ps-2")["provider_expire_pending"] == 1


def _reconcile_fixture(db: LocalDatabase, *, ledger: bool = True) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-1", "bar-1")
    if ledger:
        _insert_payment(db, "payment-1", "bar-1", "order-1", amount_cents=2400, currency="USD")
    _insert_session(
        db,
        "ps-1",
        "bar-1",
        "order-1",
        status="processing",
        provider_session_id="stub_cs_ps-1",
        amount_cents=2400,
        currency="USD",
        created_at="2026-12-27T11:00:00Z",
    )


def test_reconcile_processing_success_applies_guarded_settlement_and_is_idempotent(
    db: LocalDatabase,
) -> None:
    _reconcile_fixture(db)
    provider = _FakeProvider(
        retrieve_result={
            "status": "complete",
            "payment_status": "paid",
            "payment_intent_status": "succeeded",
            "amount_cents": 2400,
            "currency": "usd",
        }
    )
    counts = asyncio.run(
        reconcile_processing_sessions(db, provider, now=NOW, reconcile_minutes=15)
    )
    assert counts["succeeded"] == 1
    assert provider.retrieve_calls == ["stub_cs_ps-1"]
    session = _session_row(db, "ps-1")
    assert session["status"] == "succeeded"
    assert session["paid_at"] == NOW
    assert _order(db, "order-1")["payment_status"] == "paid"
    ledger = asyncio.run(db.fetch_one("SELECT * FROM payments WHERE id = 'payment-1'"))
    assert ledger is not None and ledger["status"] == "paid"
    assert _count(db, "payment_events") == 1
    assert _review_rows(db, source="reconcile") == []

    again = asyncio.run(
        reconcile_processing_sessions(db, provider, now=NOW, reconcile_minutes=15)
    )
    assert again["checked"] == 0
    assert len(provider.retrieve_calls) == 1
    assert _count(db, "payment_events") == 1


@pytest.mark.parametrize(
    ("result", "expected_session"),
    [
        (
            {
                "status": "complete",
                "payment_status": "unpaid",
                "payment_intent_status": "canceled",
                "amount_cents": 2400,
                "currency": "USD",
            },
            "failed",
        ),
        (
            {
                "status": "expired",
                "payment_status": "unpaid",
                "payment_intent_status": None,
                "amount_cents": 2400,
                "currency": "USD",
            },
            "expired",
        ),
    ],
)
def test_reconcile_processing_failed_and_expired_keep_order_unpaid(
    db: LocalDatabase, result: dict, expected_session: str
) -> None:
    _reconcile_fixture(db)
    provider = _FakeProvider(retrieve_result=result)
    counts = asyncio.run(
        reconcile_processing_sessions(db, provider, now=NOW, reconcile_minutes=15)
    )
    assert counts[expected_session] == 1
    assert _session_row(db, "ps-1")["status"] == expected_session
    assert _order(db, "order-1")["payment_status"] == "unpaid"
    assert _review_rows(db, source="reconcile") == []


def test_reconcile_processing_still_processing_is_a_no_op(db: LocalDatabase) -> None:
    _reconcile_fixture(db)
    before = _session_row(db, "ps-1")
    provider = _FakeProvider(
        retrieve_result={
            "status": "open",
            "payment_status": "unpaid",
            "payment_intent_status": "requires_action",
            "amount_cents": 2400,
            "currency": "USD",
        }
    )
    counts = asyncio.run(
        reconcile_processing_sessions(db, provider, now=NOW, reconcile_minutes=15)
    )
    assert counts["processing"] == 1
    assert _session_row(db, "ps-1") == before
    assert _order(db, "order-1")["payment_status"] == "unpaid"
    assert _review_rows(db, source="reconcile") == []


def test_reconcile_processing_mismatch_and_ambiguity_insert_review_rows(
    db: LocalDatabase,
) -> None:
    _reconcile_fixture(db)
    before = _session_row(db, "ps-1")
    mismatch = _FakeProvider(
        retrieve_result={
            "status": "complete",
            "payment_status": "paid",
            "payment_intent_status": "succeeded",
            "amount_cents": 999,
            "currency": "USD",
        }
    )
    asyncio.run(
        reconcile_processing_sessions(db, mismatch, now=NOW, reconcile_minutes=15)
    )
    assert _session_row(db, "ps-1") == before
    reviews = _review_rows(db, source="reconcile")
    assert [row["reason"] for row in reviews] == ["amount_currency_mismatch"]

    ambiguity = _FakeProvider(
        retrieve_error=PaymentProviderError("down", status_code=503, retryable=True)
    )
    asyncio.run(
        reconcile_processing_sessions(db, ambiguity, now=NOW, reconcile_minutes=15)
    )
    reviews = _review_rows(db, source="reconcile")
    assert sorted(row["reason"] for row in reviews) == [
        "amount_currency_mismatch",
        "provider_ambiguity",
    ]
    # Replaying the same mismatch/ambiguity does not duplicate review rows.
    asyncio.run(
        reconcile_processing_sessions(db, mismatch, now=NOW, reconcile_minutes=15)
    )
    asyncio.run(
        reconcile_processing_sessions(db, ambiguity, now=NOW, reconcile_minutes=15)
    )
    assert len(_review_rows(db, source="reconcile")) == 2


def test_reconcile_skips_rows_inside_reconcile_window(db: LocalDatabase) -> None:
    _reconcile_fixture(db)
    asyncio.run(
        db.execute(
            "UPDATE payment_sessions SET updated_at = '2026-12-27T11:55:00Z' "
            "WHERE id = 'ps-1'"
        )
    )
    provider = _FakeProvider(
        retrieve_result={
            "status": "complete",
            "payment_status": "paid",
            "payment_intent_status": "succeeded",
            "amount_cents": 2400,
            "currency": "USD",
        }
    )
    counts = asyncio.run(
        reconcile_processing_sessions(db, provider, now=NOW, reconcile_minutes=15)
    )
    assert counts["checked"] == 0
    assert provider.retrieve_calls == []


def test_run_scheduled_payments_wires_env_and_fails_closed(
    db: LocalDatabase, clean_payment_env: pytest.MonkeyPatch
) -> None:
    unconfigured = SimpleNamespace(PAYMENT_PROVIDER="disabled")
    assert asyncio.run(run_scheduled_payments(unconfigured, db=db, now=NOW)) == {
        "skipped": "provider_unavailable"
    }

    stub_env = SimpleNamespace(
        PAYMENT_PROVIDER="stub",
        PAYMENT_PROVIDER_SECRET="stub-secret",
        HOMEBAR_LOCAL_DB=":memory:",
        PAYMENTS_RECONCILE_MINUTES="15",
    )
    result = asyncio.run(run_scheduled_payments(stub_env, db=db, now=NOW))
    assert result["reconcile"]["checked"] == 0
    assert result["expire"]["checked"] == 0

    bad_minutes = SimpleNamespace(
        **{**vars(stub_env), "PAYMENTS_RECONCILE_MINUTES": "nope"}
    )
    assert asyncio.run(run_scheduled_payments(bad_minutes, db=db, now=NOW)) == {
        "skipped": "invalid_reconcile_minutes"
    }


def test_worker_and_wrangler_wire_cron_scheduled_entrypoint() -> None:
    wrangler = json.loads((ROOT / "wrangler.jsonc").read_text(encoding="utf-8"))
    assert wrangler["main"] == "src/worker.py"
    assert wrangler["triggers"]["crons"] == ["*/15 * * * *"]
    worker = (ROOT / "src" / "worker.py").read_text(encoding="utf-8")
    assert "async def scheduled" in worker
    assert "run_scheduled_payments" in worker
    assert "D1Database" in worker


def test_resolved_stub_provider_keeps_state_across_resolutions(
    clean_payment_env: pytest.MonkeyPatch,
) -> None:
    monkeypatch = clean_payment_env
    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", "stub-secret")
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", ":memory:")
    request = _fake_request()
    first = resolve_payment_provider(request)
    second = resolve_payment_provider(request)
    assert isinstance(first, StubPaymentProvider)
    assert isinstance(second, StubPaymentProvider)
    assert first is not second

    kwargs = {
        "order_id": "order-resolve-1",
        "payment_session_id": "ps-resolve-1",
        "amount_cents": 2400,
        "currency": "USD",
        "idempotency_key": "checkout:resolve:1",
        "success_url": "https://bar.example/orders/order-resolve-1",
        "cancel_url": "https://bar.example/orders/order-resolve-1",
        "metadata": {"order_id": "order-resolve-1"},
    }
    created = first.create_checkout(**kwargs)
    assert second.create_checkout(**kwargs) == created
    provider_session_id = created["provider_session_id"]
    assert second.retrieve_session(provider_session_id)["status"] == "open"
    second.expire_session(provider_session_id)
    assert first.retrieve_session(provider_session_id)["status"] == "expired"


@pytest.mark.parametrize("payload", [b"not-json", b"[]"])
def test_stripe_provider_malformed_2xx_is_retryable(payload: bytes) -> None:
    provider = StripeProvider(
        secret_key="sk_test_secret",
        webhook_secret="whsec_test_secret",
        public_base_url="https://bar.example",
        transport=lambda method, url, headers, body: (200, payload),
    )
    with pytest.raises(PaymentProviderError) as exc:
        provider.retrieve_session("cs_1")
    assert exc.value.status_code == 200
    assert exc.value.code == "invalid_response"
    assert exc.value.retryable is True


def test_expire_maintenance_backs_off_on_malformed_stripe_2xx(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-1", "bar-1")
    _insert_session(
        db,
        "ps-1",
        "bar-1",
        "order-1",
        provider="stripe",
        status="cancelled",
        provider_session_id="cs_test_1",
        provider_expire_pending=1,
        expire_next_attempt_at=NOW,
    )
    provider = StripeProvider(
        secret_key="sk_test_secret",
        webhook_secret="whsec_test_secret",
        public_base_url="https://bar.example",
        transport=lambda method, url, headers, body: (200, b"{"),
    )
    counts = asyncio.run(retry_pending_expires(db, provider, now=NOW))
    assert counts["retrying"] == 1
    row = _session_row(db, "ps-1")
    assert row["provider_expire_pending"] == 1
    assert row["expire_attempts"] == 1
    assert row["expire_last_error_code"] == "invalid_response"
    assert _review_rows(db, source="expire") == []


@contextlib.contextmanager
def _redirect_server():
    hits: list[tuple[str, str | None]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            hits.append((self.path, self.headers.get("Authorization")))
            self.send_response(302)
            self.send_header("Location", "/redirect-target")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}", hits
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_stripe_transport_rejects_redirect_without_forwarding_authorization() -> None:
    secret = "sk_test_redirect_secret"
    with _redirect_server() as (base_url, hits):
        provider = StripeProvider(
            secret_key=secret,
            webhook_secret="whsec_test_secret",
            public_base_url="https://bar.example",
            api_base=base_url,
        )
        with pytest.raises(PaymentProviderError) as exc:
            provider.retrieve_session("cs_redirect")
    assert exc.value.status_code == 302
    assert exc.value.retryable is False
    assert secret not in str(exc.value)
    assert [path for path, _ in hits] == [
        "/v1/checkout/sessions/cs_redirect?expand%5B%5D=payment_intent"
    ]


def _paid_provider_result() -> dict:
    return {
        "status": "complete",
        "payment_status": "paid",
        "payment_intent_status": "succeeded",
        "amount_cents": 2400,
        "currency": "USD",
    }


@pytest.mark.parametrize(
    ("case", "expected_reason"),
    [
        ("ledger_comped", "ledger_conflict"),
        ("ledger_amount", "ledger_conflict"),
        ("ledger_currency", "ledger_conflict"),
        ("ledger_paid_event", "ledger_conflict"),
        ("order_comped_no_ledger", "late_settlement"),
        ("order_void_no_ledger", "late_settlement"),
        ("order_paid_no_ledger", "late_settlement"),
        ("order_paid_with_ledger", "ledger_conflict"),
    ],
)
def test_reconcile_settlement_guard_rejection_records_review_and_leaves_state_unchanged(
    db: LocalDatabase, case: str, expected_reason: str
) -> None:
    no_ledger_cases = {"order_comped_no_ledger", "order_void_no_ledger", "order_paid_no_ledger"}
    _reconcile_fixture(db, ledger=case not in no_ledger_cases)
    if case == "ledger_comped":
        asyncio.run(db.execute("UPDATE payments SET status = 'comped' WHERE id = 'payment-1'"))
    elif case == "ledger_amount":
        asyncio.run(
            db.execute("UPDATE payments SET amount_cents = 999 WHERE id = 'payment-1'")
        )
    elif case == "ledger_currency":
        asyncio.run(db.execute("UPDATE payments SET currency = 'EUR' WHERE id = 'payment-1'"))
    elif case == "ledger_paid_event":
        asyncio.run(
            db.execute(
                "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
                "provider_event_id, created_at) VALUES ('event-paid', 'bar-1', 'payment-1', "
                "'paid', 'system', NULL, ?)",
                (NOW,),
            )
        )
    elif case == "order_comped_no_ledger":
        asyncio.run(
            db.execute("UPDATE orders SET payment_status = 'comped' WHERE id = 'order-1'")
        )
    elif case == "order_void_no_ledger":
        asyncio.run(
            db.execute("UPDATE orders SET payment_status = 'void' WHERE id = 'order-1'")
        )
    elif case in ("order_paid_no_ledger", "order_paid_with_ledger"):
        asyncio.run(
            db.execute("UPDATE orders SET payment_status = 'paid' WHERE id = 'order-1'")
        )

    before_session = _session_row(db, "ps-1")
    before_order = _order(db, "order-1")
    before_ledger = asyncio.run(
        db.fetch_one("SELECT * FROM payments WHERE id = 'payment-1'")
    )
    before_events = _count(db, "payment_events")
    provider = _FakeProvider(retrieve_result=_paid_provider_result())

    counts = asyncio.run(
        reconcile_processing_sessions(db, provider, now=NOW, reconcile_minutes=15)
    )
    assert counts["succeeded"] == 0
    assert counts["review"] == 1
    assert _session_row(db, "ps-1") == before_session
    assert _order(db, "order-1") == before_order
    assert (
        asyncio.run(db.fetch_one("SELECT * FROM payments WHERE id = 'payment-1'"))
        == before_ledger
    )
    assert _count(db, "payment_events") == before_events
    reviews = _review_rows(db, source="reconcile")
    assert len(reviews) == 1
    assert reviews[0]["reason"] == expected_reason
    assert reviews[0]["order_id"] == "order-1"
    assert reviews[0]["payment_session_id"] == "ps-1"

    replay = asyncio.run(
        reconcile_processing_sessions(db, provider, now=NOW, reconcile_minutes=15)
    )
    assert replay["review"] == 0
    assert replay["skipped"] == 1
    assert len(_review_rows(db, source="reconcile")) == 1


@pytest.mark.parametrize("provider", [None, _FakeProvider(name="stripe")], ids=["none", "mismatch"])
def test_reconcile_reviews_provider_ambiguity_when_provider_missing_or_mismatched(
    db: LocalDatabase, provider: _FakeProvider | None
) -> None:
    _reconcile_fixture(db)
    before = _session_row(db, "ps-1")
    counts = asyncio.run(
        reconcile_processing_sessions(db, provider, now=NOW, reconcile_minutes=15)
    )
    assert counts["checked"] == 1
    assert counts["review"] == 1
    assert counts["succeeded"] == 0
    assert _session_row(db, "ps-1") == before
    if provider is not None:
        assert provider.retrieve_calls == []
    reviews = _review_rows(db, source="reconcile")
    assert [row["reason"] for row in reviews] == ["provider_ambiguity"]


def test_expire_maintenance_skips_provider_mismatch(db: LocalDatabase) -> None:
    _expire_fixture(db)
    assert asyncio.run(retry_pending_expires(db, None, now=NOW))["checked"] == 0
    provider = _FakeProvider(name="stripe")
    counts = asyncio.run(retry_pending_expires(db, provider, now=NOW))
    assert counts["checked"] == 1
    assert counts["skipped"] == 1
    assert provider.expire_calls == []
    row = _session_row(db, "ps-1")
    assert row["provider_expire_pending"] == 1
    assert _review_rows(db, source="expire") == []


class _ConcurrentSucceededDB:
    """Simulate a webhook marking the session succeeded just before the expire batch."""

    def __init__(self, inner: LocalDatabase, session_id: str) -> None:
        self._inner = inner
        self._session_id = session_id
        self._transitioned = False

    async def fetch_all(self, sql, params=()):
        return await self._inner.fetch_all(sql, params)

    async def fetch_one(self, sql, params=()):
        return await self._inner.fetch_one(sql, params)

    async def execute(self, sql, params=()):
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements):
        await self._inner.execute_many(statements)

    async def batch(self, statements):
        if not self._transitioned:
            self._transitioned = True
            await self._inner.execute(
                "UPDATE payment_sessions SET status = 'succeeded', paid_at = ? "
                "WHERE id = ?",
                (NOW, self._session_id),
            )
        await self._inner.batch(statements)


def test_table_order_payments_use_order_snapshot_and_respect_state_and_scope(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-table-payments-test.db")
    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", "stub-secret")
    monkeypatch.delenv("PAYMENTS_KILL_SWITCH", raising=False)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1, currency="CAD")
    _insert_bar(db, "bar-2", "other-bar", payments_enabled=1, currency="USD")
    asyncio.run(db.execute(
        "UPDATE bars SET price_exponent_mode='minor_units' WHERE id='bar-1'"))
    for drink_id, name, price in (("drink-1", "Poutine", 1200),
                                  ("drink-free", "Tap Water", 0)):
        asyncio.run(db.execute(
            "INSERT INTO drinks (id, bar_id, name, price_cents, is_available, "
            "created_at, updated_at) VALUES (?, 'bar-1', ?, ?, 1, ?, ?)",
            (drink_id, name, price, NOW, NOW)))
    for tid, label, token in (("table-1", "4", "qr-table-1"),
                              ("table-2", "5", "qr-table-2")):
        asyncio.run(db.execute(
            "INSERT INTO tables (id, bar_id, label, qr_token, is_active, created_at, "
            "updated_at) VALUES (?, 'bar-1', ?, ?, 1, ?, ?)",
            (tid, label, token, NOW, NOW)))

    def place(guest: str, drink_id: str = "drink-1", qty: int = 1) -> dict:
        response = client.post("/api/bars/_tables/qr-table-1/orders", json={
            "guest_token": guest,
            "items": [{"drink_id": drink_id, "quantity": qty}]})
        assert response.status_code == 201
        return response.json()

    def checkout(response_order: str, guest: str, token: str = "qr-table-1"):
        return client.post(
            f"/api/bars/_tables/{token}/orders/{response_order}/checkout-session",
            json={"guest_token": guest})

    created = place("guest-1", qty=2)
    assert (created["payment_status"], created["table_id"], created["total_cents"]) == (
        "unpaid", "table-1", 2400)
    asyncio.run(db.execute(
        "UPDATE bars SET currency='USD', price_exponent_mode='legacy_100' "
        "WHERE id='bar-1'"))
    stored = _order(db, created["id"])
    assert (stored["currency"], stored["price_exponent_mode"], stored["table_id"]) == (
        "CAD", "minor_units", "table-1")
    payment = asyncio.run(
        create_payment(db, "bar-1", created["id"], idempotency_key="table-key", now=NOW))
    assert (payment["amount_cents"], payment["currency"]) == (2400, "CAD")
    ok = checkout(created["id"], "guest-1")
    assert ok.status_code == 200
    assert (ok.json()["amount_cents"], ok.json()["currency"]) == (2400, "CAD")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(create_payment(db, "bar-2", created["id"],
            idempotency_key="other-key", now=NOW))
    _assert_error(exc, 404, "Order not found")
    comped = asyncio.run(transition_payment(db, "bar-1", payment["id"], "comped", now=NOW))
    assert comped["status"] == "comped"
    assert (_order(db, created["id"])["payment_status"], _order(db, created["id"])["table_id"]) == (
        "comped", "table-1")

    free = place("guest-free", drink_id="drink-free")
    assert (free["payment_status"], free["currency"]) == ("paid", "USD")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(create_payment(db, "bar-1", free["id"],
            idempotency_key="free-key", now=NOW))
    _assert_error(exc, 409, "Order is not unpaid")
    cancelled = place("guest-cancel")
    asyncio.run(db.execute("UPDATE orders SET status='cancelled' WHERE id=?",
        (cancelled["id"],)))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(create_payment(db, "bar-1", cancelled["id"],
            idempotency_key="cancel-key", now=NOW))
    _assert_error(exc, 409, "Order is not payable")
    assert _order(db, cancelled["id"])["payment_status"] == "unpaid"
    assert _count(db, "payments") == 1
    assert _count(db, "payment_sessions") == 1

    calls: list[str] = []
    monkeypatch.setattr(StubPaymentProvider, "create_checkout",
        lambda self, **kw: calls.append("create_checkout") or (_ for _ in ()).throw(
            AssertionError("provider must not be called")))
    asyncio.run(db.execute("UPDATE bars SET currency='XYZ' WHERE id='bar-1'"))
    unsupported = place("guest-xyz")
    assert unsupported["payment_status"] == "unpaid"
    rejected = checkout(unsupported["id"], "guest-xyz")
    assert (rejected.status_code, rejected.json()) == (422, {"detail": "Unsupported currency"})

    # Table-scoped checkout must reject ineligible states and cross-table tokens.
    saw = client.post("/api/bars/_tables/qr-table-1/orders", json={
        "guest_token": "guest-paid", "items": [{"drink_id": "drink-1", "quantity": 1}]}).json()
    for order_id, fields in (
        (created["id"], {"payment_status": "comped"}),
        (saw["id"], {"payment_status": "paid"}),
        (cancelled["id"], {}),
    ):
        for column, value in fields.items():
            asyncio.run(db.execute(f"UPDATE orders SET {column}=? WHERE id=?",
                (value, order_id)))
        blocked = checkout(order_id, {"created": "guest-1", "saw": "guest-paid",
            "cancelled": "guest-cancel"}[
                "created" if order_id == created["id"] else
                "saw" if order_id == saw["id"] else "cancelled"])
        assert blocked.status_code in (404, 409), order_id
    assert calls == []
    assert _count(db, "payments") == 1
    assert _count(db, "payment_sessions") == 1

    # Flag-off table orders stay not_required and checkout is refused.
    asyncio.run(db.execute("UPDATE bars SET payments_enabled=0, currency='USD' WHERE id='bar-1'"))
    off = place("guest-off")
    assert (off["payment_status"], off["currency"]) == ("not_required", "USD")
    off_checkout = checkout(off["id"], "guest-off")
    assert (off_checkout.status_code, off_checkout.json()) == (
        409, {"detail": "Payments are disabled"})
    assert calls == [] and _count(db, "payment_sessions") == 1

def test_expire_failure_review_gated_on_guarded_clear_matching(db: LocalDatabase) -> None:
    _expire_fixture(db)
    provider = _FakeProvider(
        expire_error=PaymentProviderError(
            "bad", status_code=400, code="invalid_session", retryable=False
        )
    )
    racing_db = _ConcurrentSucceededDB(db, "ps-1")
    counts = asyncio.run(retry_pending_expires(racing_db, provider, now=NOW))
    assert provider.expire_calls == ["stub_cs_ps-1"]
    assert counts["review"] == 0
    assert counts["skipped"] == 1
    row = _session_row(db, "ps-1")
    assert row["status"] == "succeeded"
    assert row["provider_expire_pending"] == 1
    assert _review_rows(db, source="expire") == []
