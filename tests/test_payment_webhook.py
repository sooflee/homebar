"""Tests for the pure Stripe webhook verification and parsing core (issue #285)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from payments import (
    MAX_WEBHOOK_BODY_BYTES,
    STRIPE_SIGNATURE_TOLERANCE_SECONDS,
    StripeWebhookConfigError,
    StripeWebhookError,
    parse_stripe_event,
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
