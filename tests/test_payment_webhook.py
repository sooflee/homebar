"""Tests for the pure Stripe webhook verification and parsing core (issue #285)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from db import D1Database
from local_db import LocalDatabase
from payments import (
    MAX_WEBHOOK_BODY_BYTES,
    STRIPE_SIGNATURE_TOLERANCE_SECONDS,
    StripeWebhookConfigError,
    StripeWebhookError,
    UnsupportedStripeEventError,
    parse_stripe_event,
    process_webhook_event,
    verify_and_parse_stripe_event,
    verify_stripe_signature,
)

ROOT = Path(__file__).resolve().parents[1]
SECRET = "whsec_test_secret_value_do_not_leak"
NOW = 1_700_000_000
EVENT_TYPE = "payment_intent.succeeded"
ALLOWED_TYPES = frozenset({EVENT_TYPE, "checkout.session.completed"})


def _digest(payload: bytes, *, secret: str = SECRET, timestamp: int = NOW) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode("ascii") + payload,
        hashlib.sha256,
    ).hexdigest()


def _signature(payload: bytes, *, secret: str = SECRET, timestamp: int = NOW) -> str:
    return f"t={timestamp},v1={_digest(payload, secret=secret, timestamp=timestamp)}"


def _event(**overrides: Any) -> dict[str, Any]:
    event: dict[str, Any] = {
        "id": "evt_1",
        "type": EVENT_TYPE,
        "data": {"object": {"id": "pi_1", "amount": 2400, "currency": "usd"}},
        "livemode": False,
    }
    event.update(overrides)
    return event


def _payload(event: dict[str, Any] | None = None) -> bytes:
    return json.dumps(event if event is not None else _event()).encode("utf-8")


def test_constants_match_contract() -> None:
    assert MAX_WEBHOOK_BODY_BYTES == 64 * 1024
    assert STRIPE_SIGNATURE_TOLERANCE_SECONDS == 300


def test_valid_stripe_signature_verifies() -> None:
    payload = _payload()
    header = _signature(payload)
    assert verify_stripe_signature(payload, header, SECRET, now=NOW) is None

    # Uppercase hex digests are accepted too.
    upper = f"t={NOW},v1={_digest(payload).upper()}"
    assert verify_stripe_signature(payload, upper, SECRET, now=NOW) is None

    # Default now comes from time.time().
    current = int(time.time())
    live_header = _signature(payload, timestamp=current)
    assert verify_stripe_signature(payload, live_header, SECRET) is None


def test_tampered_payload_and_signature_fail() -> None:
    payload = _payload()
    header = _signature(payload)
    digest = _digest(payload)

    with pytest.raises(StripeWebhookError):
        verify_stripe_signature(payload + b" ", header, SECRET, now=NOW)
    with pytest.raises(StripeWebhookError):
        verify_stripe_signature(b" " + payload, header, SECRET, now=NOW)

    tampered_digest = ("0" if digest[0] != "0" else "1") + digest[1:]
    tampered_header = f"t={NOW},v1={tampered_digest}"
    with pytest.raises(StripeWebhookError):
        verify_stripe_signature(payload, tampered_header, SECRET, now=NOW)


def test_wrong_secret_fails() -> None:
    payload = _payload()
    header = _signature(payload, secret=SECRET)
    with pytest.raises(StripeWebhookError):
        verify_stripe_signature(payload, header, "wrong-secret", now=NOW)


@pytest.mark.parametrize("secret", [None, "", "   ", "\t\n", 123, b"bytes-secret"])
def test_missing_or_blank_secret_fails_closed(secret: Any) -> None:
    payload = _payload()
    with pytest.raises(StripeWebhookConfigError):
        verify_stripe_signature(payload, _signature(payload), secret, now=NOW)
    with pytest.raises(StripeWebhookConfigError):
        verify_stripe_signature(payload, None, secret, now=NOW)


def test_missing_or_malformed_signature_header_fails() -> None:
    payload = _payload()
    digest = _digest(payload)
    for header in (
        None,
        "",
        "   ",
        12345,
        b"t=1,v1=00",
        "not-a-header",
        "t=abc,v1=" + digest,
        "t=+1700000000,v1=" + digest,
        "t=1700000000.0,v1=" + digest,
        f"t={'9' * 21},v1={digest}",
        f"t={'9' * 4301},v1={digest}",
        "v1=" + digest,
        f"t={NOW}",
        f"t={NOW},v1=",
        f"t={NOW},v1=zzzz",
        f"t={NOW},t={NOW},v1={digest}",
        f"t={NOW},t={NOW + 1},v1={digest}",
        f"t={NOW},v1={digest},",
        f",t={NOW},v1={digest}",
        f"={NOW},t={NOW},v1={digest}",
        f"t={NOW},v1={digest},malformed",
    ):
        with pytest.raises(StripeWebhookError):
            verify_stripe_signature(payload, header, SECRET, now=NOW)


def test_stale_and_future_timestamps_fail() -> None:
    payload = _payload()
    tolerance = STRIPE_SIGNATURE_TOLERANCE_SECONDS

    for offset in (-tolerance - 1, tolerance + 1):
        header = _signature(payload, timestamp=NOW + offset)
        with pytest.raises(StripeWebhookError):
            verify_stripe_signature(payload, header, SECRET, now=NOW)

    for offset in (-tolerance, 0, tolerance):
        header = _signature(payload, timestamp=NOW + offset)
        assert verify_stripe_signature(payload, header, SECRET, now=NOW) is None

    with pytest.raises(StripeWebhookError):
        verify_stripe_signature(
            payload,
            _signature(payload, timestamp=NOW + 1),
            SECRET,
            tolerance_seconds=0,
            now=NOW,
        )
    with pytest.raises(StripeWebhookError):
        verify_stripe_signature(
            payload,
            _signature(payload),
            SECRET,
            tolerance_seconds=-1,
            now=NOW,
        )


def test_multiple_v1_signatures_accept_matching_one() -> None:
    payload = _payload()
    good = _digest(payload)
    header = f" t={NOW} , v0=ignored-hmac , v1={'0' * 64} , extra=value , v1={good} "
    assert verify_stripe_signature(payload, header, SECRET, now=NOW) is None

    all_wrong = f"t={NOW},v1={'0' * 64},v1={'1' * 64}"
    with pytest.raises(StripeWebhookError):
        verify_stripe_signature(payload, all_wrong, SECRET, now=NOW)


def test_errors_do_not_leak_secret_or_signature() -> None:
    payload = _payload()
    good_header = _signature(payload)
    digest = _digest(payload)
    wrong_digest = "f" * 64
    sentinel_payload = b'{"id":"evt_leaky","secret":"PAYLOAD_SENTINEL",'

    cases = (
        (lambda: verify_stripe_signature(payload, good_header, "WRONG_SECRET_SENTINEL", now=NOW)),
        (lambda: verify_stripe_signature(
            payload, f"t={NOW},v1={wrong_digest}", SECRET, now=NOW
        )),
        (lambda: verify_stripe_signature(
            payload, f"t={NOW},v1=ZZ_SECRET_SENTINEL", SECRET, now=NOW
        )),
        (lambda: verify_stripe_signature(
            payload, "t=123,v1=BAD_HEADER_SENTINEL", SECRET, now=NOW
        )),
        (lambda: parse_stripe_event(sentinel_payload, ALLOWED_TYPES)),
        (lambda: parse_stripe_event(
            json.dumps(_event(type="UNKNOWN_SENTINEL")).encode(), ALLOWED_TYPES
        )),
    )
    for make_error in cases:
        with pytest.raises((StripeWebhookError, StripeWebhookConfigError)) as exc:
            make_error()
        message = str(exc.value)
        for secret_value in (
            SECRET,
            "WRONG_SECRET_SENTINEL",
        ):
            assert secret_value not in message
        for raw_value in (
            good_header,
            digest,
            wrong_digest,
            "ZZ_SECRET_SENTINEL",
            "BAD_HEADER_SENTINEL",
            "PAYLOAD_SENTINEL",
            "UNKNOWN_SENTINEL",
        ):
            assert raw_value not in message


def test_parse_stripe_event_accepts_allowed_event() -> None:
    event = _event()
    payload = json.dumps(event).encode("utf-8")
    parsed = parse_stripe_event(payload, ALLOWED_TYPES)
    assert parsed == event
    assert parse_stripe_event(payload, {EVENT_TYPE}) == event
    assert parse_stripe_event(payload, ALLOWED_TYPES, max_bytes=len(payload)) == event


def test_parse_stripe_event_rejects_oversized_payload() -> None:
    event = _event()
    payload = json.dumps(event).encode("utf-8")
    with pytest.raises(StripeWebhookError):
        parse_stripe_event(payload, ALLOWED_TYPES, max_bytes=len(payload) - 1)

    oversized = b"x" * (MAX_WEBHOOK_BODY_BYTES + 1)
    with pytest.raises(StripeWebhookError):
        parse_stripe_event(oversized, ALLOWED_TYPES)
    assert MAX_WEBHOOK_BODY_BYTES == 65536


def test_parse_stripe_event_rejects_malformed_json_or_non_object() -> None:
    for payload in (
        b"",
        b"\xff\xfe",
        b'{"id": "evt_1"',
        b"not json",
        b"[]",
        b'["evt_1"]',
        b'"evt_1"',
        b"123",
        b"null",
        b"true",
    ):
        with pytest.raises(StripeWebhookError):
            parse_stripe_event(payload, ALLOWED_TYPES)


def test_parse_stripe_event_rejects_missing_id_or_type_and_unknown_type() -> None:
    invalid_events: list[dict[str, Any]] = [
        {"type": EVENT_TYPE},
        {"id": "evt_1"},
        {"id": "", "type": EVENT_TYPE},
        {"id": "   ", "type": EVENT_TYPE},
        {"id": 123, "type": EVENT_TYPE},
        {"id": None, "type": EVENT_TYPE},
        {"id": "evt_1", "type": ""},
        {"id": "evt_1", "type": "   "},
        {"id": "evt_1", "type": 42},
        {"id": "evt_1", "type": None},
        {"id": "evt_1", "type": "unknown.event"},
    ]
    for event in invalid_events:
        with pytest.raises(StripeWebhookError):
            parse_stripe_event(json.dumps(event).encode("utf-8"), ALLOWED_TYPES)


def test_verify_and_parse_verifies_before_parsing() -> None:
    malformed = b"{not json"
    bad_header = f"t={NOW},v1={'0' * 64}"
    with pytest.raises(StripeWebhookError) as exc:
        verify_and_parse_stripe_event(
            malformed, bad_header, SECRET, ALLOWED_TYPES, now=NOW
        )
    assert "signature" in str(exc.value).lower()

    # With a valid signature the parser runs and reports a payload/event error.
    signed_malformed = _signature(malformed)
    with pytest.raises(StripeWebhookError) as exc:
        verify_and_parse_stripe_event(
            malformed, signed_malformed, SECRET, ALLOWED_TYPES, now=NOW
        )
    assert "signature" not in str(exc.value).lower()
    assert "payload" in str(exc.value).lower()

    # Missing secret still fails closed before parsing even for malformed payloads.
    with pytest.raises(StripeWebhookConfigError):
        verify_and_parse_stripe_event(
            malformed, signed_malformed, "", ALLOWED_TYPES, now=NOW
        )

    payload = _payload()
    header = _signature(payload)
    assert verify_and_parse_stripe_event(
        payload, header, SECRET, ALLOWED_TYPES, now=NOW
    ) == _event()

    # Disallowed event types are rejected after successful authentication.
    unknown_payload = _payload(_event(type="unknown.event"))
    with pytest.raises(StripeWebhookError):
        verify_and_parse_stripe_event(
            unknown_payload,
            _signature(unknown_payload),
            SECRET,
            ALLOWED_TYPES,
            now=NOW,
        )

    # Oversized signed payloads are rejected by the post-verification parser.
    oversized = b"{" + b" " * MAX_WEBHOOK_BODY_BYTES + b"}"
    with pytest.raises(StripeWebhookError) as exc:
        verify_and_parse_stripe_event(
            oversized, _signature(oversized), SECRET, ALLOWED_TYPES, now=NOW
        )
    assert "signature" not in str(exc.value).lower()


def test_module_import_does_not_pull_sqlite3_or_local_db() -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, payments; "
            "assert not ({'sqlite3', 'local_db'} & set(sys.modules))",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


# ---------------------------------------------------------------------------
# Route, state machine, adapter, and replay tests (issue #334 / ADR 0025).
# ---------------------------------------------------------------------------

STUB_SECRET = "test-stub-provider-secret"
BAR_ID = "bar-wh"
ORDER_ID = "order-wh"
SESSION_ID = "session-wh"
PROVIDER_SESSION_ID = "stub_cs_session-wh"
PAYMENT_ID = "payment-wh"
WEBHOOK_NOW = "2026-12-29T10:00:00Z"


@pytest.fixture()
def webhook_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "PAYMENT_PROVIDER",
        "PAYMENT_PROVIDER_SECRET",
        "HOMEBAR_LOCAL_DB",
        "STRIPE_SECRET_KEY",
        "STRIPE_WEBHOOK_SECRET",
        "PUBLIC_BASE_URL",
        "PAYMENTS_KILL_SWITCH",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-test.db")
    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", STUB_SECRET)


def _sign(payload: bytes, *, secret: str = STUB_SECRET, timestamp: int | None = None) -> str:
    ts = int(time.time()) if timestamp is None else timestamp
    return _signature(payload, secret=secret, timestamp=ts)


def _post_webhook(
    client: TestClient,
    event: dict[str, Any] | bytes,
    *,
    secret: str = STUB_SECRET,
    header: str | None | object = ...,
    timestamp: int | None = None,
    content_type: str = "application/json",
):
    payload = event if isinstance(event, bytes) else json.dumps(event).encode("utf-8")
    signature = _sign(payload, secret=secret, timestamp=timestamp)
    if header is not ...:
        signature = header
    headers = {"Content-Type": content_type}
    if signature is not None:
        headers["Stripe-Signature"] = signature
    return client.post("/api/bars/payments/webhook", content=payload, headers=headers)


def _checkout_event(
    event_id: str = "evt_1",
    *,
    event_type: str = "checkout.session.completed",
    payment_status: str | None = "paid",
    amount_total: int | None = 2400,
    currency: str = "usd",
    provider_session_id: str = PROVIDER_SESSION_ID,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    obj: dict[str, Any] = {"id": provider_session_id}
    if payment_status is not None:
        obj["payment_status"] = payment_status
    if amount_total is not None:
        obj["amount_total"] = amount_total
    if currency is not None:
        obj["currency"] = currency
    if metadata is not None:
        obj["metadata"] = metadata
    return {
        "id": event_id,
        "type": event_type,
        "data": {"object": obj},
        "livemode": False,
    }


def _seed_webhook_rows(
    db: LocalDatabase,
    *,
    session_status: str = "open",
    order_payment_status: str = "unpaid",
    order_status: str = "pending",
    payment_row: bool = True,
    payment_status: str = "unpaid",
    payment_amount: int = 2400,
    payment_currency: str = "USD",
    payment_event_status: str | None = "unpaid",
    provider: str = "stub",
    provider_session_id: str | None = PROVIDER_SESSION_ID,
    session_amount: int = 2400,
    session_currency: str = "USD",
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, currency, payments_enabled, created_at, updated_at) "
            "VALUES (?, ?, 'Bar', 'USD', 1, ?, ?)",
            (BAR_ID, "wh-bar", WEBHOOK_NOW, WEBHOOK_NOW),
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, status, payment_status, total_cents, "
            "currency, price_exponent_mode, created_at, updated_at) "
            "VALUES (?, ?, 'guest-wh', ?, ?, 2400, 'USD', 'legacy_100', ?, ?)",
            (ORDER_ID, BAR_ID, order_status, order_payment_status, WEBHOOK_NOW, WEBHOOK_NOW),
        )
    )
    if payment_row:
        asyncio.run(
            db.execute(
                "INSERT INTO payments (id, bar_id, order_id, amount_cents, currency, status, "
                "provider, provider_payment_id, provider_checkout_session_id, idempotency_key, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'stub', NULL, NULL, ?, ?, ?)",
                (
                    PAYMENT_ID,
                    BAR_ID,
                    ORDER_ID,
                    payment_amount,
                    payment_currency,
                    payment_status,
                    f"order:{ORDER_ID}",
                    WEBHOOK_NOW,
                    WEBHOOK_NOW,
                ),
            )
        )
        if payment_event_status is not None:
            asyncio.run(
                db.execute(
                    "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
                    "provider_event_id, created_at) VALUES (?, ?, ?, ?, 'system', NULL, ?)",
                    (
                        "pe-initial",
                        BAR_ID,
                        PAYMENT_ID,
                        payment_event_status,
                        WEBHOOK_NOW,
                    ),
                )
            )
    asyncio.run(
        db.execute(
            "INSERT INTO payment_sessions (id, bar_id, order_id, provider, provider_session_id, "
            "amount_cents, currency, status, create_claim_token, idempotency_key, checkout_url, "
            "expires_at, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'claim-wh', ?, 'stub://checkout/x', "
            "'2099-01-01T00:00:00Z', ?, ?)",
            (
                SESSION_ID,
                BAR_ID,
                ORDER_ID,
                provider,
                provider_session_id,
                session_amount,
                session_currency,
                session_status,
                f"checkout:{ORDER_ID}:{SESSION_ID}",
                WEBHOOK_NOW,
                WEBHOOK_NOW,
            ),
        )
    )


def _row(db: LocalDatabase, sql: str, params: tuple = ()) -> dict[str, Any] | None:
    return asyncio.run(db.fetch_one(sql, params))


def _rows(db: LocalDatabase, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    return asyncio.run(db.fetch_all(sql, params))


def _webhook_rows(db: LocalDatabase) -> list[dict[str, Any]]:
    return _rows(db, "SELECT * FROM payment_webhook_events ORDER BY rowid")


def test_webhook_route_config_and_signature_errors_are_fail_closed(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_webhook_rows(db)
    event = _checkout_event()

    # Provider not configured at all -> 503.
    for name in ("PAYMENT_PROVIDER", "PAYMENT_PROVIDER_SECRET", "HOMEBAR_LOCAL_DB"):
        monkeypatch.delenv(name, raising=False)
    assert _post_webhook(client, event).status_code == 503
    # Stripe missing its complete config -> 503, never falls back to stub.
    monkeypatch.setenv("PAYMENT_PROVIDER", "stripe")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test")
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    assert _post_webhook(client, event).status_code == 503

    # Stub configured: bad/missing signature, malformed payload, oversized body.
    monkeypatch.delenv("PAYMENT_PROVIDER", raising=False)
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-test.db")
    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", STUB_SECRET)

    assert _post_webhook(client, event, header=None).status_code == 400
    assert _post_webhook(client, event, secret="wrong").status_code == 400
    assert _post_webhook(client, event, timestamp=int(time.time()) - 999).status_code == 400
    malformed = b"{not json"
    assert _post_webhook(client, malformed).status_code == 400
    oversized = json.dumps(event).encode() + b" " * (MAX_WEBHOOK_BODY_BYTES + 1)
    response = _post_webhook(client, oversized)
    assert response.status_code == 413
    assert _webhook_rows(db) == []
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "open"

    # No secret or signature leaks in error bodies.
    assert STUB_SECRET not in response.text


def test_webhook_unknown_and_unmatched_events_return_2xx_without_persisting(
    client: TestClient, db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db)
    unknown = _checkout_event("evt_unknown", event_type="charge.refunded", metadata={})
    response = _post_webhook(client, unknown)
    assert response.status_code == 200
    assert response.json()["outcome"] == "ignored"
    assert _webhook_rows(db) == []

    # Parser exposes a dedicated unsupported-type error for the route distinction.
    with pytest.raises(UnsupportedStripeEventError):
        parse_stripe_event(json.dumps(unknown).encode(), ALLOWED_TYPES)
    assert parse_stripe_event(json.dumps(unknown).encode(), None) == unknown

    unmatched = _checkout_event(
        "evt_unmatched", provider_session_id="stub_cs_other", metadata={}
    )
    response = _post_webhook(client, unmatched)
    assert response.status_code == 200
    assert _webhook_rows(db) == []
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "open"


def test_webhook_settlement_success_is_atomic_and_idempotent(
    client: TestClient, db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db)
    event = _checkout_event(
        "evt_paid", metadata={"order_id": ORDER_ID, "payment_session_id": SESSION_ID}
    )
    response = _post_webhook(client, event)
    assert response.status_code == 200
    assert response.json()["outcome"] == "processed"

    session = _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,))
    assert session is not None and session["status"] == "succeeded"
    assert session["paid_at"] is not None
    order = _row(db, "SELECT * FROM orders WHERE id = ?", (ORDER_ID,))
    assert order is not None and order["payment_status"] == "paid"
    ledger = _row(db, "SELECT * FROM payments WHERE id = ?", (PAYMENT_ID,))
    assert ledger is not None and ledger["status"] == "paid"
    events = _rows(
        db, "SELECT status FROM payment_events WHERE payment_id = ? ORDER BY status", (PAYMENT_ID,)
    )
    assert [row["status"] for row in events] == ["paid", "unpaid"]
    hooks = _webhook_rows(db)
    assert len(hooks) == 1
    hook = hooks[0]
    assert hook["provider_event_id"] == "evt_paid"
    assert hook["payment_status"] == "paid"
    assert hook["amount_cents"] == 2400
    assert hook["currency"] == "USD"
    assert hook["base_outcome"] == "needs_review"
    assert hook["review_reason"] == "late_settlement"
    assert hook["transition_applied"] == 1
    assert hook["outcome"] == "processed"
    assert _rows(db, "SELECT * FROM payment_review_events") == []

    # Replay with the same provider event id is a 2xx no-op.
    replay = _post_webhook(client, event)
    assert replay.status_code == 200
    assert replay.json()["outcome"] == "processed"
    assert len(_webhook_rows(db)) == 1
    assert len(_rows(db, "SELECT * FROM payment_events WHERE payment_id = ?", (PAYMENT_ID,))) == 2
    assert _rows(db, "SELECT * FROM payment_review_events") == []

    # A second distinct provider event for the already settled order is ignored.
    duplicate = _post_webhook(
        client,
        _checkout_event(
            "evt_paid_dup",
            metadata={"order_id": ORDER_ID, "payment_session_id": SESSION_ID},
        ),
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["outcome"] == "ignored"
    dup_row = _row(
        db,
        "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_paid_dup'",
    )
    assert dup_row is not None
    assert dup_row["base_outcome"] == "ignored"
    assert dup_row["review_reason"] is None
    assert dup_row["transition_applied"] == 0
    assert dup_row["outcome"] == "ignored"
    assert _rows(db, "SELECT * FROM payment_review_events") == []


def test_webhook_completed_unpaid_moves_session_to_processing(
    client: TestClient, db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db)
    event = _checkout_event(
        "evt_processing", payment_status="unpaid", metadata={"order_id": ORDER_ID}
    )
    response = _post_webhook(client, event)
    assert response.status_code == 200
    assert response.json()["outcome"] == "processed"
    session = _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,))
    assert session is not None and session["status"] == "processing" and session["paid_at"] is None
    assert _row(db, "SELECT payment_status FROM orders WHERE id = ?", (ORDER_ID,))[
        "payment_status"
    ] == "unpaid"
    assert _row(db, "SELECT status FROM payments WHERE id = ?", (PAYMENT_ID,))[
        "status"
    ] == "unpaid"
    hook = _webhook_rows(db)[0]
    assert hook["payment_status"] == "unpaid"
    assert hook["base_outcome"] == "ignored"
    assert hook["transition_applied"] == 1
    assert hook["outcome"] == "processed"
    assert _rows(db, "SELECT * FROM payment_review_events") == []

    # Later async success settles the processing session.
    success = _checkout_event(
        "evt_async_ok",
        event_type="checkout.session.async_payment_succeeded",
        payment_status="paid",
        metadata={},
    )
    response = _post_webhook(client, success)
    assert response.status_code == 200
    assert response.json()["outcome"] == "processed"
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "succeeded"
    assert _row(db, "SELECT payment_status FROM orders WHERE id = ?", (ORDER_ID,))[
        "payment_status"
    ] == "paid"


def test_webhook_failure_and_expiry_transitions_leave_order_unpaid(
    client: TestClient, db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db)
    failed = _checkout_event(
        "evt_failed",
        event_type="checkout.session.async_payment_failed",
        payment_status="unpaid",
    )
    response = _post_webhook(client, failed)
    assert response.status_code == 200
    assert response.json()["outcome"] == "processed"
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "failed"
    assert _row(db, "SELECT payment_status FROM orders WHERE id = ?", (ORDER_ID,))[
        "payment_status"
    ] == "unpaid"

    # Replay of the failed event is still processed (marker proof), no mutation.
    replay = _post_webhook(client, failed)
    assert replay.status_code == 200
    assert replay.json()["outcome"] == "processed"
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "failed"


def test_webhook_expired_transition_and_late_settlement(
    client: TestClient, db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db)
    expired = _checkout_event(
        "evt_expired", event_type="checkout.session.expired", payment_status="unpaid"
    )
    response = _post_webhook(client, expired)
    assert response.status_code == 200
    assert response.json()["outcome"] == "processed"
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "expired"
    assert _row(db, "SELECT payment_status FROM orders WHERE id = ?", (ORDER_ID,))[
        "payment_status"
    ] == "unpaid"

    late = _checkout_event("evt_late_settle", metadata={})
    response = _post_webhook(client, late)
    assert response.status_code == 200
    assert response.json()["outcome"] == "needs_review"
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "expired"
    assert _row(db, "SELECT payment_status FROM orders WHERE id = ?", (ORDER_ID,))[
        "payment_status"
    ] == "unpaid"
    hook = _row(
        db,
        "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_late_settle'",
    )
    assert hook is not None
    assert hook["base_outcome"] == "needs_review"
    assert hook["review_reason"] == "late_settlement"
    assert hook["transition_applied"] == 0
    assert hook["outcome"] == "needs_review"
    reviews = _rows(db, "SELECT * FROM payment_review_events")
    assert len(reviews) == 1
    assert reviews[0]["source"] == "webhook"
    assert reviews[0]["reason"] == "late_settlement"
    assert reviews[0]["provider_event_id"] == "evt_late_settle"
    assert reviews[0]["order_id"] == ORDER_ID
    assert reviews[0]["payment_session_id"] == SESSION_ID


def test_webhook_amount_currency_and_ledger_mismatches_need_review(
    client: TestClient, db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db)
    before_session = _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,))
    before_order = _row(db, "SELECT * FROM orders WHERE id = ?", (ORDER_ID,))
    before_payment = _row(db, "SELECT * FROM payments WHERE id = ?", (PAYMENT_ID,))

    response = _post_webhook(
        client, _checkout_event("evt_amount", amount_total=999, currency="usd")
    )
    assert response.status_code == 200
    assert response.json()["outcome"] == "needs_review"
    assert _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,)) == before_session
    assert _row(db, "SELECT * FROM orders WHERE id = ?", (ORDER_ID,)) == before_order
    assert _row(db, "SELECT * FROM payments WHERE id = ?", (PAYMENT_ID,)) == before_payment
    hook = _row(
        db, "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_amount'"
    )
    assert hook is not None and hook["review_reason"] == "amount_currency_mismatch"
    reviews = _rows(db, "SELECT * FROM payment_review_events")
    assert len(reviews) == 1
    assert reviews[0]["reason"] == "amount_currency_mismatch"

    # Currency mismatch (normalized compare still catches differences).
    response = _post_webhook(
        client, _checkout_event("evt_currency", amount_total=2400, currency="eur")
    )
    assert response.status_code == 200
    assert response.json()["outcome"] == "needs_review"
    assert _rows(db, "SELECT reason FROM payment_review_events ORDER BY rowid")[-1][
        "reason"
    ] == "amount_currency_mismatch"

    # Conflicting ledger (pre-existing non-unpaid row) wins precedence over late fallback.
    asyncio.run(
        db.execute(
            "UPDATE payments SET status = 'paid' WHERE id = ?",
            (PAYMENT_ID,),
        )
    )
    response = _post_webhook(client, _checkout_event("evt_ledger"))
    assert response.status_code == 200
    assert response.json()["outcome"] == "needs_review"
    hook = _row(
        db, "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_ledger'"
    )
    assert hook is not None and hook["review_reason"] == "ledger_conflict"
    reviews = _rows(db, "SELECT * FROM payment_review_events ORDER BY rowid")
    assert reviews[-1]["reason"] == "ledger_conflict"
    # Session/order remained untouched by the conflicting settlement.
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "open"
    assert _row(db, "SELECT payment_status FROM orders WHERE id = ?", (ORDER_ID,))[
        "payment_status"
    ] == "unpaid"


def test_webhook_metadata_mismatch_never_mutates_and_has_precedence(
    client: TestClient, db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db)
    before_session = _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,))
    before_order = _row(db, "SELECT * FROM orders WHERE id = ?", (ORDER_ID,))
    before_payment = _row(db, "SELECT * FROM payments WHERE id = ?", (PAYMENT_ID,))

    response = _post_webhook(
        client,
        _checkout_event(
            "evt_meta",
            metadata={"order_id": "other-order", "payment_session_id": SESSION_ID},
        ),
    )
    assert response.status_code == 200
    assert response.json()["outcome"] == "needs_review"
    assert _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,)) == before_session
    assert _row(db, "SELECT * FROM orders WHERE id = ?", (ORDER_ID,)) == before_order
    assert _row(db, "SELECT * FROM payments WHERE id = ?", (PAYMENT_ID,)) == before_payment
    events = _rows(db, "SELECT * FROM payment_events WHERE payment_id = ?", (PAYMENT_ID,))
    assert len(events) == 1
    hook = _row(
        db, "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_meta'"
    )
    assert hook is not None
    assert hook["base_outcome"] == "needs_review"
    assert hook["review_reason"] == "metadata_mismatch"
    assert hook["transition_applied"] == 0
    assert hook["outcome"] == "needs_review"
    reviews = _rows(db, "SELECT * FROM payment_review_events")
    assert len(reviews) == 1 and reviews[0]["reason"] == "metadata_mismatch"

    # Non-success metadata mismatch is ignored.
    response = _post_webhook(
        client,
        _checkout_event(
            "evt_meta_unpaid",
            payment_status="unpaid",
            metadata={"payment_session_id": "wrong"},
        ),
    )
    assert response.status_code == 200
    assert response.json()["outcome"] == "ignored"
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "open"

    # Metadata mismatch on an already paid order still takes precedence over ignored.
    asyncio.run(
        db.execute(
            "UPDATE payment_sessions SET status = 'succeeded', paid_at = ? WHERE id = ?",
            (WEBHOOK_NOW, SESSION_ID),
        )
    )
    asyncio.run(
        db.execute(
            "UPDATE orders SET payment_status = 'paid' WHERE id = ?", (ORDER_ID,)
        )
    )
    asyncio.run(
        db.execute("UPDATE payments SET status = 'paid' WHERE id = ?", (PAYMENT_ID,))
    )
    asyncio.run(
        db.execute(
            "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
            "provider_event_id, created_at) VALUES ('pe-paid', ?, ?, 'paid', 'system', NULL, ?)",
            (BAR_ID, PAYMENT_ID, WEBHOOK_NOW),
        )
    )
    response = _post_webhook(
        client,
        _checkout_event("evt_meta_paid", metadata={"order_id": "wrong"}),
    )
    assert response.status_code == 200
    assert response.json()["outcome"] == "needs_review"
    hook = _row(
        db, "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_meta_paid'"
    )
    assert hook is not None and hook["review_reason"] == "metadata_mismatch"


def test_webhook_mirror_replay_after_resolution_is_idempotent(
    client: TestClient, db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db)
    event = _checkout_event("evt_review", amount_total=1)
    response = _post_webhook(client, event)
    assert response.status_code == 200
    assert response.json()["outcome"] == "needs_review"
    reviews = _rows(db, "SELECT * FROM payment_review_events")
    assert len(reviews) == 1
    review_id = reviews[0]["id"]
    asyncio.run(
        db.execute(
            "UPDATE payment_review_events SET resolution_status = 'resolved', "
            "resolved_at = ? WHERE id = ?",
            (WEBHOOK_NOW, review_id),
        )
    )
    replay = _post_webhook(client, event)
    assert replay.status_code == 200
    assert replay.json()["outcome"] == "needs_review"
    reviews = _rows(db, "SELECT * FROM payment_review_events")
    assert len(reviews) == 1
    assert reviews[0]["resolution_status"] == "resolved"
    assert len(_webhook_rows(db)) == 1


class _CrashAfterMainBatch:
    """Persist the main batch then simulate a crash before finalize."""

    def __init__(self, inner: LocalDatabase) -> None:
        self._inner = inner
        self.crashed = False

    async def fetch_all(self, sql, params=()):
        return await self._inner.fetch_all(sql, params)

    async def fetch_one(self, sql, params=()):
        return await self._inner.fetch_one(sql, params)

    async def execute(self, sql, params=()):
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements):
        await self._inner.execute_many(statements)

    async def batch(self, statements):
        await self._inner.batch(statements)

    async def batch_changes(self, statements):
        if not self.crashed:
            self.crashed = True
            await self._inner.batch_changes(statements)
            raise RuntimeError("simulated crash before finalize")
        return await self._inner.batch_changes(statements)


def test_webhook_crash_replay_finalizes_from_stored_marker(
    db: LocalDatabase, client: TestClient, webhook_env: None
) -> None:
    _seed_webhook_rows(db)
    event = _checkout_event("evt_crash_paid", metadata={})
    crashing = _CrashAfterMainBatch(db)
    with pytest.raises(RuntimeError):
        asyncio.run(process_webhook_event(crashing, event, provider_name="stub"))
    stored = _row(
        db, "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_crash_paid'"
    )
    assert stored is not None
    assert stored["outcome"] == "received"
    assert stored["transition_applied"] == 1
    # State mutations already committed with the marker.
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "succeeded"

    replay = _post_webhook(client, event)
    assert replay.status_code == 200
    assert replay.json()["outcome"] == "processed"
    stored = _row(
        db, "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_crash_paid'"
    )
    assert stored is not None and stored["outcome"] == "processed"
    assert _rows(db, "SELECT * FROM payment_review_events") == []


def test_webhook_crash_replay_lost_race_finalizes_needs_review_with_mirror(
    db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db, session_status="cancelled")
    event = _checkout_event("evt_crash_late", metadata={})
    crashing = _CrashAfterMainBatch(db)
    with pytest.raises(RuntimeError):
        asyncio.run(process_webhook_event(crashing, event, provider_name="stub"))
    stored = _row(
        db, "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_crash_late'"
    )
    assert stored is not None
    assert stored["outcome"] == "received"
    assert stored["transition_applied"] == 0
    assert stored["base_outcome"] == "needs_review"
    assert stored["review_reason"] == "late_settlement"

    outcome = asyncio.run(process_webhook_event(db, event, provider_name="stub"))
    assert outcome == "needs_review"
    stored = _row(
        db, "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_crash_late'"
    )
    assert stored is not None and stored["outcome"] == "needs_review"
    reviews = _rows(db, "SELECT * FROM payment_review_events")
    assert len(reviews) == 1 and reviews[0]["reason"] == "late_settlement"
    # Replay again is still a single mirror row.
    assert asyncio.run(process_webhook_event(db, event, provider_name="stub")) == "needs_review"
    assert len(_rows(db, "SELECT * FROM payment_review_events")) == 1


def test_webhook_crash_processing_event_superseded_stays_processed(
    db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db)
    processing_event = _checkout_event(
        "evt_crash_processing", payment_status="unpaid", metadata={}
    )
    crashing = _CrashAfterMainBatch(db)
    with pytest.raises(RuntimeError):
        asyncio.run(process_webhook_event(crashing, processing_event, provider_name="stub"))
    # A later settlement changes final state before the processing event finalizes.
    asyncio.run(
        process_webhook_event(
            db,
            _checkout_event("evt_later_paid", metadata={}),
            provider_name="stub",
        )
    )
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "succeeded"
    outcome = asyncio.run(process_webhook_event(db, processing_event, provider_name="stub"))
    assert outcome == "processed"
    stored = _row(
        db,
        "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_crash_processing'",
    )
    assert stored is not None and stored["outcome"] == "processed"


def test_webhook_duplicate_received_event_with_ignored_base_finalizes_ignored(
    db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(
        db,
        session_status="succeeded",
        order_payment_status="paid",
        payment_status="paid",
        payment_event_status="paid",
    )
    event = _checkout_event("evt_dup_crash", metadata={})
    crashing = _CrashAfterMainBatch(db)
    with pytest.raises(RuntimeError):
        asyncio.run(process_webhook_event(crashing, event, provider_name="stub"))
    stored = _row(
        db, "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_dup_crash'"
    )
    assert stored is not None
    assert stored["outcome"] == "received"
    assert stored["transition_applied"] == 0
    assert stored["base_outcome"] == "ignored"
    outcome = asyncio.run(process_webhook_event(db, event, provider_name="stub"))
    assert outcome == "ignored"
    stored = _row(
        db, "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_dup_crash'"
    )
    assert stored is not None and stored["outcome"] == "ignored"
    assert _rows(db, "SELECT * FROM payment_review_events") == []


def test_webhook_is_accepted_while_kill_switch_is_active(
    client: TestClient, db: LocalDatabase, webhook_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_webhook_rows(db)
    monkeypatch.setenv("PAYMENTS_KILL_SWITCH", "1")
    response = _post_webhook(client, _checkout_event("evt_kill", metadata={}))
    assert response.status_code == 200
    assert response.json()["outcome"] == "processed"


def test_webhook_settlement_without_existing_ledger_row(
    db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db, payment_row=False)
    outcome = asyncio.run(
        process_webhook_event(
            db, _checkout_event("evt_no_ledger", metadata={}), provider_name="stub"
        )
    )
    assert outcome == "processed"
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "succeeded"
    assert _row(db, "SELECT payment_status FROM orders WHERE id = ?", (ORDER_ID,))[
        "payment_status"
    ] == "paid"
    assert _rows(db, "SELECT * FROM payments") == []


def test_webhook_comp_void_race_records_needs_review(
    db: LocalDatabase, webhook_env: None
) -> None:
    _seed_webhook_rows(db, session_status="cancelled", order_payment_status="void")
    outcome = asyncio.run(
        process_webhook_event(
            db, _checkout_event("evt_race", metadata={}), provider_name="stub"
        )
    )
    assert outcome == "needs_review"
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "cancelled"
    assert _row(db, "SELECT payment_status FROM orders WHERE id = ?", (ORDER_ID,))[
        "payment_status"
    ] == "void"
    reviews = _rows(db, "SELECT * FROM payment_review_events")
    assert len(reviews) == 1
    assert reviews[0]["reason"] == "late_settlement"


def test_batch_changes_local_returns_counts_and_rolls_back() -> None:
    database = LocalDatabase(":memory:")
    try:
        now = "2026-12-29T10:00:00Z"
        insert_bar = (
            "INSERT INTO bars (id, slug, name, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)"
        )
        # Use a minimal table instead of loading migrations.
        asyncio.run(database.execute("CREATE TABLE items (id TEXT PRIMARY KEY, name TEXT)"))
        counts = asyncio.run(
            database.batch_changes(
                [
                    ("INSERT INTO items (id, name) VALUES (?, ?)", ("a", "A")),
                    ("INSERT INTO items (id, name) VALUES (?, ?)", ("b", "B")),
                    ("UPDATE items SET name = ? WHERE id = ?", ("A2", "a")),
                    ("UPDATE items SET name = ? WHERE id = ?", ("missing", "z")),
                ]
            )
        )
        assert counts == [1, 1, 1, 0]
        with pytest.raises(sqlite3.IntegrityError):
            asyncio.run(
                database.batch_changes(
                    [
                        ("UPDATE items SET name = ? WHERE id = ?", ("B2", "b")),
                        ("INSERT INTO items (id, name) VALUES (?, ?)", ("a", "dup")),
                    ]
                )
            )
        assert _row(database, "SELECT name FROM items WHERE id = 'b'") == {"name": "B"}
        assert _row(database, "SELECT COUNT(*) AS n FROM items") == {"n": 2}
        # Existing batch behavior is unchanged (returns None, commits atomically).
        assert asyncio.run(
            database.batch([("INSERT INTO items (id, name) VALUES (?, ?)", ("c", "C"))])
        ) is None
        assert _row(database, "SELECT COUNT(*) AS n FROM items") == {"n": 3}
        _ = now, insert_bar
    finally:
        database.close()


class _FakeD1Stmt:
    def __init__(self, sql: str, params: tuple = ()) -> None:
        self.sql = sql
        self.params = params

    def bind(self, *params):
        return _FakeD1Stmt(self.sql, params)


class _FakeD1Binding:
    def __init__(self) -> None:
        self.calls: list[list[tuple[str, tuple]]] = []
        self.changes = [1, 0, 3]

    def prepare(self, sql: str):
        return _FakeD1Stmt(sql)

    async def batch(self, stmts):
        self.calls.append([(stmt.sql, stmt.params) for stmt in stmts])
        return [
            {"success": True, "meta": {"changes": self.changes[i % len(self.changes)]}}
            for i in range(len(stmts))
        ]


def test_batch_changes_d1_adapter_contract() -> None:
    binding = _FakeD1Binding()
    database = D1Database(binding)
    statements = [
        ("UPDATE t SET x = ? WHERE id = ?", (1, "a")),
        ("UPDATE t SET x = ? WHERE id = ?", (2, "b")),
        ("UPDATE t SET x = ? WHERE id = ?", (3, "c")),
    ]
    assert asyncio.run(database.batch_changes(statements)) == [1, 0, 3]
    assert binding.calls[0] == [
        ("UPDATE t SET x = ? WHERE id = ?", (1, "a")),
        ("UPDATE t SET x = ? WHERE id = ?", (2, "b")),
        ("UPDATE t SET x = ? WHERE id = ?", (3, "c")),
    ]
    assert asyncio.run(database.batch(statements)) is None
    assert len(binding.calls) == 2


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"payment_status": None},
        {"amount_total": None},
        {"currency": None},
        {"metadata": "not-a-dict"},
    ],
)
@pytest.mark.parametrize("provider_session_id", [PROVIDER_SESSION_ID, "stub_cs_unmatched"])
def test_webhook_malformed_supported_payload_returns_400_matched_and_unmatched(
    client: TestClient,
    db: LocalDatabase,
    webhook_env: None,
    bad_fields: dict[str, Any],
    provider_session_id: str,
) -> None:
    _seed_webhook_rows(db)
    before_session = _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,))
    before_order = _row(db, "SELECT * FROM orders WHERE id = ?", (ORDER_ID,))
    before_payment = _row(db, "SELECT * FROM payments WHERE id = ?", (PAYMENT_ID,))
    event = _checkout_event(
        "evt_malformed",
        provider_session_id=provider_session_id,
        **bad_fields,
    )
    response = _post_webhook(client, event)
    assert response.status_code == 400
    assert "Malformed Stripe webhook payload" in response.text
    assert _webhook_rows(db) == []
    assert _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,)) == before_session
    assert _row(db, "SELECT * FROM orders WHERE id = ?", (ORDER_ID,)) == before_order
    assert _row(db, "SELECT * FROM payments WHERE id = ?", (PAYMENT_ID,)) == before_payment


def test_webhook_stripe_mode_uses_stripe_webhook_secret(
    client: TestClient,
    db: LocalDatabase,
    webhook_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_webhook_rows(db, provider="stripe")
    stripe_webhook_secret = "whsec_route_secret"
    monkeypatch.setenv("PAYMENT_PROVIDER", "stripe")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_route")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", stripe_webhook_secret)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.com")
    before_session = _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,))
    before_order = _row(db, "SELECT * FROM orders WHERE id = ?", (ORDER_ID,))
    event = _checkout_event("evt_stripe_sig", metadata={})

    # The stub PAYMENT_PROVIDER_SECRET is never accepted in stripe mode.
    rejected = _post_webhook(client, event, secret=STUB_SECRET)
    assert rejected.status_code == 400
    assert _webhook_rows(db) == []
    assert _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,)) == before_session
    assert _row(db, "SELECT * FROM orders WHERE id = ?", (ORDER_ID,)) == before_order

    accepted = _post_webhook(client, event, secret=stripe_webhook_secret)
    assert accepted.status_code == 200
    assert accepted.json()["outcome"] == "processed"
    assert _row(db, "SELECT status FROM payment_sessions WHERE id = ?", (SESSION_ID,))[
        "status"
    ] == "succeeded"
    assert _row(db, "SELECT payment_status FROM orders WHERE id = ?", (ORDER_ID,))[
        "payment_status"
    ] == "paid"
    hooks = _webhook_rows(db)
    assert len(hooks) == 1
    assert hooks[0]["provider_event_id"] == "evt_stripe_sig"


@pytest.mark.parametrize(
    "seed_kwargs",
    [
        {"payment_amount": 1000},
        {"payment_currency": "EUR"},
        {"payment_event_status": "paid"},
    ],
    ids=["ledger_amount", "ledger_currency", "ledger_paid_event"],
)
def test_webhook_ledger_amount_currency_and_paid_event_conflicts_need_review(
    client: TestClient,
    db: LocalDatabase,
    webhook_env: None,
    seed_kwargs: dict[str, Any],
) -> None:
    _seed_webhook_rows(db, **seed_kwargs)
    before_session = _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,))
    before_order = _row(db, "SELECT * FROM orders WHERE id = ?", (ORDER_ID,))
    before_payment = _row(db, "SELECT * FROM payments WHERE id = ?", (PAYMENT_ID,))
    before_events = _rows(
        db, "SELECT * FROM payment_events WHERE payment_id = ? ORDER BY rowid", (PAYMENT_ID,)
    )
    response = _post_webhook(client, _checkout_event("evt_ledger_guard", metadata={}))
    assert response.status_code == 200
    assert response.json()["outcome"] == "needs_review"

    hook = _row(
        db,
        "SELECT * FROM payment_webhook_events WHERE provider_event_id = 'evt_ledger_guard'",
    )
    assert hook is not None
    assert hook["base_outcome"] == "needs_review"
    assert hook["review_reason"] == "ledger_conflict"
    assert hook["transition_applied"] == 0
    assert hook["outcome"] == "needs_review"
    assert _row(db, "SELECT * FROM payment_sessions WHERE id = ?", (SESSION_ID,)) == before_session
    assert _row(db, "SELECT * FROM orders WHERE id = ?", (ORDER_ID,)) == before_order
    assert _row(db, "SELECT * FROM payments WHERE id = ?", (PAYMENT_ID,)) == before_payment
    assert (
        _rows(
            db,
            "SELECT * FROM payment_events WHERE payment_id = ? ORDER BY rowid",
            (PAYMENT_ID,),
        )
        == before_events
    )
    reviews = _rows(db, "SELECT * FROM payment_review_events")
    assert len(reviews) == 1
    assert reviews[0]["source"] == "webhook"
    assert reviews[0]["reason"] == "ledger_conflict"
    assert reviews[0]["provider_event_id"] == "evt_ledger_guard"
    assert reviews[0]["order_id"] == ORDER_ID
    assert reviews[0]["payment_session_id"] == SESSION_ID
