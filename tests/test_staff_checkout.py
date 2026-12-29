"""Staff walk-up checkout-session endpoint tests (issue #333, ADR 0025 slice 4)."""

from __future__ import annotations

import asyncio
import re
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

import checkout
from auth import hash_shift_code
from error_store import allow_checkout_write
from local_db import LocalDatabase
from main import create_app
from payments import ProviderError, StubPaymentProvider

SECRET = "test-session-secret"
NOW = "2026-12-21T00:00:00Z"
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
SESSION_KEYS = {
    "payment_session_id",
    "provider",
    "checkout_url",
    "expires_at",
    "amount_cents",
    "currency",
}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    for name in (
        "PAYMENT_PROVIDER",
        "PAYMENT_PROVIDER_SECRET",
        "HOMEBAR_LOCAL_DB",
        "PAYMENTS_KILL_SWITCH",
    ):
        monkeypatch.delenv(name, raising=False)


def _configure_stub_provider(
    monkeypatch: pytest.MonkeyPatch, *, secret: str = "test-stub-provider-secret"
) -> None:
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-test.db")
    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", secret)


def _client(db: LocalDatabase) -> TestClient:
    app = create_app()
    app.state.db = db
    return TestClient(app)


def _insert_bar(
    db: LocalDatabase,
    bar_id: str,
    slug: str,
    *,
    currency: str = "USD",
    payments_enabled: int = 1,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, "My Bar", "Cocktails at home", currency, payments_enabled, NOW, NOW),
        )
    )


def _insert_shift_code(
    db: LocalDatabase, bar_id: str, code: str, role: str = "bartender"
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO shift_codes (id, bar_id, code_hash, label, role, created_by, "
            "created_at, expires_at, revoked_at) VALUES (?, ?, ?, ?, ?, NULL, ?, NULL, NULL)",
            (f"shift-{bar_id}-{role}-{code}", bar_id, hash_shift_code(code), role, role, NOW),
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
    payment_status: str = "unpaid",
    total_cents: int = 2400,
    currency: str | None = "USD",
    created_at: str = NOW,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, payment_status, "
            "total_cents, currency, price_exponent_mode, note, created_at, updated_at) "
            "VALUES (?, ?, 'hidden-guest-token', 'Guest', ?, ?, ?, ?, 'legacy_100', '', ?, ?)",
            (
                order_id,
                bar_id,
                status,
                payment_status,
                total_cents,
                currency,
                created_at,
                created_at,
            ),
        )
    )


def _insert_session(
    db: LocalDatabase,
    session_id: str,
    bar_id: str,
    order_id: str,
    *,
    status: str,
    updated_at: str = NOW,
    expires_at: str | None = "2099-01-01T00:00:00Z",
    checkout_url: str | None = "https://checkout.example/existing",
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO payment_sessions (id, bar_id, order_id, provider, amount_cents, "
            "currency, status, create_claim_token, idempotency_key, checkout_url, expires_at, "
            "created_at, updated_at) VALUES (?, ?, ?, 'stub', 2400, 'USD', ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                bar_id,
                order_id,
                status,
                f"claim-{session_id}",
                f"checkout:{order_id}:{session_id}",
                checkout_url,
                expires_at,
                updated_at,
                updated_at,
            ),
        )
    )


def _fetch_one(db: LocalDatabase, sql: str, params: tuple = ()) -> dict | None:
    return asyncio.run(db.fetch_one(sql, params))


def _fetch_all(db: LocalDatabase, sql: str, params: tuple = ()) -> list[dict]:
    return asyncio.run(db.fetch_all(sql, params))


def _count(db: LocalDatabase, table: str) -> int:
    row = _fetch_one(db, f"SELECT COUNT(*) AS count FROM {table}")
    assert row is not None
    return row["count"]


def test_checkout_session_requires_auth_and_bar_scope(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0001")
    _insert_order(db, "order-1", "bar-1")
    _insert_order(db, "order-other", "bar-2")

    anonymous = _client(db).post("/api/staff/orders/order-1/checkout-session")
    assert anonymous.status_code == 401
    assert anonymous.json() == {"detail": "Not authenticated"}

    staff = _staff_client(db, "BAR1-CODE-0001")
    assert (
        staff.post("/api/staff/orders/missing/checkout-session").status_code == 404
    )
    cross_bar = staff.post("/api/staff/orders/order-other/checkout-session")
    assert cross_bar.status_code == 404
    assert cross_bar.json() == {"detail": "Order not found"}
    assert _count(db, "payment_sessions") == 0
    assert _count(db, "payments") == 0


def test_staff_and_admin_can_create_checkout_session_with_order_snapshot(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[tuple[str, int, str]] = []
    original = StubPaymentProvider.create_checkout

    def recording_checkout(self, **kwargs) -> dict:
        calls.append((kwargs["order_id"], kwargs["amount_cents"], kwargs["currency"]))
        return original(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_checkout)
    _insert_bar(db, "bar-1", "my-bar", currency="USD", payments_enabled=1)
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0002", "server")
    _insert_order(
        db,
        "order-1",
        "bar-1",
        total_cents=2400,
        currency="USD",
    )
    # Later bar currency edits must not change what the order owes.
    asyncio.run(db.execute("UPDATE bars SET currency = 'EUR' WHERE id = 'bar-1'"))
    staff = _staff_client(db, "BAR1-CODE-0002")

    response = staff.post(
        "/api/staff/orders/order-1/checkout-session",
        json={"amount_cents": 1, "currency": "JPY"},
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == SESSION_KEYS
    assert UUID4_HEX.match(body["payment_session_id"])
    assert body["provider"] == "stub"
    assert body["checkout_url"].startswith("stub://checkout/")
    assert TIMESTAMP_Z.match(body["expires_at"])
    assert body["expires_at"] > datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert body["amount_cents"] == 2400
    assert body["currency"] == "USD"
    assert "guest_token" not in response.text
    assert "bar_id" not in response.text
    assert calls == [("order-1", 2400, "USD")]

    sessions = _fetch_all(db, "SELECT * FROM payment_sessions")
    assert len(sessions) == 1
    session = sessions[0]
    assert session["id"] == body["payment_session_id"]
    assert session["bar_id"] == "bar-1"
    assert session["order_id"] == "order-1"
    assert session["provider"] == "stub"
    assert session["provider_session_id"] == f"stub_cs_{body['payment_session_id']}"
    assert session["amount_cents"] == 2400
    assert session["currency"] == "USD"
    assert session["status"] == "open"
    assert session["idempotency_key"] == (
        f"checkout:order-1:{body['payment_session_id']}"
    )
    assert session["checkout_url"] == body["checkout_url"]
    assert session["expires_at"] == body["expires_at"]
    assert UUID4_HEX.match(session["create_claim_token"])
    assert session["provider_expire_pending"] == 0

    payments = _fetch_all(db, "SELECT * FROM payments")
    assert len(payments) == 1
    assert payments[0]["order_id"] == "order-1"
    assert payments[0]["bar_id"] == "bar-1"
    assert payments[0]["amount_cents"] == 2400
    assert payments[0]["currency"] == "USD"
    assert payments[0]["status"] == "unpaid"
    assert payments[0]["idempotency_key"] == "order:order-1"
    events = _fetch_all(db, "SELECT * FROM payment_events")
    assert [(event["status"], event["actor_role"]) for event in events] == [
        ("unpaid", "system")
    ]
    assert _fetch_one(db, "SELECT payment_status FROM orders WHERE id = 'order-1'") == {
        "payment_status": "unpaid"
    }

    # Admin sessions on the same bar can also start/reuse the checkout session.
    admin = _client(db)
    signup = admin.post(
        "/api/auth/signup",
        json={
            "email": "host@example.com",
            "password": "correct horse",
            "bar_name": "My Bar",
            "slug": "admin-bar",
        },
    )
    assert signup.status_code == 201
    admin_bar_id = signup.json()["bar"]["id"]
    asyncio.run(
        db.execute("UPDATE bars SET payments_enabled = 1 WHERE id = ?", (admin_bar_id,))
    )
    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'EUR' WHERE id = ?", (admin_bar_id,)
        )
    )
    _insert_order(
        db,
        "order-admin",
        admin_bar_id,
        total_cents=900,
        currency="EUR",
    )
    admin_response = admin.post("/api/staff/orders/order-admin/checkout-session")
    assert admin_response.status_code == 200
    assert admin_response.json()["amount_cents"] == 900
    assert admin_response.json()["currency"] == "EUR"


def test_checkout_session_reuses_open_unexpired_session_without_provider_call(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[str] = []
    original = StubPaymentProvider.create_checkout

    def recording_checkout(self, **kwargs) -> dict:
        calls.append(kwargs["order_id"])
        return original(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_checkout)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-REUSE")
    _insert_order(db, "order-reuse", "bar-1")
    staff = _staff_client(db, "BAR1-CODE-REUSE")

    first = staff.post("/api/staff/orders/order-reuse/checkout-session")
    second = staff.post("/api/staff/orders/order-reuse/checkout-session")

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert calls == ["order-reuse"]
    assert _count(db, "payment_sessions") == 1
    assert _count(db, "payments") == 1
    assert _count(db, "payment_events") == 1


def test_stale_open_session_is_expired_and_replaced(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-STALE")
    _insert_order(db, "order-stale", "bar-1")
    _insert_session(
        db,
        "session-old",
        "bar-1",
        "order-stale",
        status="open",
        expires_at="2000-01-01T00:00:00Z",
    )
    staff = _staff_client(db, "BAR1-CODE-STALE")

    response = staff.post("/api/staff/orders/order-stale/checkout-session")
    assert response.status_code == 200
    body = response.json()
    assert body["payment_session_id"] != "session-old"
    old = _fetch_one(db, "SELECT status FROM payment_sessions WHERE id = 'session-old'")
    assert old == {"status": "expired"}
    new = _fetch_one(
        db,
        "SELECT status, idempotency_key FROM payment_sessions WHERE id = ?",
        (body["payment_session_id"],),
    )
    assert new == {
        "status": "open",
        "idempotency_key": f"checkout:order-stale:{body['payment_session_id']}",
    }
    assert _count(db, "payments") == 1


def test_fresh_creating_lease_returns_202_without_provider_call(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[str] = []
    monkeypatch.setattr(
        StubPaymentProvider,
        "create_checkout",
        lambda self, **kwargs: calls.append(kwargs["order_id"])
        or (_ for _ in ()).throw(AssertionError("provider must not be called")),
    )
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-LEASE")
    _insert_order(db, "order-lease", "bar-1")
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    _insert_session(
        db,
        "session-lease",
        "bar-1",
        "order-lease",
        status="creating",
        updated_at=now,
        checkout_url=None,
        expires_at=None,
    )
    staff = _staff_client(db, "BAR1-CODE-LEASE")

    response = staff.post("/api/staff/orders/order-lease/checkout-session")
    assert response.status_code == 202
    assert response.headers["retry-after"].isdigit()
    assert int(response.headers["retry-after"]) >= 1
    assert calls == []


def test_stale_creating_lease_is_claimed_and_redriven(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[str] = []
    original = StubPaymentProvider.create_checkout

    def recording_checkout(self, **kwargs) -> dict:
        calls.append(kwargs["order_id"])
        return original(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_checkout)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-REDRIVE")
    _insert_order(db, "order-redrive", "bar-1")
    _insert_session(
        db,
        "session-redrive",
        "bar-1",
        "order-redrive",
        status="creating",
        updated_at="2000-01-01T00:00:00Z",
        checkout_url=None,
        expires_at=None,
    )
    staff = _staff_client(db, "BAR1-CODE-REDRIVE")

    response = staff.post("/api/staff/orders/order-redrive/checkout-session")
    assert response.status_code == 200
    body = response.json()
    assert body["payment_session_id"] == "session-redrive"
    assert calls == ["order-redrive"]
    row = _fetch_one(
        db, "SELECT status, provider_session_id, create_claim_token FROM payment_sessions"
    )
    assert row is not None
    assert row["status"] == "open"
    assert row["provider_session_id"] == "stub_cs_session-redrive"
    assert row["create_claim_token"] != "claim-session-redrive"
    # The redrive reused the original attempt's idempotency key.
    key = _fetch_one(db, "SELECT idempotency_key FROM payment_sessions")
    assert key == {"idempotency_key": "checkout:order-redrive:session-redrive"}


def test_disabled_and_misconfigured_payments_never_call_provider(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fail_checkout(self, **kwargs):
        calls.append("called")
        raise AssertionError("provider must not be called")

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", fail_checkout)
    _insert_bar(db, "bar-disabled", "disabled-bar", payments_enabled=0)
    _insert_bar(db, "bar-misconfigured", "misconfigured-bar", payments_enabled=1)
    _insert_shift_code(db, "bar-disabled", "BAR1-CODE-DISABLED")
    _insert_shift_code(db, "bar-misconfigured", "BAR1-CODE-MISCONFIG")
    _insert_order(db, "order-disabled", "bar-disabled")
    _insert_order(db, "order-misconfigured", "bar-misconfigured")

    disabled_client = _staff_client(db, "BAR1-CODE-DISABLED")
    disabled = disabled_client.post(
        "/api/staff/orders/order-disabled/checkout-session"
    )
    assert disabled.status_code == 409
    assert disabled.json() == {"detail": "Payments are disabled"}
    assert _count(db, "payment_sessions") == 0
    assert _count(db, "payments") == 0

    # Configure the provider but enable the kill switch: fail closed with 503 for any
    # non-false value (including typos/unexpected values).
    _configure_stub_provider(monkeypatch)
    misconfigured_client = _staff_client(db, "BAR1-CODE-MISCONFIG")
    for value in ("1", "true", "yes", "unexpected"):
        monkeypatch.setenv("PAYMENTS_KILL_SWITCH", value)
        killed = misconfigured_client.post(
            "/api/staff/orders/order-misconfigured/checkout-session"
        )
        assert killed.status_code == 503
    monkeypatch.delenv("PAYMENTS_KILL_SWITCH")
    monkeypatch.delenv("PAYMENT_PROVIDER_SECRET")
    unconfigured = misconfigured_client.post(
        "/api/staff/orders/order-misconfigured/checkout-session"
    )
    assert unconfigured.status_code == 503
    assert calls == []
    assert _count(db, "payment_sessions") == 0
    assert _count(db, "payments") == 0


def test_checkout_rejects_ineligible_orders_and_unsupported_currency(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[str] = []
    monkeypatch.setattr(
        StubPaymentProvider,
        "create_checkout",
        lambda self, **kwargs: calls.append(kwargs["order_id"])
        or (_ for _ in ()).throw(AssertionError("provider must not be called")),
    )
    _insert_bar(db, "bar-1", "my-bar")
    _insert_bar(db, "bar-bad-currency", "bad-currency", currency="XXX")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-ELIGIBLE")
    _insert_shift_code(db, "bar-bad-currency", "BAR2-CODE-CURRENCY")
    for order_id, status, payment_status, total_cents, currency in (
        ("order-cancelled", "cancelled", "unpaid", 2400, "USD"),
        ("order-served", "served", "unpaid", 2400, "USD"),
        ("order-paid", "pending", "paid", 2400, "USD"),
        ("order-comped", "pending", "comped", 2400, "USD"),
        ("order-void", "pending", "void", 2400, "USD"),
        ("order-not-required", "pending", "not_required", 2400, "USD"),
        ("order-zero-unpaid", "pending", "unpaid", 0, "USD"),
    ):
        _insert_order(
            db,
            order_id,
            "bar-1",
            status=status,
            payment_status=payment_status,
            total_cents=total_cents,
            currency=currency,
        )
    _insert_order(
        db,
        "order-bad-currency",
        "bar-bad-currency",
        currency="XXX",
        total_cents=1200,
    )
    staff = _staff_client(db, "BAR1-CODE-ELIGIBLE")
    for order_id in (
        "order-cancelled",
        "order-served",
        "order-paid",
        "order-comped",
        "order-void",
        "order-not-required",
        "order-zero-unpaid",
    ):
        response = staff.post(f"/api/staff/orders/{order_id}/checkout-session")
        assert response.status_code == 409, order_id
    normalized = _fetch_one(
        db, "SELECT payment_status FROM orders WHERE id = 'order-zero-unpaid'"
    )
    assert normalized == {"payment_status": "paid"}

    bad_currency_client = _staff_client(db, "BAR2-CODE-CURRENCY")
    bad_currency = bad_currency_client.post(
        "/api/staff/orders/order-bad-currency/checkout-session"
    )
    assert bad_currency.status_code == 422
    assert calls == []
    assert _count(db, "payment_sessions") == 0
    assert _count(db, "payments") == 0


def test_processing_payment_returns_409_without_provider_call(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[str] = []
    monkeypatch.setattr(
        StubPaymentProvider,
        "create_checkout",
        lambda self, **kwargs: calls.append(kwargs["order_id"])
        or (_ for _ in ()).throw(AssertionError("provider must not be called")),
    )
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-PROCESSING")
    _insert_order(db, "order-processing", "bar-1")
    _insert_session(
        db,
        "session-processing",
        "bar-1",
        "order-processing",
        status="processing",
        expires_at="2099-01-01T00:00:00Z",
    )
    staff = _staff_client(db, "BAR1-CODE-PROCESSING")

    response = staff.post(
        "/api/staff/orders/order-processing/checkout-session"
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Payment is processing"}
    assert calls == []


def test_inflight_order_cancel_during_provider_create_returns_409_and_expires(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)

    def cancel_order_during_checkout(
        self, **kwargs
    ) -> dict:
        order_id = kwargs["order_id"]
        total_cents = kwargs["amount_cents"]
        currency = kwargs["currency"]
        db._conn.execute(
            "UPDATE orders SET status = 'cancelled' WHERE id = ?", (order_id,)
        )
        db._conn.commit()
        return {
            "provider_session_id": f"stub_cs_{kwargs['payment_session_id']}",
            "checkout_url": f"stub://checkout/{order_id}?total_cents={total_cents}&currency={currency}",
            "expires_at": "2099-01-01T00:00:00Z",
        }

    monkeypatch.setattr(
        StubPaymentProvider, "create_checkout", cancel_order_during_checkout
    )
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-CANCEL-RACE")
    _insert_order(db, "order-cancel-race", "bar-1")
    staff = _staff_client(db, "BAR1-CODE-CANCEL-RACE")

    response = staff.post(
        "/api/staff/orders/order-cancel-race/checkout-session"
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Order is not payable"}
    row = _fetch_one(
        db,
        "SELECT status, provider_session_id, checkout_url, provider_expire_pending, "
        "expire_attempts, expire_next_attempt_at FROM payment_sessions",
    )
    assert row is not None
    assert row["status"] == "cancelled"
    assert row["provider_session_id"] == "stub_cs_" + _fetch_one(
        db, "SELECT id FROM payment_sessions"
    )["id"]
    assert row["checkout_url"] is not None
    assert row["provider_expire_pending"] == 1
    assert row["expire_attempts"] == 0
    assert TIMESTAMP_Z.match(row["expire_next_attempt_at"])


def test_inflight_disable_during_provider_create_returns_409_and_expires(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)

    def disable_bar_during_checkout(
        self, **kwargs
    ) -> dict:
        order_id = kwargs["order_id"]
        total_cents = kwargs["amount_cents"]
        currency = kwargs["currency"]
        db._conn.execute(
            "UPDATE bars SET payments_enabled = 0 WHERE id = 'bar-1'"
        )
        db._conn.commit()
        return {
            "provider_session_id": f"stub_cs_{kwargs['payment_session_id']}",
            "checkout_url": f"stub://checkout/{order_id}?total_cents={total_cents}&currency={currency}",
            "expires_at": "2099-01-01T00:00:00Z",
        }

    monkeypatch.setattr(
        StubPaymentProvider, "create_checkout", disable_bar_during_checkout
    )
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-DISABLE-RACE")
    _insert_order(db, "order-disable-race", "bar-1")
    staff = _staff_client(db, "BAR1-CODE-DISABLE-RACE")

    response = staff.post(
        "/api/staff/orders/order-disable-race/checkout-session"
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Payments are disabled"}
    row = _fetch_one(
        db,
        "SELECT status, provider_expire_pending, expire_next_attempt_at "
        "FROM payment_sessions",
    )
    assert row is not None
    assert row["status"] == "cancelled"
    assert row["provider_expire_pending"] == 1
    assert TIMESTAMP_Z.match(row["expire_next_attempt_at"])


def test_walkup_order_becomes_payable_and_visible_in_staff_queue(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-WALKUP", "bartender")
    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, name, price_cents, is_available, created_at, "
            "updated_at) VALUES ('drink-1', 'bar-1', 'Negroni', 1200, 1, ?, ?)",
            (NOW, NOW),
        )
    )
    staff = _staff_client(db, "BAR1-CODE-WALKUP")
    created = staff.post(
        "/api/staff/orders",
        json={"items": [{"drink_id": "drink-1", "quantity": 1}]},
    )
    assert created.status_code == 201
    order_id = created.json()["id"]
    assert created.json()["payment_status"] == "unpaid"
    assert created.json()["total_cents"] == 1200
    assert "guest_token" not in created.text

    checkout = staff.post(f"/api/staff/orders/{order_id}/checkout-session")
    assert checkout.status_code == 200
    body = checkout.json()
    assert body["amount_cents"] == 1200
    assert body["currency"] == "USD"

    queue = staff.get("/api/staff/orders")
    assert queue.status_code == 200
    order = queue.json()["orders"][0]
    assert order["id"] == order_id
    assert order["payment_state"] == "open"
    assert order["checkout_url"] == body["checkout_url"]
    assert order["expires_at"] == body["expires_at"]


def test_checkout_session_rate_limit_per_staff_session(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    monkeypatch.setattr(
        checkout, "_now", lambda: datetime(2026, 12, 21, 12, 0, 15, tzinfo=UTC)
    )
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-RATE")
    _insert_order(db, "order-rate", "bar-1")
    staff = _staff_client(db, "BAR1-CODE-RATE")

    first = staff.post("/api/staff/orders/order-rate/checkout-session")
    assert first.status_code == 200
    for _ in range(9):
        assert staff.post(
            "/api/staff/orders/order-rate/checkout-session"
        ).status_code == 200
    blocked = staff.post("/api/staff/orders/order-rate/checkout-session")
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": "Too many requests"}
    retry_after = blocked.headers["retry-after"]
    assert retry_after.isdigit()
    assert 1 <= int(retry_after) <= 60
    assert _count(db, "payment_sessions") == 1

    # Only hashed keys are stored, never raw bar/identity/IP values.
    keys = [row["key"] for row in _fetch_all(db, "SELECT key FROM order_rate_limits")]
    assert len(keys) == 2
    assert all(re.fullmatch(r"[0-9a-f]{64}", key) for key in keys)
    assert all("bar-1" not in key and "BAR1" not in key for key in keys)
    expires = [row["expires_at"] for row in _fetch_all(
        db, "SELECT expires_at FROM order_rate_limits"
    )]
    assert all(TIMESTAMP_Z.match(value) for value in expires)


def test_allow_checkout_write_identity_and_ip_caps_with_fixed_clock(
    db: LocalDatabase,
) -> None:
    now = datetime(2026, 12, 21, 12, 0, 15, tzinfo=UTC)

    def attempt(identity: str, ip: str = "198.51.100.1", when: datetime = now):
        return asyncio.run(
            allow_checkout_write(
                db,
                bar_id="bar-1",
                identity=identity,
                client_ip=ip,
                now=when,
            )
        )

    for _ in range(10):
        allowed, retry_after = attempt("staff:a")
        assert allowed is True
        assert retry_after == 45
    blocked, retry_after = attempt("staff:a")
    assert blocked is False
    assert retry_after == 45

    # The blocked identity retry did not consume the shared per-IP budget: 110 more
    # allowed calls reach the 120/60s per-IP cap across otherwise-unblocked identities.
    for index in range(11):
        for _ in range(10):
            allowed, _ = attempt(f"staff:b{index}")
            assert allowed is True
    over_ip, retry_after = attempt("staff:overflow")
    assert over_ip is False
    assert retry_after == 45

    other_ip, _ = attempt("staff:other-ip", ip="198.51.100.2")
    assert other_ip is True
    next_window, retry_after = attempt(
        "staff:a", when=datetime(2026, 12, 21, 12, 1, 5, tzinfo=UTC)
    )
    assert next_window is True
    assert retry_after == 55


def test_extended_provider_contract_records_provider_metadata(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    monkeypatch.setenv("PUBLIC_BASE_URL", "  https://app.example/  ")
    seen: dict[str, object] = {}

    def extended_checkout(
        self,
        *,
        order_id: str,
        payment_session_id: str,
        amount_cents: int,
        currency: str,
        idempotency_key: str,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, str],
    ) -> dict[str, str]:
        seen.update(
            {
                "order_id": order_id,
                "payment_session_id": payment_session_id,
                "amount_cents": amount_cents,
                "currency": currency,
                "idempotency_key": idempotency_key,
                "success_url": success_url,
                "cancel_url": cancel_url,
                "metadata": metadata,
            }
        )
        return {
            "provider_session_id": "stub_ext_session_1",
            "checkout_url": f"https://pay.example/{payment_session_id}",
            "expires_at": "2030-01-01T00:00:00Z",
        }

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", extended_checkout)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-EXTENDED")
    _insert_order(db, "order-extended", "bar-1", total_cents=2400, currency="USD")
    staff = _staff_client(db, "BAR1-CODE-EXTENDED")

    response = staff.post("/api/staff/orders/order-extended/checkout-session")
    assert response.status_code == 200
    body = response.json()
    assert body["checkout_url"] == f"https://pay.example/{body['payment_session_id']}"
    assert body["expires_at"] == "2030-01-01T00:00:00Z"
    assert seen == {
        "order_id": "order-extended",
        "payment_session_id": body["payment_session_id"],
        "amount_cents": 2400,
        "currency": "USD",
        "idempotency_key": f"checkout:order-extended:{body['payment_session_id']}",
        "success_url": "https://app.example/b/my-bar/orders",
        "cancel_url": "https://app.example/b/my-bar/orders",
        "metadata": {
            "order_id": "order-extended",
            "payment_session_id": body["payment_session_id"],
        },
    }
    row = _fetch_one(
        db,
        "SELECT status, provider_session_id, checkout_url, expires_at "
        "FROM payment_sessions",
    )
    assert row == {
        "status": "open",
        "provider_session_id": "stub_ext_session_1",
        "checkout_url": f"https://pay.example/{body['payment_session_id']}",
        "expires_at": "2030-01-01T00:00:00Z",
    }


def test_definitive_provider_error_marks_failed_and_allows_new_attempt(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)

    def reject(self, **kwargs: object) -> dict:
        raise ProviderError("card declined", retryable=False)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", reject)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-DEFINITIVE")
    _insert_order(db, "order-definitive", "bar-1")
    staff = _staff_client(db, "BAR1-CODE-DEFINITIVE")

    first = staff.post("/api/staff/orders/order-definitive/checkout-session")
    assert first.status_code == 503
    assert first.json() == {"detail": "Payment provider error"}
    failed = _fetch_one(
        db,
        "SELECT id, status, provider_session_id, idempotency_key FROM payment_sessions",
    )
    assert failed is not None
    assert failed["status"] == "failed"
    assert failed["provider_session_id"] is None
    assert failed["idempotency_key"] == (
        f"checkout:order-definitive:{failed['id']}"
    )

    def accept(self, **kwargs) -> dict:
        order_id = kwargs["order_id"]
        total_cents = kwargs["amount_cents"]
        currency = kwargs["currency"]
        return {
            "provider_session_id": f"stub_cs_{kwargs['payment_session_id']}",
            "checkout_url": f"stub://checkout/{order_id}?total_cents={total_cents}&currency={currency}",
            "expires_at": "2099-01-01T00:00:00Z",
        }

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", accept)
    second = staff.post("/api/staff/orders/order-definitive/checkout-session")
    assert second.status_code == 200
    body = second.json()
    rows = _fetch_all(
        db, "SELECT id, status, idempotency_key FROM payment_sessions ORDER BY rowid"
    )
    assert [(row["status"], row["id"]) for row in rows] == [
        ("failed", failed["id"]),
        ("open", body["payment_session_id"]),
    ]
    assert rows[0]["idempotency_key"] != rows[1]["idempotency_key"]
    assert _count(db, "payments") == 1
    assert _count(db, "payment_events") == 1


def test_transient_provider_timeout_keeps_creating_lease_and_redrives_same_key(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[tuple[str, str]] = []

    def flaky_checkout(
        self,
        *,
        order_id: str,
        payment_session_id: str,
        amount_cents: int,
        currency: str,
        idempotency_key: str,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, str],
    ) -> dict[str, str]:
        calls.append((payment_session_id, idempotency_key))
        if len(calls) == 1:
            raise TimeoutError("provider timed out")
        return {
            "provider_session_id": f"stub_cs_{payment_session_id}",
            "checkout_url": f"stub://checkout/{payment_session_id}",
            "expires_at": "2030-01-01T00:00:00Z",
        }

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", flaky_checkout)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-TIMEOUT")
    _insert_order(db, "order-timeout", "bar-1")
    staff = _staff_client(db, "BAR1-CODE-TIMEOUT")

    first = staff.post("/api/staff/orders/order-timeout/checkout-session")
    assert first.status_code == 503
    assert first.headers["retry-after"].isdigit()
    row = _fetch_one(
        db, "SELECT id, status, provider_session_id, idempotency_key FROM payment_sessions"
    )
    assert row is not None
    assert row["status"] == "creating"
    assert row["provider_session_id"] is None
    assert row["idempotency_key"] == f"checkout:order-timeout:{row['id']}"

    asyncio.run(
        db.execute(
            "UPDATE payment_sessions SET updated_at = '2000-01-01T00:00:00Z' "
            "WHERE id = ?",
            (row["id"],),
        )
    )
    second = staff.post("/api/staff/orders/order-timeout/checkout-session")
    assert second.status_code == 200
    body = second.json()
    assert body["payment_session_id"] == row["id"]
    assert len(calls) == 2
    assert calls[0] == calls[1] == (row["id"], row["idempotency_key"])
    assert _count(db, "payment_sessions") == 1
    open_row = _fetch_one(
        db, "SELECT status, provider_session_id FROM payment_sessions WHERE id = ?",
        (row["id"],),
    )
    assert open_row == {
        "status": "open",
        "provider_session_id": f"stub_cs_{row['id']}",
    }


def test_provider_response_bookkeeping_failure_keeps_creating_and_redrives(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[tuple[str, str]] = []

    def recording_checkout(
        self,
        *,
        order_id: str,
        payment_session_id: str,
        amount_cents: int,
        currency: str,
        idempotency_key: str,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, str],
    ) -> dict[str, str]:
        calls.append((payment_session_id, idempotency_key))
        return {
            "provider_session_id": f"stub_cs_{payment_session_id}",
            "checkout_url": f"stub://checkout/{payment_session_id}",
            "expires_at": "2030-01-01T00:00:00Z",
        }

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_checkout)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-UPDATEFAIL")
    _insert_order(db, "order-updatefail", "bar-1")
    original_execute = db.execute
    fail_update = True

    async def flaky_execute(sql: str, params: tuple = ()) -> int:
        if fail_update and "SET provider_session_id = ?, checkout_url = ?" in sql:
            raise RuntimeError("transient bookkeeping failure")
        return await original_execute(sql, params)

    monkeypatch.setattr(db, "execute", flaky_execute)
    staff = _staff_client(db, "BAR1-CODE-UPDATEFAIL")

    first = staff.post("/api/staff/orders/order-updatefail/checkout-session")
    assert first.status_code == 202
    assert first.headers["retry-after"].isdigit()
    row = _fetch_one(
        db, "SELECT id, status, provider_session_id, checkout_url FROM payment_sessions"
    )
    assert row is not None
    assert row["status"] == "creating"
    assert row["provider_session_id"] is None
    assert row["checkout_url"] is None
    assert len(calls) == 1

    fail_update = False
    asyncio.run(
        db.execute(
            "UPDATE payment_sessions SET updated_at = '2000-01-01T00:00:00Z' WHERE id = ?",
            (row["id"],),
        )
    )
    second = staff.post("/api/staff/orders/order-updatefail/checkout-session")
    assert second.status_code == 200
    body = second.json()
    assert body["payment_session_id"] == row["id"]
    assert len(calls) == 2
    assert calls[0] == calls[1] == (row["id"], f"checkout:order-updatefail:{row['id']}")
    assert _count(db, "payment_sessions") == 1
    open_row = _fetch_one(
        db, "SELECT status, checkout_url FROM payment_sessions WHERE id = ?",
        (row["id"],),
    )
    assert open_row == {
        "status": "open",
        "checkout_url": f"stub://checkout/{row['id']}",
    }


def test_stale_prior_lease_provider_response_cannot_overwrite_new_lease(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)

    def claim_lease_during_checkout(
        self,
        *,
        order_id: str,
        payment_session_id: str,
        amount_cents: int,
        currency: str,
        idempotency_key: str,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, str],
    ) -> dict[str, str]:
        db._conn.execute(
            "UPDATE payment_sessions SET create_claim_token = 'newer-lease-token', "
            "updated_at = ? WHERE id = ?",
            (datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), payment_session_id),
        )
        db._conn.commit()
        return {
            "provider_session_id": "stale-provider-session",
            "checkout_url": "https://stale.example/checkout",
            "expires_at": "2030-01-01T00:00:00Z",
        }

    monkeypatch.setattr(
        StubPaymentProvider, "create_checkout", claim_lease_during_checkout
    )
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-STALELEASE")
    _insert_order(db, "order-stalelease", "bar-1")
    staff = _staff_client(db, "BAR1-CODE-STALELEASE")

    response = staff.post("/api/staff/orders/order-stalelease/checkout-session")
    assert response.status_code == 202
    assert response.headers["retry-after"].isdigit()
    row = _fetch_one(
        db,
        "SELECT status, create_claim_token, provider_session_id, checkout_url "
        "FROM payment_sessions",
    )
    assert row == {
        "status": "creating",
        "create_claim_token": "newer-lease-token",
        "provider_session_id": None,
        "checkout_url": None,
    }


def test_inflight_staff_comp_during_provider_create_returns_409_and_arms_expire(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)

    def comp_order_during_checkout(
        self, **kwargs
    ) -> dict:
        order_id = kwargs["order_id"]
        total_cents = kwargs["amount_cents"]
        currency = kwargs["currency"]
        db._conn.execute(
            "UPDATE orders SET payment_status = 'comped' WHERE id = ?", (order_id,)
        )
        db._conn.execute(
            "UPDATE payment_sessions SET status = 'cancelled' WHERE order_id = ?",
            (order_id,),
        )
        db._conn.commit()
        return {
            "provider_session_id": f"stub_cs_{kwargs['payment_session_id']}",
            "checkout_url": f"stub://checkout/{order_id}?total_cents={total_cents}&currency={currency}",
            "expires_at": "2099-01-01T00:00:00Z",
        }

    monkeypatch.setattr(
        StubPaymentProvider, "create_checkout", comp_order_during_checkout
    )
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-COMP-RACE")
    _insert_order(db, "order-comp-race", "bar-1")
    staff = _staff_client(db, "BAR1-CODE-COMP-RACE")

    response = staff.post("/api/staff/orders/order-comp-race/checkout-session")
    assert response.status_code == 409
    assert response.json() == {"detail": "Order is not unpaid"}
    row = _fetch_one(
        db,
        "SELECT id, status, provider_session_id, checkout_url, provider_expire_pending, "
        "expire_attempts, expire_next_attempt_at FROM payment_sessions",
    )
    assert row is not None
    assert row["status"] == "cancelled"
    assert row["provider_session_id"] == f"stub_cs_{row['id']}"
    assert row["checkout_url"] is not None
    assert row["provider_expire_pending"] == 1
    assert row["expire_attempts"] == 0
    assert TIMESTAMP_Z.match(row["expire_next_attempt_at"])


class _LockedDB:
    """Serialize a shared LocalDatabase across concurrent request threads."""

    def __init__(self, inner: LocalDatabase) -> None:
        self.inner = inner
        self.lock = threading.Lock()

    async def fetch_all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.lock:
            return await self.inner.fetch_all(sql, params)

    async def fetch_one(self, sql: str, params: tuple = ()) -> dict | None:
        with self.lock:
            return await self.inner.fetch_one(sql, params)

    async def execute(self, sql: str, params: tuple = ()) -> int:
        with self.lock:
            return await self.inner.execute(sql, params)

    async def batch(self, statements: list[tuple[str, tuple]]) -> None:
        with self.lock:
            await self.inner.batch(statements)


def test_concurrent_stale_open_checkouts_create_single_replacement(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    provider_calls: list[str] = []
    barrier = threading.Barrier(2, timeout=10)
    seen_threads: set[int] = set()
    seen_lock = threading.Lock()
    original_active = checkout._active_session

    async def synced_active_session(
        db_arg: object, bar_id: str, order_id: str
    ) -> dict | None:
        thread_id = threading.get_ident()
        with seen_lock:
            first_call = thread_id not in seen_threads
            seen_threads.add(thread_id)
        if first_call:
            barrier.wait()
        return await original_active(db_arg, bar_id, order_id)

    monkeypatch.setattr(checkout, "_active_session", synced_active_session)

    def recording_checkout(
        self, **kwargs
    ) -> dict:
        order_id = kwargs["order_id"]
        total_cents = kwargs["amount_cents"]
        currency = kwargs["currency"]
        provider_calls.append(order_id)
        return {
            "provider_session_id": f"stub_cs_{kwargs['payment_session_id']}",
            "checkout_url": f"stub://checkout/{order_id}?total_cents={total_cents}&currency={currency}",
            "expires_at": "2099-01-01T00:00:00Z",
        }

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_checkout)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-CONCURRENT")
    _insert_order(db, "order-concurrent", "bar-1")
    _insert_session(
        db,
        "session-old-concurrent",
        "bar-1",
        "order-concurrent",
        status="open",
        expires_at="2000-01-01T00:00:00Z",
    )
    locked = _LockedDB(db)
    clients = []
    for _ in range(2):
        app = create_app()
        app.state.db = locked
        client = TestClient(app)
        assert client.post(
            "/api/staff/session", json={"code": "BAR1-CODE-CONCURRENT"}
        ).status_code == 200
        clients.append(client)

    def call(client: TestClient):
        return client.post("/api/staff/orders/order-concurrent/checkout-session")

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(call, clients))
    assert sorted(response.status_code for response in responses) in ([200, 202], [200, 200])
    assert provider_calls == ["order-concurrent"]
    rows = _fetch_all(
        db, "SELECT id, status FROM payment_sessions ORDER BY rowid"
    )
    assert len(rows) == 2
    old = [row for row in rows if row["id"] == "session-old-concurrent"][0]
    assert old["status"] == "expired"
    active = [
        row for row in rows if row["status"] in ("creating", "open", "processing")
    ]
    assert len(active) == 1
    assert _count(db, "payments") == 1
    assert _count(db, "payment_events") == 1
    assert _count(db, "order_rate_limits") >= 2


def test_claim_new_session_only_swallows_active_session_contention(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_order(db, "order-claim", "bar-1")

    async def unique_contention(statements: list[tuple[str, tuple]]) -> None:
        raise sqlite3.IntegrityError(
            "UNIQUE constraint failed: payment_sessions.order_id"
        )

    monkeypatch.setattr(db, "batch", unique_contention)
    assert (
        asyncio.run(
            checkout._claim_new_session(
                db,
                order={"total_cents": 2400},
                bar_id="bar-1",
                order_id="order-claim",
                currency="USD",
                provider_name="stub",
                now=NOW,
                stale_open_id=None,
            )
        )
        is None
    )

    async def check_violation(statements: list[tuple[str, tuple]]) -> None:
        raise sqlite3.IntegrityError("CHECK constraint failed: payment_sessions")

    monkeypatch.setattr(db, "batch", check_violation)
    with pytest.raises(sqlite3.IntegrityError):
        asyncio.run(
            checkout._claim_new_session(
                db,
                order={"total_cents": 2400},
                bar_id="bar-1",
                order_id="order-claim",
                currency="USD",
                provider_name="stub",
                now=NOW,
                stale_open_id=None,
            )
        )


def test_checkout_session_backfills_null_order_snapshot_and_uses_order_currency(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar", currency="USD", payments_enabled=1)
    asyncio.run(
        db.execute(
            "UPDATE bars SET price_exponent_mode = 'minor_units' WHERE id = 'bar-1'"
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
            "payment_status, total_cents, note, created_at, updated_at) "
            "VALUES ('order-null', 'bar-1', 'hidden-guest-token', 'Guest', 'pending', "
            "'unpaid', 2400, '', ?, ?)",
            (NOW, NOW),
        )
    )
    _insert_shift_code(db, "bar-1", "BAR1-CODE-BACKFILL")
    staff = _staff_client(db, "BAR1-CODE-BACKFILL")

    response = staff.post("/api/staff/orders/order-null/checkout-session")
    assert response.status_code == 200
    assert response.json()["currency"] == "USD"
    order = _fetch_one(
        db,
        "SELECT currency, price_exponent_mode FROM orders WHERE id = 'order-null'",
    )
    assert order == {"currency": "USD", "price_exponent_mode": "legacy_100"}
    payment = _fetch_one(
        db, "SELECT currency FROM payments WHERE order_id = 'order-null'"
    )
    assert payment == {"currency": "USD"}

    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'EUR', price_exponent_mode = 'legacy_100' "
            "WHERE id = 'bar-1'"
        )
    )
    assert _fetch_one(
        db, "SELECT currency FROM payments WHERE order_id = 'order-null'"
    ) == {"currency": "USD"}
    assert _fetch_one(
        db,
        "SELECT currency, price_exponent_mode FROM orders WHERE id = 'order-null'",
    ) == {"currency": "USD", "price_exponent_mode": "legacy_100"}
