"""Guest checkout-session endpoint tests (issue #283, ADR 0025 slice 4)."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

import checkout
from error_store import allow_checkout_write
from local_db import LocalDatabase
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
        "HOMEBAR_E2E_DISABLE_RATE_LIMITS",
        "PAYMENTS_KILL_SWITCH",
        "PUBLIC_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)


def _configure_stub_provider(
    monkeypatch: pytest.MonkeyPatch, *, secret: str = "test-stub-provider-secret"
) -> None:
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-test.db")
    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", secret)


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


def _insert_order(
    db: LocalDatabase,
    order_id: str,
    bar_id: str,
    *,
    guest_token: str = "guest-1",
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
            "VALUES (?, ?, ?, 'Guest', ?, ?, ?, ?, 'legacy_100', '', ?, ?)",
            (
                order_id,
                bar_id,
                guest_token,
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


def _checkout_url(order_id: str) -> str:
    return f"/api/bars/my-bar/orders/{order_id}/checkout-session"


def test_guest_checkout_happy_path_uses_order_snapshot_and_never_marks_paid(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[dict] = []
    original = StubPaymentProvider.create_checkout

    def recording_checkout(self, **kwargs) -> dict:
        calls.append(dict(kwargs))
        return original(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_checkout)
    _insert_bar(db, "bar-1", "my-bar", currency="USD", payments_enabled=1)
    _insert_order(
        db, "order-1", "bar-1", guest_token="guest-1", total_cents=2400, currency="USD"
    )
    # Later bar currency edits must not change what the order owes.
    asyncio.run(db.execute("UPDATE bars SET currency = 'EUR' WHERE id = 'bar-1'"))

    response = client.post(_checkout_url("order-1"), json={"guest_token": "guest-1"})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == SESSION_KEYS
    assert UUID4_HEX.match(body["payment_session_id"])
    assert body["provider"] == "stub"
    assert body["checkout_url"] == f"stub://checkout/{body['payment_session_id']}"
    assert TIMESTAMP_Z.match(body["expires_at"])
    assert body["expires_at"] > datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert body["amount_cents"] == 2400
    assert body["currency"] == "USD"
    assert "guest_token" not in response.text
    assert "bar_id" not in response.text

    assert len(calls) == 1
    assert calls[0]["order_id"] == "order-1"
    assert calls[0]["payment_session_id"] == body["payment_session_id"]
    assert calls[0]["amount_cents"] == 2400
    assert calls[0]["currency"] == "USD"
    assert calls[0]["idempotency_key"] == (
        f"checkout:order-1:{body['payment_session_id']}"
    )
    assert calls[0]["metadata"] == {
        "order_id": "order-1",
        "payment_session_id": body["payment_session_id"],
    }

    session = _fetch_one(db, "SELECT * FROM payment_sessions")
    assert session is not None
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
    ledger = payments[0]
    assert ledger["id"] != body["payment_session_id"]
    assert ledger["order_id"] == "order-1"
    assert ledger["bar_id"] == "bar-1"
    assert ledger["amount_cents"] == 2400
    assert ledger["currency"] == "USD"
    assert ledger["status"] == "unpaid"
    assert ledger["idempotency_key"] == "order:order-1"
    events = _fetch_all(db, "SELECT * FROM payment_events")
    assert [(event["status"], event["actor_role"]) for event in events] == [
        ("unpaid", "system")
    ]
    assert _fetch_one(
        db, "SELECT status, payment_status FROM orders WHERE id = 'order-1'"
    ) == {"status": "pending", "payment_status": "unpaid"}
    assert _count(db, "order_events") == 0


def test_guest_checkout_ignores_client_money_and_state_fields(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[dict] = []
    original = StubPaymentProvider.create_checkout

    def recording_checkout(self, **kwargs) -> dict:
        calls.append(dict(kwargs))
        return original(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_checkout)
    _insert_bar(db, "bar-1", "my-bar", currency="EUR", payments_enabled=1)
    _insert_order(
        db, "order-1", "bar-1", guest_token="guest-1", total_cents=2400, currency="EUR"
    )

    response = client.post(
        _checkout_url("order-1"),
        json={
            "guest_token": "guest-1",
            "amount_cents": 1,
            "total_cents": 1,
            "price_cents": 1,
            "currency": "JPY",
            "status": "served",
            "payment_status": "paid",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["amount_cents"] == 2400
    assert body["currency"] == "EUR"
    assert calls[0]["amount_cents"] == 2400
    assert calls[0]["currency"] == "EUR"
    assert _fetch_one(
        db, "SELECT total_cents, status, payment_status FROM orders WHERE id = 'order-1'"
    ) == {"total_cents": 2400, "status": "pending", "payment_status": "unpaid"}


def test_guest_checkout_ownership_returns_404_before_state_checks(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[str] = []
    monkeypatch.setattr(
        StubPaymentProvider,
        "create_checkout",
        lambda self, **kwargs: calls.append(kwargs["order_id"]),
    )
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_bar(db, "bar-2", "other-bar", payments_enabled=1)
    _insert_bar(db, "bar-disabled", "disabled-bar", payments_enabled=0)
    _insert_order(db, "order-1", "bar-1", guest_token="guest-1")
    _insert_order(db, "order-other", "bar-2", guest_token="guest-2")
    _insert_order(db, "order-disabled", "bar-disabled", guest_token="guest-1")

    cases = [
        (_checkout_url("order-1"), {"guest_token": "wrong-token"}),
        ("/api/bars/other-bar/orders/order-1/checkout-session", {"guest_token": "guest-1"}),
        (_checkout_url("missing-order"), {"guest_token": "guest-1"}),
        # Ownership wins over the disabled-bar state check on another bar.
        (
            "/api/bars/disabled-bar/orders/order-disabled/checkout-session",
            {"guest_token": "someone-else"},
        ),
    ]
    for path, body in cases:
        response = client.post(path, json=body)
        assert response.status_code == 404, (path, body)
        assert response.json() == {"detail": "Order not found"}

    missing_bar = client.post(
        "/api/bars/missing-bar/orders/order-1/checkout-session", json={"guest_token": "guest-1"}
    )
    assert missing_bar.status_code == 404
    assert missing_bar.json() == {"detail": "Bar not found"}
    for payload in ({}, {"guest_token": ""}, {"guest_token": "   "}, {"guest_token": "x" * 101}):
        assert client.post(_checkout_url("order-1"), json=payload).status_code == 422
    assert calls == []
    assert _count(db, "payment_sessions") == 0
    assert _count(db, "payments") == 0


def test_guest_checkout_rejects_ineligible_state_currency_and_provider_config(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[str] = []
    monkeypatch.setattr(
        StubPaymentProvider,
        "create_checkout",
        lambda self, **kwargs: calls.append(kwargs["order_id"])
        or (_ for _ in ()).throw(AssertionError("provider must not be called")),
    )
    _insert_bar(db, "bar-1", "my-bar", currency="USD", payments_enabled=1)
    _insert_bar(db, "bar-bad", "bad-bar", currency="XXX", payments_enabled=1)
    _insert_bar(db, "bar-off", "off-bar", currency="USD", payments_enabled=0)
    for order_id, status, payment_status, total_cents in (
        ("order-cancelled", "cancelled", "unpaid", 2400),
        ("order-served", "served", "unpaid", 2400),
        ("order-paid", "pending", "paid", 2400),
        ("order-comped", "pending", "comped", 2400),
        ("order-void", "pending", "void", 2400),
        ("order-not-required", "pending", "not_required", 2400),
        ("order-zero", "pending", "unpaid", 0),
    ):
        _insert_order(
            db,
            order_id,
            "bar-1",
            guest_token="guest-1",
            status=status,
            payment_status=payment_status,
            total_cents=total_cents,
        )
    _insert_order(
        db, "order-bad", "bar-bad", guest_token="guest-1", currency="XXX", total_cents=1200
    )
    _insert_order(db, "order-off", "bar-off", guest_token="guest-1")

    for order_id in (
        "order-cancelled",
        "order-served",
        "order-paid",
        "order-comped",
        "order-void",
        "order-not-required",
        "order-zero",
    ):
        response = client.post(_checkout_url(order_id), json={"guest_token": "guest-1"})
        assert response.status_code == 409, order_id

    bad = client.post(
        "/api/bars/bad-bar/orders/order-bad/checkout-session", json={"guest_token": "guest-1"}
    )
    assert bad.status_code == 422
    assert bad.json() == {"detail": "Unsupported currency"}

    disabled = client.post(
        "/api/bars/off-bar/orders/order-off/checkout-session", json={"guest_token": "guest-1"}
    )
    assert disabled.status_code == 409
    assert disabled.json() == {"detail": "Payments are disabled"}

    monkeypatch.setenv("PAYMENTS_KILL_SWITCH", "1")
    _insert_order(db, "order-killed", "bar-1", guest_token="guest-1")
    killed = client.post(_checkout_url("order-killed"), json={"guest_token": "guest-1"})
    assert killed.status_code == 503
    monkeypatch.delenv("PAYMENTS_KILL_SWITCH")

    monkeypatch.delenv("PAYMENT_PROVIDER_SECRET")
    unconfigured = client.post(_checkout_url("order-killed"), json={"guest_token": "guest-1"})
    assert unconfigured.status_code == 503
    assert calls == []
    assert _count(db, "payment_sessions") == 0
    assert _count(db, "payments") == 0


def test_guest_checkout_retry_while_open_returns_same_session_and_calls_provider_once(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[str] = []
    original = StubPaymentProvider.create_checkout

    def recording_checkout(self, **kwargs) -> dict:
        calls.append(kwargs["order_id"])
        return original(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_checkout)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-1", "bar-1", guest_token="guest-1")

    first = client.post(_checkout_url("order-1"), json={"guest_token": "guest-1"})
    second = client.post(_checkout_url("order-1"), json={"guest_token": "guest-1"})

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert calls == ["order-1"]
    assert _count(db, "payment_sessions") == 1
    assert _count(db, "payments") == 1
    assert _count(db, "payment_events") == 1


def test_guest_checkout_stale_open_session_is_expired_and_replaced(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-stale", "bar-1", guest_token="guest-1")
    _insert_session(
        db,
        "session-old",
        "bar-1",
        "order-stale",
        status="open",
        expires_at="2000-01-01T00:00:00Z",
    )

    response = client.post(_checkout_url("order-stale"), json={"guest_token": "guest-1"})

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
    active = _fetch_all(
        db,
        "SELECT status FROM payment_sessions WHERE order_id = 'order-stale' "
        "AND status IN ('creating', 'open', 'processing')",
    )
    assert active == [{"status": "open"}]
    assert _count(db, "payments") == 1
    assert _count(db, "payment_events") == 1


def test_guest_checkout_creating_lease_returns_202_and_stale_lease_redrives(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls: list[tuple[str, str]] = []
    original = StubPaymentProvider.create_checkout

    def recording_checkout(self, **kwargs) -> dict:
        calls.append((kwargs["payment_session_id"], kwargs["idempotency_key"]))
        return original(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_checkout)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-lease", "bar-1", guest_token="guest-1")
    fresh = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    _insert_session(
        db,
        "session-lease",
        "bar-1",
        "order-lease",
        status="creating",
        updated_at=fresh,
        checkout_url=None,
        expires_at=None,
    )

    waiting = client.post(_checkout_url("order-lease"), json={"guest_token": "guest-1"})
    assert waiting.status_code == 202
    assert waiting.headers["retry-after"].isdigit()
    assert int(waiting.headers["retry-after"]) >= 1
    assert calls == []

    asyncio.run(
        db.execute(
            "UPDATE payment_sessions SET updated_at = '2000-01-01T00:00:00Z' "
            "WHERE id = 'session-lease'"
        )
    )
    redriven = client.post(_checkout_url("order-lease"), json={"guest_token": "guest-1"})
    assert redriven.status_code == 200
    body = redriven.json()
    assert body["payment_session_id"] == "session-lease"
    assert calls == [("session-lease", "checkout:order-lease:session-lease")]
    row = _fetch_one(
        db,
        "SELECT status, provider_session_id, create_claim_token FROM payment_sessions",
    )
    assert row is not None
    assert row["status"] == "open"
    assert row["provider_session_id"] == "stub_cs_session-lease"
    assert row["create_claim_token"] != "claim-session-lease"
    assert _count(db, "payment_sessions") == 1


def test_guest_checkout_order_cancel_race_returns_409_and_arms_expire(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)

    def cancel_order_during_checkout(self, **kwargs) -> dict:
        db._conn.execute(
            "UPDATE orders SET status = 'cancelled' WHERE id = ?", (kwargs["order_id"],)
        )
        db._conn.commit()
        return {
            "provider_session_id": f"stub_cs_{kwargs['payment_session_id']}",
            "checkout_url": f"stub://checkout/{kwargs['payment_session_id']}",
            "expires_at": "2099-01-01T00:00:00Z",
        }

    monkeypatch.setattr(
        StubPaymentProvider, "create_checkout", cancel_order_during_checkout
    )
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-race", "bar-1", guest_token="guest-1")

    response = client.post(_checkout_url("order-race"), json={"guest_token": "guest-1"})

    assert response.status_code == 409
    assert response.json() == {"detail": "Order is not payable"}
    assert "checkout_url" not in response.json()
    row = _fetch_one(
        db,
        "SELECT status, provider_session_id, checkout_url, provider_expire_pending, "
        "expire_attempts, expire_next_attempt_at, expire_first_failed_at, "
        "expire_last_error_code FROM payment_sessions",
    )
    assert row is not None
    assert row["status"] == "cancelled"
    assert row["provider_session_id"].startswith("stub_cs_")
    assert row["checkout_url"] is not None
    assert row["provider_expire_pending"] == 1
    assert row["expire_attempts"] == 0
    assert TIMESTAMP_Z.match(row["expire_next_attempt_at"])
    assert row["expire_first_failed_at"] is None
    assert row["expire_last_error_code"] is None
    assert _fetch_all(
        db, "SELECT id FROM payment_sessions WHERE status = 'creating'"
    ) == []


def test_guest_checkout_disable_race_returns_409_and_arms_expire(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)

    def disable_bar_during_checkout(self, **kwargs) -> dict:
        db._conn.execute("UPDATE bars SET payments_enabled = 0 WHERE id = 'bar-1'")
        db._conn.commit()
        return {
            "provider_session_id": f"stub_cs_{kwargs['payment_session_id']}",
            "checkout_url": f"stub://checkout/{kwargs['payment_session_id']}",
            "expires_at": "2099-01-01T00:00:00Z",
        }

    monkeypatch.setattr(
        StubPaymentProvider, "create_checkout", disable_bar_during_checkout
    )
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-disable", "bar-1", guest_token="guest-1")

    response = client.post(_checkout_url("order-disable"), json={"guest_token": "guest-1"})

    assert response.status_code == 409
    assert response.json() == {"detail": "Payments are disabled"}
    row = _fetch_one(
        db, "SELECT status, provider_expire_pending, expire_next_attempt_at "
        "FROM payment_sessions",
    )
    assert row is not None
    assert row["status"] == "cancelled"
    assert row["provider_expire_pending"] == 1
    assert TIMESTAMP_Z.match(row["expire_next_attempt_at"])
    assert _fetch_all(
        db, "SELECT id FROM payment_sessions WHERE status = 'creating'"
    ) == []


def test_guest_checkout_provider_error_is_sanitized_and_retryable(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    original = StubPaymentProvider.create_checkout

    def reject(self, **kwargs) -> dict:
        raise ProviderError("card declined secret detail", retryable=False)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", reject)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-error", "bar-1", guest_token="guest-1")

    failed = client.post(_checkout_url("order-error"), json={"guest_token": "guest-1"})

    assert failed.status_code == 503
    assert failed.json() == {"detail": "Payment provider error"}
    assert "secret" not in failed.text
    row = _fetch_one(
        db, "SELECT id, status, idempotency_key FROM payment_sessions"
    )
    assert row is not None
    assert row["status"] == "failed"
    assert row["idempotency_key"] == f"checkout:order-error:{row['id']}"
    assert _fetch_one(
        db, "SELECT status, payment_status FROM orders WHERE id = 'order-error'"
    ) == {"status": "pending", "payment_status": "unpaid"}
    assert _fetch_one(db, "SELECT status FROM payments") == {"status": "unpaid"}

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", original)
    retried = client.post(_checkout_url("order-error"), json={"guest_token": "guest-1"})
    assert retried.status_code == 200
    rows = _fetch_all(
        db, "SELECT id, status FROM payment_sessions ORDER BY rowid"
    )
    assert [item["status"] for item in rows] == ["failed", "open"]
    assert rows[0]["id"] != rows[1]["id"]
    assert _count(db, "payments") == 1


def test_guest_checkout_rate_limit_per_guest_token(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    monkeypatch.setattr(
        checkout, "_now", lambda: datetime(2026, 12, 21, 12, 0, 15, tzinfo=UTC)
    )
    calls: list[str] = []
    original = StubPaymentProvider.create_checkout

    def recording_checkout(self, **kwargs) -> dict:
        calls.append(kwargs["order_id"])
        return original(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_checkout)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_order(db, "order-rate", "bar-1", guest_token="guest-1")

    first = client.post(_checkout_url("order-rate"), json={"guest_token": "guest-1"})
    assert first.status_code == 200
    for _ in range(9):
        assert client.post(
            _checkout_url("order-rate"), json={"guest_token": "guest-1"}
        ).status_code == 200
    blocked = client.post(_checkout_url("order-rate"), json={"guest_token": "guest-1"})
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": "Too many requests"}
    retry_after = blocked.headers["retry-after"]
    assert retry_after.isdigit()
    assert 1 <= int(retry_after) <= 60
    assert calls == ["order-rate"]
    assert _count(db, "payment_sessions") == 1

    keys = [row["key"] for row in _fetch_all(db, "SELECT key FROM order_rate_limits")]
    assert len(keys) == 2
    assert all(re.fullmatch(r"[0-9a-f]{64}", key) for key in keys)
    assert all("guest-1" not in key and "bar-1" not in key for key in keys)


def test_guest_checkout_ip_cap_cannot_be_bypassed_by_rotating_tokens(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    monkeypatch.setattr(
        checkout, "_now", lambda: datetime(2026, 12, 21, 12, 0, 15, tzinfo=UTC)
    )
    calls: list[str] = []
    original = StubPaymentProvider.create_checkout

    def recording_checkout(self, **kwargs) -> dict:
        calls.append(kwargs["order_id"])
        return original(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_checkout)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    for index in range(13):
        _insert_order(
            db, f"order-{index}", "bar-1", guest_token=f"guest-{index}"
        )

    for index in range(12):
        for attempt in range(10):
            response = client.post(
                _checkout_url(f"order-{index}"), json={"guest_token": f"guest-{index}"}
            )
            assert response.status_code == 200, (index, attempt)
    blocked = client.post(
        _checkout_url("order-12"), json={"guest_token": "guest-12"}
    )
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": "Too many requests"}
    assert 1 <= int(blocked.headers["retry-after"]) <= 60
    assert len(calls) == 12
    assert _count(db, "payment_sessions") == 12
    assert _fetch_all(
        db, "SELECT id FROM payment_sessions WHERE order_id = 'order-12'"
    ) == []
    assert _fetch_all(
        db, "SELECT id FROM payments WHERE order_id = 'order-12'"
    ) == []


def test_allow_checkout_write_identity_and_ip_caps_with_fixed_clock(
    db: LocalDatabase,
) -> None:
    now = datetime(2026, 12, 21, 12, 0, 15, tzinfo=UTC)

    def attempt(identity: str, ip: str = "198.51.100.1", when: datetime = now):
        return asyncio.run(
            allow_checkout_write(
                db, bar_id="bar-1", identity=identity, client_ip=ip, now=when
            )
        )

    for _ in range(10):
        allowed, retry_after = attempt("guest:a")
        assert allowed is True
        assert retry_after == 45
    blocked, retry_after = attempt("guest:a")
    assert blocked is False
    assert retry_after == 45
    for index in range(11):
        for _ in range(10):
            allowed, _ = attempt(f"guest:b{index}")
            assert allowed is True
    over_ip, retry_after = attempt("guest:overflow")
    assert over_ip is False
    assert retry_after == 45
