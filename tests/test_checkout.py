"""Guest checkout-session endpoint tests (issue #283, ADR 0025 slice 4)."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from test_staff_checkout import (
    SESSION_KEYS,
    TIMESTAMP_Z,
    UUID4_HEX,
    _configure_stub_provider,
    _count,
    _fetch_all,
    _fetch_one,
    _insert_bar,
    _insert_order,
    _insert_session,
    clean_env,  # noqa: F401 - autouse fixture reused from the staff checkout suite
)

import checkout
from local_db import LocalDatabase
from payments import ProviderError, StubPaymentProvider


def _guest_order(db: LocalDatabase, order_id: str, bar_id: str = "bar-1",
    guest_token: str = "guest-1", **kwargs) -> None:
    _insert_order(db, order_id, bar_id, **kwargs)
    asyncio.run(db.execute("UPDATE orders SET guest_token = ? WHERE id = ?",
        (guest_token, order_id)))

def _url(order_id: str, slug: str = "my-bar") -> str:
    return f"/api/bars/{slug}/orders/{order_id}/checkout-session"

def _record_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []
    original = StubPaymentProvider.create_checkout

    def recording(self, **kwargs) -> dict:
        calls.append(dict(kwargs))
        return original(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording)
    return calls

def test_guest_checkout_happy_path_snapshot_and_null_currency_fallback(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls = _record_calls(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _guest_order(db, "order-1", total_cents=2400)
    asyncio.run(db.execute("UPDATE bars SET currency = 'EUR' WHERE id = 'bar-1'"))
    # Extra client money/state fields must be ignored in favor of the order snapshot.
    payload = {"guest_token": "guest-1", "amount_cents": 1, "currency": "JPY",
        "status": "served", "payment_status": "paid"}

    response = client.post(_url("order-1"), json=payload)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == SESSION_KEYS and UUID4_HEX.match(body["payment_session_id"])
    assert body["provider"] == "stub"
    assert body["checkout_url"] == f"stub://checkout/{body['payment_session_id']}"
    assert TIMESTAMP_Z.match(body["expires_at"])
    assert (body["amount_cents"], body["currency"]) == (2400, "USD")
    assert "guest_token" not in response.text and "bar_id" not in response.text
    assert len(calls) == 1 and calls[0]["order_id"] == "order-1"
    assert calls[0]["payment_session_id"] == body["payment_session_id"]
    assert (calls[0]["amount_cents"], calls[0]["currency"]) == (2400, "USD")
    assert calls[0]["idempotency_key"] == f"checkout:order-1:{body['payment_session_id']}"
    assert calls[0]["metadata"] == {
        "order_id": "order-1", "payment_session_id": body["payment_session_id"]}
    session = _fetch_one(db, "SELECT * FROM payment_sessions WHERE order_id='order-1'")
    assert session is not None
    assert (session["id"], session["bar_id"], session["status"]) == (
        body["payment_session_id"], "bar-1", "open")
    assert (session["amount_cents"], session["currency"]) == (2400, "USD")
    ledger = _fetch_one(db, "SELECT * FROM payments WHERE order_id='order-1'")
    assert ledger is not None and ledger["id"] != body["payment_session_id"]
    assert (ledger["bar_id"], ledger["status"], ledger["currency"]) == ("bar-1", "unpaid", "USD")
    assert _fetch_one(db, "SELECT status, payment_status FROM orders WHERE id='order-1'") == {
        "status": "pending", "payment_status": "unpaid"}
    # Mixed-version order with NULL currency falls back to the bar's currency.
    _guest_order(db, "order-null", total_cents=2400, currency=None)
    null_res = client.post(_url("order-null"), json={"guest_token": "guest-1"})
    assert null_res.status_code == 200 and null_res.json()["currency"] == "EUR"
    assert calls[1]["currency"] == "EUR"
    row = _fetch_one(db, "SELECT (SELECT currency FROM payment_sessions "
        "WHERE order_id='order-null') AS session, (SELECT currency FROM payments "
        "WHERE order_id='order-null') AS ledger")
    assert row == {"session": "EUR", "ledger": "EUR"}
def test_guest_checkout_ownership_returns_404_before_state_checks(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls = _record_calls(monkeypatch)
    for bar_id, slug, enabled in (("bar-1", "my-bar", 1), ("bar-2", "other-bar", 1),
        ("bar-disabled", "disabled-bar", 0)):
        _insert_bar(db, bar_id, slug, payments_enabled=enabled)
    _guest_order(db, "order-1")
    _guest_order(db, "order-other", "bar-2", guest_token="guest-2")
    _guest_order(db, "order-disabled", "bar-disabled")
    for path, body in [
        (_url("order-1"), {"guest_token": "wrong-token"}),
        (_url("order-1", "other-bar"), {"guest_token": "guest-1"}),
        (_url("missing-order"), {"guest_token": "guest-1"}),
        (_url("order-disabled", "disabled-bar"), {"guest_token": "someone-else"}),
    ]:
        response = client.post(path, json=body)
        assert (response.status_code, response.json()) == (404, {"detail": "Order not found"})
    missing = client.post(_url("order-1", "missing-bar"), json={"guest_token": "guest-1"})
    assert (missing.status_code, missing.json()) == (404, {"detail": "Bar not found"})
    for payload in ({}, {"guest_token": ""}, {"guest_token": "   "}, {"guest_token": "x" * 101}):
        assert client.post(_url("order-1"), json=payload).status_code == 422
    assert calls == [] and _count(db, "payment_sessions") == 0 and _count(db, "payments") == 0

def test_guest_checkout_rejects_ineligible_state_currency_and_provider_config(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls = _record_calls(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _insert_bar(db, "bar-bad", "bad-bar", currency="XXX", payments_enabled=1)
    _insert_bar(db, "bar-off", "off-bar", payments_enabled=0)
    cases = [("order-cancelled", "cancelled", "unpaid", 2400),
        ("order-served", "served", "unpaid", 2400), ("order-paid", "pending", "paid", 2400),
        ("order-comped", "pending", "comped", 2400), ("order-void", "pending", "void", 2400),
        ("order-not-required", "pending", "not_required", 2400),
        ("order-zero", "pending", "unpaid", 0)]
    for order_id, status, payment_status, total_cents in cases:
        _guest_order(db, order_id, status=status, payment_status=payment_status,
            total_cents=total_cents)
    _guest_order(db, "order-bad", "bar-bad", currency="XXX", total_cents=1200)
    _guest_order(db, "order-off", "bar-off")
    for order_id, *_ in cases:
        assert client.post(_url(order_id), json={"guest_token": "guest-1"}).status_code == 409
    # Legacy zero-total normalization is the one allowed side effect (no pay/session).
    assert _fetch_one(db, "SELECT payment_status FROM orders WHERE id='order-zero'") == {
        "payment_status": "paid"}
    bad = client.post(_url("order-bad", "bad-bar"), json={"guest_token": "guest-1"})
    assert (bad.status_code, bad.json()) == (422, {"detail": "Unsupported currency"})
    disabled = client.post(_url("order-off", "off-bar"), json={"guest_token": "guest-1"})
    assert (disabled.status_code, disabled.json()) == (409, {"detail": "Payments are disabled"})
    monkeypatch.setenv("PAYMENTS_KILL_SWITCH", "1")
    _guest_order(db, "order-killed")
    assert client.post(_url("order-killed"), json={"guest_token": "guest-1"}).status_code == 503
    monkeypatch.delenv("PAYMENTS_KILL_SWITCH")
    monkeypatch.delenv("PAYMENT_PROVIDER_SECRET")
    assert client.post(_url("order-killed"), json={"guest_token": "guest-1"}).status_code == 503
    assert calls == [] and _count(db, "payment_sessions") == 0 and _count(db, "payments") == 0

@pytest.mark.parametrize(("race", "detail"), [
    ("order", "Order is not payable"), ("bar", "Payments are disabled")])
def test_guest_checkout_reuses_open_and_replaces_stale_open(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch,
    race: str, detail: str,
) -> None:
    _configure_stub_provider(monkeypatch)
    calls = _record_calls(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _guest_order(db, "order-1")
    first = client.post(_url("order-1"), json={"guest_token": "guest-1"})
    second = client.post(_url("order-1"), json={"guest_token": "guest-1"})
    assert first.status_code == second.status_code == 200 and first.json() == second.json()
    assert len(calls) == 1 and _count(db, "payment_sessions") == 1
    _guest_order(db, "order-stale")
    _insert_session(db, "session-old", "bar-1", "order-stale", status="open",
        expires_at="2000-01-01T00:00:00Z")
    stale = client.post(_url("order-stale"), json={"guest_token": "guest-1"})
    assert stale.status_code == 200 and stale.json()["payment_session_id"] != "session-old"
    assert _fetch_one(db, "SELECT status FROM payment_sessions WHERE id='session-old'") == {
        "status": "expired"}
    assert _fetch_all(db, "SELECT status FROM payment_sessions WHERE order_id='order-stale' "
        "AND status IN ('creating', 'open', 'processing')") == [{"status": "open"}]

    def race_checkout(self, **kwargs) -> dict:
        if race == "order":
            db._conn.execute("UPDATE orders SET status='cancelled' WHERE id=?",
                (kwargs["order_id"],))
        else:
            db._conn.execute("UPDATE bars SET payments_enabled=0 WHERE id='bar-1'")
        db._conn.commit()
        return {"provider_session_id": f"stub_cs_{kwargs['payment_session_id']}",
            "checkout_url": f"stub://checkout/{kwargs['payment_session_id']}",
            "expires_at": "2099-01-01T00:00:00Z"}

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", race_checkout)
    _guest_order(db, "order-race")
    response = client.post(_url("order-race"), json={"guest_token": "guest-1"})
    assert (response.status_code, response.json()) == (409, {"detail": detail})
    row = _fetch_one(db, "SELECT status, provider_expire_pending, expire_next_attempt_at "
        "FROM payment_sessions WHERE order_id='order-race'")
    assert row is not None and row["status"] == "cancelled"
    assert row["provider_expire_pending"] == 1
    assert TIMESTAMP_Z.match(row["expire_next_attempt_at"])
    assert _fetch_all(db, "SELECT id FROM payment_sessions WHERE status='creating'") == []


def test_guest_checkout_creating_lease_202_and_stale_lease_redrives(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls = _record_calls(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _guest_order(db, "order-lease")
    fresh = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    _insert_session(db, "session-lease", "bar-1", "order-lease", status="creating",
        updated_at=fresh, checkout_url=None, expires_at=None)
    waiting = client.post(_url("order-lease"), json={"guest_token": "guest-1"})
    assert waiting.status_code == 202 and waiting.headers["retry-after"].isdigit()
    assert int(waiting.headers["retry-after"]) >= 1 and calls == []
    asyncio.run(db.execute("UPDATE payment_sessions SET updated_at='2000-01-01T00:00:00Z' "
        "WHERE id='session-lease'"))
    redriven = client.post(_url("order-lease"), json={"guest_token": "guest-1"})
    assert redriven.status_code == 200 and redriven.json()["payment_session_id"] == "session-lease"
    assert len(calls) == 1
    assert calls[0]["idempotency_key"] == "checkout:order-lease:session-lease"
    row = _fetch_one(db, "SELECT status, provider_session_id, create_claim_token "
        "FROM payment_sessions WHERE id='session-lease'")
    assert row is not None and row["status"] == "open"
    assert row["provider_session_id"] == "stub_cs_session-lease"
    assert row["create_claim_token"] != "claim-session-lease"


def test_guest_checkout_provider_error_is_sanitized_and_retryable(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    original = StubPaymentProvider.create_checkout

    def reject(self, **kwargs) -> dict:
        raise ProviderError("card declined secret detail", retryable=False)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", reject)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _guest_order(db, "order-error")
    failed = client.post(_url("order-error"), json={"guest_token": "guest-1"})
    assert (failed.status_code, failed.json()) == (503, {"detail": "Payment provider error"})
    assert "secret" not in failed.text
    row = _fetch_one(db, "SELECT status FROM payment_sessions")
    assert row == {"status": "failed"}
    assert _fetch_one(db, "SELECT status, payment_status FROM orders WHERE id='order-error'") == {
        "status": "pending", "payment_status": "unpaid"}
    monkeypatch.setattr(StubPaymentProvider, "create_checkout", original)
    retried = client.post(_url("order-error"), json={"guest_token": "guest-1"})
    assert retried.status_code == 200
    rows = _fetch_all(db, "SELECT id, status FROM payment_sessions ORDER BY rowid")
    assert [item["status"] for item in rows] == ["failed", "open"]
    assert rows[0]["id"] != rows[1]["id"]


def test_guest_checkout_rate_limit_per_guest_token(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls = _record_calls(monkeypatch)
    monkeypatch.setattr(checkout, "_now", lambda: datetime(2026, 12, 21, 12, 0, 15, tzinfo=UTC))
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    _guest_order(db, "order-rate")
    for _ in range(10):
        assert client.post(_url("order-rate"), json={"guest_token": "guest-1"}).status_code == 200
    blocked = client.post(_url("order-rate"), json={"guest_token": "guest-1"})
    assert (blocked.status_code, blocked.json()) == (429, {"detail": "Too many requests"})
    assert 1 <= int(blocked.headers["retry-after"]) <= 60
    assert len(calls) == 1 and _count(db, "payment_sessions") == 1
    keys = [row["key"] for row in _fetch_all(db, "SELECT key FROM order_rate_limits")]
    assert len(keys) == 2 and all(re.fullmatch(r"[0-9a-f]{64}", key) for key in keys)
    assert all("guest-1" not in key and "bar-1" not in key for key in keys)

def test_guest_checkout_ip_cap_cannot_be_bypassed_by_rotating_tokens(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    calls = _record_calls(monkeypatch)
    monkeypatch.setattr(checkout, "_now", lambda: datetime(2026, 12, 21, 12, 0, 15, tzinfo=UTC))
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1)
    for index in range(13):
        _guest_order(db, f"order-{index}", guest_token=f"guest-{index}")
    for index in range(12):
        for _ in range(10):
            assert client.post(_url(f"order-{index}"),
                json={"guest_token": f"guest-{index}"}).status_code == 200
    blocked = client.post(_url("order-12"), json={"guest_token": "guest-12"})
    assert (blocked.status_code, blocked.json()) == (429, {"detail": "Too many requests"})
    assert 1 <= int(blocked.headers["retry-after"]) <= 60
    assert len(calls) == 12 and _count(db, "payment_sessions") == 12
    assert _fetch_all(db, "SELECT id FROM payment_sessions WHERE status='creating'") == []
    assert _fetch_all(db, "SELECT id FROM payment_sessions WHERE order_id='order-12'") == []
    assert _fetch_all(db, "SELECT id FROM payments WHERE order_id='order-12'") == []
