from __future__ import annotations

import asyncio
import re
import time

import pytest
from fastapi.testclient import TestClient

from auth import SESSION_COOKIE, STAFF_SESSION_COOKIE, sign_session
from local_db import LocalDatabase
from main import create_app
from payments import (
    currency_exponent,
    is_supported_currency,
    is_zero_decimal_currency,
    menu_price_digest,
)

SECRET = "test-session-secret"
NOW = "2026-12-28T12:00:00Z"
SIGNUP = {
    "email": "host@example.com",
    "password": "correct horse",
    "bar_name": "My Bar",
    "slug": "my-bar",
}
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")
ALLOWED_CURRENCIES = {
    "JPY": 0,
    "KRW": 0,
    "USD": 2,
    "EUR": 2,
    "GBP": 2,
    "CAD": 2,
    "AUD": 2,
    "NZD": 2,
}
DENIED_CURRENCIES = [
    "BHD",
    "IQD",
    "JOD",
    "KWD",
    "LYD",
    "OMR",
    "TND",
    "MGA",
    "MRU",
    "ISK",
    "VND",
    "CLP",
    "SEK",
    "CHF",
    "ZZZ",
]


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    for name in ("PAYMENT_PROVIDER", "PAYMENT_PROVIDER_SECRET", "HOMEBAR_LOCAL_DB"):
        monkeypatch.delenv(name, raising=False)


def _configure_stub_provider(
    monkeypatch: pytest.MonkeyPatch, *, secret: str = "test-stub-provider-secret"
) -> None:
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-test.db")
    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", secret)


def _signup(client: TestClient, **overrides) -> tuple[dict, str]:
    response = client.post("/api/auth/signup", json={**SIGNUP, **overrides})
    assert response.status_code == 201
    token = response.cookies[SESSION_COOKIE]
    client.cookies.clear()
    return response.json(), token


def _headers(token: str) -> dict[str, str]:
    return {"Cookie": f"{SESSION_COOKIE}={token}"}


def _patch_bar(client: TestClient, token: str, body: dict):
    return client.patch("/api/admin/bar", json=body, headers=_headers(token))


def _post_reentry(client: TestClient, token: str, body: dict):
    return client.post("/api/admin/bar/price-reentry", json=body, headers=_headers(token))


def _bar_row(db: LocalDatabase, bar_id: str) -> dict:
    row = asyncio.run(db.fetch_one("SELECT * FROM bars WHERE id = ?", (bar_id,)))
    assert row is not None
    return row


def _insert_category(db: LocalDatabase, bar_id: str, category_id: str = "cat-1") -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO categories (id, bar_id, name, sort_order, created_at, updated_at) "
            "VALUES (?, ?, 'Classics', 0, ?, ?)",
            (category_id, bar_id, NOW, NOW),
        )
    )


def _insert_drink(
    db: LocalDatabase,
    bar_id: str,
    drink_id: str,
    price_cents: int,
    *,
    category_id: str,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, category_id, name, description, price_cents, "
            "image_url, is_available, sort_order, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, '', ?, '', 1, 0, ?, ?)",
            (drink_id, bar_id, category_id, f"Drink {drink_id}", price_cents, NOW, NOW),
        )
    )


def _setup_menu(
    db: LocalDatabase, bar_id: str, prices: dict[str, int]
) -> tuple[int, str, list[dict]]:
    category_id = f"cat-{bar_id}"
    _insert_category(db, bar_id, category_id)
    for drink_id, price_cents in prices.items():
        _insert_drink(db, bar_id, drink_id, price_cents, category_id=category_id)
    return _menu_snapshot(db, bar_id)


def _menu_snapshot(db: LocalDatabase, bar_id: str) -> tuple[int, str, list[dict]]:
    row = _bar_row(db, bar_id)
    drinks = asyncio.run(
        db.fetch_all(
            "SELECT id AS drink_id, price_cents FROM drinks WHERE bar_id = ? ORDER BY id ASC",
            (bar_id,),
        )
    )
    return row["menu_version"], menu_price_digest(drinks), drinks


def _audit_rows(db: LocalDatabase, bar_id: str) -> list[dict]:
    return asyncio.run(
        db.fetch_all(
            "SELECT * FROM price_reentry_events WHERE bar_id = ? ORDER BY rowid ASC",
            (bar_id,),
        )
    )


def _reentry_body(
    prices: list[dict],
    *,
    currency: str = "JPY",
    base_menu_version: int,
    base_menu_digest: str,
) -> dict:
    return {
        "currency": currency,
        "base_menu_version": base_menu_version,
        "base_menu_digest": base_menu_digest,
        "prices": prices,
    }


@pytest.mark.parametrize(("currency", "exponent"), sorted(ALLOWED_CURRENCIES.items()))
def test_currency_allowlist_helpers_accept_allowed(currency: str, exponent: int) -> None:
    assert currency_exponent(currency) == exponent
    assert is_supported_currency(currency) is True
    assert is_zero_decimal_currency(currency) is (exponent == 0)


@pytest.mark.parametrize("currency", DENIED_CURRENCIES)
def test_currency_allowlist_helpers_reject_denied(currency: str) -> None:
    assert currency_exponent(currency) is None
    assert is_supported_currency(currency) is False
    assert is_zero_decimal_currency(currency) is False


@pytest.mark.parametrize(("code", "exponent"), sorted(ALLOWED_CURRENCIES.items()))
def test_currency_allowlist_allowed_endpoints(
    client: TestClient, db: LocalDatabase, code: str, exponent: int
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    patched = _patch_bar(client, token, {"currency": code})
    assert patched.status_code == 200
    assert patched.json()["currency"] == code
    assert patched.json()["price_exponent_mode"] == "legacy_100"
    assert patched.json()["price_reentry_pending"] is (exponent == 0)

    version, digest, _ = _setup_menu(db, bar_id, {"drink-1": 1200})
    response = _post_reentry(
        client,
        token,
        _reentry_body(
            [{"drink_id": "drink-1", "price_cents": 500}],
            currency=code,
            base_menu_version=version,
            base_menu_digest=digest,
        ),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["currency"] == code
    assert body["price_exponent_mode"] == "minor_units"
    assert body["price_reentry_pending"] is False
    assert body["menu_version"] == version + 1
    assert body["menu_digest"] == menu_price_digest(
        [{"drink_id": "drink-1", "price_cents": 500}]
    )
    row = _bar_row(db, bar_id)
    assert row["currency"] == code
    assert row["price_exponent_mode"] == "minor_units"
    assert row["price_reentry_pending"] == 0
    assert len(_audit_rows(db, bar_id)) == 1


@pytest.mark.parametrize("code", DENIED_CURRENCIES)
def test_currency_allowlist_denied_endpoints(
    client: TestClient, db: LocalDatabase, code: str
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    before = _bar_row(db, bar_id)
    patched = _patch_bar(client, token, {"currency": code})
    assert patched.status_code == 422
    assert patched.json() == {"detail": "Unsupported currency"}
    assert _bar_row(db, bar_id) == before

    version, digest, _ = _setup_menu(db, bar_id, {"drink-1": 1200})
    before_reentry = _bar_row(db, bar_id)
    reentry = _post_reentry(
        client,
        token,
        _reentry_body(
            [{"drink_id": "drink-1", "price_cents": 500}],
            currency=code,
            base_menu_version=version,
            base_menu_digest=digest,
        ),
    )
    assert reentry.status_code == 422
    assert reentry.json() == {"detail": "Unsupported currency"}
    assert _bar_row(db, bar_id) == before_reentry
    assert _audit_rows(db, bar_id) == []


def test_patch_bar_rejects_cross_exponent_currency_change_while_enabled(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    assert _patch_bar(client, token, {"payments_enabled": True}).status_code == 200
    before = _bar_row(db, bar_id)

    response = _patch_bar(client, token, {"currency": "JPY"})
    assert response.status_code == 409
    assert "Cross-exponent" in response.json()["detail"]
    assert _bar_row(db, bar_id) == before

    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'minor_units' "
            "WHERE id = ?",
            (bar_id,),
        )
    )
    before = _bar_row(db, bar_id)
    response = _patch_bar(client, token, {"currency": "USD"})
    assert response.status_code == 409
    assert "Cross-exponent" in response.json()["detail"]
    assert _bar_row(db, bar_id) == before


def test_patch_bar_allows_same_exponent_currency_change_while_enabled(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    assert _patch_bar(client, token, {"payments_enabled": True}).status_code == 200

    response = _patch_bar(client, token, {"currency": "EUR"})
    assert response.status_code == 200
    assert response.json()["currency"] == "EUR"
    assert response.json()["price_exponent_mode"] == "legacy_100"
    row = _bar_row(db, bar_id)
    assert row["currency"] == "EUR"
    assert row["price_reentry_pending"] == 0


def test_patch_bar_disabled_cross_exponent_sets_pending_and_resets_mode(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    _insert_category(db, bar_id, f"cat-{bar_id}")
    _insert_drink(db, bar_id, "drink-1", 1200, category_id=f"cat-{bar_id}")
    asyncio.run(
        db.execute(
            "UPDATE bars SET price_exponent_mode = 'minor_units' WHERE id = ?",
            (bar_id,),
        )
    )

    response = _patch_bar(client, token, {"currency": "JPY"})
    assert response.status_code == 200
    assert response.json()["currency"] == "JPY"
    assert response.json()["price_exponent_mode"] == "legacy_100"
    row = _bar_row(db, bar_id)
    assert row["currency"] == "JPY"
    assert row["price_exponent_mode"] == "legacy_100"
    assert row["price_reentry_pending"] == 1
    drinks = asyncio.run(
        db.fetch_all("SELECT id, price_cents FROM drinks WHERE bar_id = ?", (bar_id,))
    )
    assert drinks == [{"id": "drink-1", "price_cents": 1200}]

    before = _bar_row(db, bar_id)
    enable = _patch_bar(client, token, {"payments_enabled": True})
    assert enable.status_code == 409
    assert enable.json() == {
        "detail": "Price re-entry is required before enabling payments"
    }
    assert _bar_row(db, bar_id) == before


def test_disable_cross_exponent_change_reentry_then_enable_flow(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    version, digest, _ = _setup_menu(db, bar_id, {"drink-1": 1200})
    assert _patch_bar(client, token, {"payments_enabled": True}).status_code == 200
    assert _patch_bar(client, token, {"payments_enabled": False}).status_code == 200

    changed = _patch_bar(client, token, {"currency": "JPY"})
    assert changed.status_code == 200
    assert changed.json()["price_exponent_mode"] == "legacy_100"
    assert changed.json()["price_reentry_pending"] is True
    row = _bar_row(db, bar_id)
    assert row["currency"] == "JPY"
    assert row["price_exponent_mode"] == "legacy_100"
    assert row["price_reentry_pending"] == 1
    assert _patch_bar(client, token, {"payments_enabled": True}).status_code == 409

    reentry = _post_reentry(
        client,
        token,
        _reentry_body(
            [{"drink_id": "drink-1", "price_cents": 500}],
            currency="JPY",
            base_menu_version=version,
            base_menu_digest=digest,
        ),
    )
    assert reentry.status_code == 200
    assert reentry.json()["price_exponent_mode"] == "minor_units"
    assert reentry.json()["price_reentry_pending"] is False
    assert reentry.json()["menu_version"] == version + 1
    row = _bar_row(db, bar_id)
    assert row["currency"] == "JPY"
    assert row["price_exponent_mode"] == "minor_units"
    assert row["price_reentry_pending"] == 0
    assert len(_audit_rows(db, bar_id)) == 1

    enabled = _patch_bar(client, token, {"payments_enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["payments_enabled"] is True
    assert enabled.json()["price_exponent_mode"] == "minor_units"
    assert enabled.json()["price_reentry_pending"] is False
    row = _bar_row(db, bar_id)
    assert row["payments_enabled"] == 1
    assert row["price_reentry_pending"] == 0
    assert len(_audit_rows(db, bar_id)) == 1


def test_admin_bar_exposes_menu_version_and_digest_for_reentry(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    version, digest, _ = _setup_menu(db, bar_id, {"drink-1": 1200, "drink-2": 900})
    got = client.get("/api/admin/bar", headers=_headers(token))
    assert got.status_code == 200
    body = got.json()
    assert body["menu_version"] == version
    assert body["menu_digest"] == digest
    assert body["price_reentry_pending"] is False
    assert body["price_reentry_at"] is None

    changed = _patch_bar(client, token, {"currency": "JPY"})
    assert changed.status_code == 200
    assert changed.json()["price_reentry_pending"] is True
    after_change = client.get("/api/admin/bar", headers=_headers(token)).json()
    assert after_change["menu_version"] == version
    assert after_change["menu_digest"] == digest
    assert after_change["price_reentry_pending"] is True
    assert after_change["price_exponent_mode"] == "legacy_100"

    reentry = _post_reentry(
        client,
        token,
        _reentry_body(
            [
                {"drink_id": "drink-1", "price_cents": 500},
                {"drink_id": "drink-2", "price_cents": 300},
            ],
            currency=after_change["currency"],
            base_menu_version=after_change["menu_version"],
            base_menu_digest=after_change["menu_digest"],
        ),
    )
    assert reentry.status_code == 200
    final = reentry.json()
    assert final["menu_version"] == version + 2
    assert final["menu_digest"] == menu_price_digest(
        [
            {"drink_id": "drink-1", "price_cents": 500},
            {"drink_id": "drink-2", "price_cents": 300},
        ]
    )
    assert final["price_reentry_pending"] is False
    assert TIMESTAMP_Z.fullmatch(final["price_reentry_at"])
    patched = _patch_bar(client, token, {"tagline": "Fresh"})
    assert patched.status_code == 200
    assert patched.json()["menu_version"] == version + 2
    assert patched.json()["menu_digest"] == final["menu_digest"]


def test_patch_bar_pending_marker_blocks_enable_even_for_two_decimal_bar(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    asyncio.run(
        db.execute(
            "UPDATE bars SET price_reentry_pending = 1 WHERE id = ?", (bar_id,)
        )
    )
    before = _bar_row(db, bar_id)
    response = _patch_bar(client, token, {"payments_enabled": True})
    assert response.status_code == 409
    assert response.json() == {
        "detail": "Price re-entry is required before enabling payments"
    }
    assert _bar_row(db, bar_id) == before


def test_patch_bar_zero_decimal_legacy_blocks_enable_until_minor_units(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'legacy_100', "
            "price_reentry_pending = 0 WHERE id = ?",
            (bar_id,),
        )
    )
    before = _bar_row(db, bar_id)
    blocked = _patch_bar(client, token, {"payments_enabled": True})
    assert blocked.status_code == 409
    assert blocked.json() == {
        "detail": "Price re-entry is required before enabling payments"
    }
    assert _bar_row(db, bar_id) == before

    asyncio.run(
        db.execute(
            "UPDATE bars SET price_exponent_mode = 'minor_units' WHERE id = ?",
            (bar_id,),
        )
    )
    enabled = _patch_bar(client, token, {"payments_enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["payments_enabled"] is True
    assert enabled.json()["price_exponent_mode"] == "minor_units"


def test_patch_bar_enable_rejects_unsupported_stored_currency(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    asyncio.run(
        db.execute("UPDATE bars SET currency = 'CHF' WHERE id = ?", (bar_id,))
    )
    before = _bar_row(db, bar_id)
    response = _patch_bar(
        client, token, {"payments_enabled": True, "tagline": "Should not write"}
    )
    assert response.status_code == 422
    assert response.json() == {"detail": "Unsupported currency"}
    assert _bar_row(db, bar_id) == before


def test_patch_bar_confirm_price_reentry_boolean_never_flips_mode(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    asyncio.run(
        db.execute("UPDATE bars SET currency = 'JPY' WHERE id = ?", (bar_id,))
    )
    before = _bar_row(db, bar_id)
    response = _patch_bar(
        client,
        token,
        {"confirm_price_reentry": True, "price_exponent_mode": "minor_units"},
    )
    assert response.status_code == 200
    assert response.json()["price_exponent_mode"] == "legacy_100"
    assert _bar_row(db, bar_id) == before
    enable = _patch_bar(client, token, {"payments_enabled": True})
    assert enable.status_code == 409


def test_price_reentry_updates_prices_state_and_audit_atomically(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    base_version, base_digest, _ = _setup_menu(
        db, bar_id, {"drink-1": 1200, "drink-2": 900}
    )

    response = _post_reentry(
        client,
        token,
        _reentry_body(
            [
                {"drink_id": "drink-2", "price_cents": 300},
                {"drink_id": "drink-1", "price_cents": 500},
            ],
            base_menu_version=base_version,
            base_menu_digest=base_digest,
        ),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == bar_id
    assert body["currency"] == "JPY"
    assert body["price_exponent_mode"] == "minor_units"
    assert body["price_reentry_pending"] is False
    assert TIMESTAMP_Z.fullmatch(body["price_reentry_at"])
    assert body["menu_version"] == base_version + 2
    assert body["payments_configured"] is False

    drinks = asyncio.run(
        db.fetch_all(
            "SELECT id, price_cents FROM drinks WHERE bar_id = ? ORDER BY id ASC",
            (bar_id,),
        )
    )
    assert drinks == [
        {"id": "drink-1", "price_cents": 500},
        {"id": "drink-2", "price_cents": 300},
    ]
    row = _bar_row(db, bar_id)
    assert row["currency"] == "JPY"
    assert row["price_exponent_mode"] == "minor_units"
    assert row["price_reentry_pending"] == 0
    assert row["price_reentry_at"] == body["price_reentry_at"]
    assert row["updated_at"] == body["price_reentry_at"]
    assert row["menu_version"] == base_version + 2

    events = _audit_rows(db, bar_id)
    assert len(events) == 1
    event = events[0]
    assert UUID4_HEX.fullmatch(event["id"])
    assert event["bar_id"] == bar_id
    assert event["actor_admin_id"] == signup["user"]["id"]
    assert event["from_currency"] == "USD"
    assert event["to_currency"] == "JPY"
    assert event["base_menu_version"] == base_version
    assert event["new_menu_version"] == base_version + 2
    assert event["price_count"] == 2
    assert event["price_digest"] == menu_price_digest(
        [
            {"drink_id": "drink-1", "price_cents": 500},
            {"drink_id": "drink-2", "price_cents": 300},
        ]
    )
    assert event["created_at"] == body["price_reentry_at"]

    _configure_stub_provider(monkeypatch)
    enabled = _patch_bar(client, token, {"payments_enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["payments_enabled"] is True


def test_price_reentry_same_currency_zero_decimal_bar_then_enable(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'legacy_100', "
            "price_reentry_pending = 0 WHERE id = ?",
            (bar_id,),
        )
    )
    base_version, base_digest, _ = _setup_menu(db, bar_id, {"drink-1": 1200})
    response = _post_reentry(
        client,
        token,
        _reentry_body(
            [{"drink_id": "drink-1", "price_cents": 500}],
            currency="JPY",
            base_menu_version=base_version,
            base_menu_digest=base_digest,
        ),
    )
    assert response.status_code == 200
    assert response.json()["price_exponent_mode"] == "minor_units"
    assert response.json()["price_reentry_pending"] is False
    enabled = _patch_bar(client, token, {"payments_enabled": True})
    assert enabled.status_code == 200


def test_price_reentry_requires_admin_and_bar_scoped_manifest(
    client: TestClient, db: LocalDatabase
) -> None:
    signup_a, token_a = _signup(client)
    signup_b, _token_b = _signup(
        client, email="other@example.com", bar_name="Bar B", slug="bar-b"
    )
    bar_a = signup_a["bar"]["id"]
    bar_b = signup_b["bar"]["id"]
    version_a, digest_a, _ = _setup_menu(db, bar_a, {"a-drink": 1000})
    version_b, digest_b, _ = _setup_menu(db, bar_b, {"b-drink": 2000})
    body = _reentry_body(
        [{"drink_id": "a-drink", "price_cents": 500}],
        base_menu_version=version_a,
        base_menu_digest=digest_a,
    )

    assert client.post("/api/admin/bar/price-reentry", json=body).status_code == 401
    now = int(time.time())
    staff_token = sign_session(
        {
            "bar_id": bar_a,
            "role": "bartender",
            "shift_code_id": "code",
            "iat": now,
            "exp": now + 60,
        },
        SECRET,
    )
    assert (
        client.post(
            "/api/admin/bar/price-reentry",
            json=body,
            headers={"Cookie": f"{SESSION_COOKIE}={staff_token}"},
        ).status_code
        == 401
    )
    assert client.post(
        "/api/admin/bar/price-reentry",
        json=body,
        headers={"Cookie": f"{STAFF_SESSION_COOKIE}={staff_token}"},
    ).status_code == 401

    before_a = _bar_row(db, bar_a)
    before_drinks_a = asyncio.run(
        db.fetch_all("SELECT id, price_cents FROM drinks WHERE bar_id = ?", (bar_a,))
    )
    before_b = _bar_row(db, bar_b)
    foreign = _post_reentry(
        client,
        token_a,
        _reentry_body(
            [{"drink_id": "b-drink", "price_cents": 500}],
            base_menu_version=version_a,
            base_menu_digest=digest_a,
        ),
    )
    assert foreign.status_code == 422
    assert "Unknown drink_id" in foreign.json()["detail"]
    assert _bar_row(db, bar_a) == before_a
    assert _bar_row(db, bar_b) == before_b
    assert asyncio.run(
        db.fetch_all("SELECT id, price_cents FROM drinks WHERE bar_id = ?", (bar_a,))
    ) == before_drinks_a
    assert _audit_rows(db, bar_a) == []
    assert _audit_rows(db, bar_b) == []
    assert _menu_snapshot(db, bar_b)[0:2] == (version_b, digest_b)


def test_price_reentry_rejects_stale_version_and_digest_without_writes(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    base_version, base_digest, _ = _setup_menu(db, bar_id, {"drink-1": 1200})
    before_bar = _bar_row(db, bar_id)
    before_drinks = asyncio.run(
        db.fetch_all("SELECT id, price_cents FROM drinks WHERE bar_id = ?", (bar_id,))
    )

    stale_version = _post_reentry(
        client,
        token,
        _reentry_body(
            [{"drink_id": "drink-1", "price_cents": 500}],
            base_menu_version=base_version - 1,
            base_menu_digest=base_digest,
        ),
    )
    assert stale_version.status_code == 409
    assert stale_version.json() == {"detail": "Menu version is stale"}

    stale_digest = _post_reentry(
        client,
        token,
        _reentry_body(
            [{"drink_id": "drink-1", "price_cents": 500}],
            base_menu_version=base_version,
            base_menu_digest="0" * 64,
        ),
    )
    assert stale_digest.status_code == 409
    assert stale_digest.json() == {"detail": "Menu digest is stale"}

    assert _bar_row(db, bar_id) == before_bar
    assert asyncio.run(
        db.fetch_all("SELECT id, price_cents FROM drinks WHERE bar_id = ?", (bar_id,))
    ) == before_drinks
    assert _audit_rows(db, bar_id) == []


@pytest.mark.parametrize(
    ("prices_override", "detail"),
    [
        ([{"drink_id": "drink-1", "price_cents": 500}], "Price manifest is incomplete"),
        (
            [
                {"drink_id": "drink-1", "price_cents": 500},
                {"drink_id": "drink-1", "price_cents": 600},
            ],
            "Duplicate drink_id in price manifest",
        ),
        (
            [
                {"drink_id": "drink-1", "price_cents": 500},
                {"drink_id": "other-bar-drink", "price_cents": 100},
            ],
            "Unknown drink_id in price manifest",
        ),
        (
            [
                {"drink_id": "drink-1", "price_cents": -1},
                {"drink_id": "drink-2", "price_cents": 300},
            ],
            "Invalid price manifest",
        ),
        (
            [
                {"drink_id": "drink-1", "price_cents": True},
                {"drink_id": "drink-2", "price_cents": 300},
            ],
            "Invalid price manifest",
        ),
    ],
)
def test_price_reentry_rejects_invalid_manifests_without_writes(
    client: TestClient,
    db: LocalDatabase,
    prices_override: list[dict],
    detail: str,
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    base_version, base_digest, _ = _setup_menu(
        db, bar_id, {"drink-1": 1200, "drink-2": 900}
    )
    before_bar = _bar_row(db, bar_id)
    before_drinks = asyncio.run(
        db.fetch_all(
            "SELECT id, price_cents FROM drinks WHERE bar_id = ? ORDER BY id ASC",
            (bar_id,),
        )
    )
    response = _post_reentry(
        client,
        token,
        _reentry_body(
            prices_override,
            base_menu_version=base_version,
            base_menu_digest=base_digest,
        ),
    )
    assert response.status_code == 422
    assert response.json() == {"detail": detail}
    assert _bar_row(db, bar_id) == before_bar
    assert asyncio.run(
        db.fetch_all(
            "SELECT id, price_cents FROM drinks WHERE bar_id = ? ORDER BY id ASC",
            (bar_id,),
        )
    ) == before_drinks
    assert _audit_rows(db, bar_id) == []


def test_price_reentry_rejects_unsupported_currency_and_bad_fields(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    base_version, base_digest, _ = _setup_menu(db, bar_id, {"drink-1": 1200})
    before_bar = _bar_row(db, bar_id)
    prices = [{"drink_id": "drink-1", "price_cents": 500}]

    unsupported = _post_reentry(
        client,
        token,
        _reentry_body(
            prices,
            currency="CHF",
            base_menu_version=base_version,
            base_menu_digest=base_digest,
        ),
    )
    assert unsupported.status_code == 422
    assert unsupported.json() == {"detail": "Unsupported currency"}

    missing_digest = _post_reentry(
        client,
        token,
        {
            "currency": "JPY",
            "base_menu_version": base_version,
            "prices": prices,
        },
    )
    assert missing_digest.status_code == 422

    bad_version = _post_reentry(
        client,
        token,
        {
            "currency": "JPY",
            "base_menu_version": True,
            "base_menu_digest": base_digest,
            "prices": prices,
        },
    )
    assert bad_version.status_code == 422
    assert _bar_row(db, bar_id) == before_bar
    assert _audit_rows(db, bar_id) == []


def test_price_reentry_enabled_cross_exponent_target_rejected(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    assert _patch_bar(client, token, {"payments_enabled": True}).status_code == 200
    base_version, base_digest, _ = _setup_menu(db, bar_id, {"drink-1": 1200})
    before_bar = _bar_row(db, bar_id)
    before_drinks = asyncio.run(
        db.fetch_all("SELECT id, price_cents FROM drinks WHERE bar_id = ?", (bar_id,))
    )
    response = _post_reentry(
        client,
        token,
        _reentry_body(
            [{"drink_id": "drink-1", "price_cents": 500}],
            base_menu_version=base_version,
            base_menu_digest=base_digest,
        ),
    )
    assert response.status_code == 409
    assert "Cross-exponent" in response.json()["detail"]
    assert _bar_row(db, bar_id) == before_bar
    assert asyncio.run(
        db.fetch_all("SELECT id, price_cents FROM drinks WHERE bar_id = ?", (bar_id,))
    ) == before_drinks
    assert _audit_rows(db, bar_id) == []


def test_price_reentry_stale_after_old_worker_raw_drink_update(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    base_version, base_digest, _ = _setup_menu(
        db, bar_id, {"drink-1": 1200, "drink-2": 900}
    )
    asyncio.run(
        db.execute(
            "UPDATE drinks SET price_cents = price_cents + 100 WHERE id = 'drink-1'"
        )
    )
    assert _bar_row(db, bar_id)["menu_version"] == base_version + 1

    response = _post_reentry(
        client,
        token,
        _reentry_body(
            [
                {"drink_id": "drink-1", "price_cents": 500},
                {"drink_id": "drink-2", "price_cents": 300},
            ],
            base_menu_version=base_version,
            base_menu_digest=base_digest,
        ),
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Menu version is stale"}
    assert _bar_row(db, bar_id)["currency"] == "USD"
    assert _bar_row(db, bar_id)["price_reentry_pending"] == 0
    assert asyncio.run(
        db.fetch_all(
            "SELECT id, price_cents FROM drinks WHERE bar_id = ? ORDER BY id ASC",
            (bar_id,),
        )
    ) == [
        {"id": "drink-1", "price_cents": 1300},
        {"id": "drink-2", "price_cents": 900},
    ]
    assert _audit_rows(db, bar_id) == []


def test_price_reentry_stale_after_old_worker_raw_drink_delete(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    base_version, base_digest, _ = _setup_menu(
        db, bar_id, {"drink-1": 1200, "drink-2": 900}
    )
    asyncio.run(db.execute("DELETE FROM drinks WHERE id = 'drink-2'"))
    assert _bar_row(db, bar_id)["menu_version"] == base_version + 1
    response = _post_reentry(
        client,
        token,
        _reentry_body(
            [
                {"drink_id": "drink-1", "price_cents": 500},
                {"drink_id": "drink-2", "price_cents": 300},
            ],
            base_menu_version=base_version,
            base_menu_digest=base_digest,
        ),
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Menu version is stale"}
    assert _audit_rows(db, bar_id) == []


def test_price_reentry_stale_after_staff_menu_edit(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    base_version, base_digest, _ = _setup_menu(db, bar_id, {"drink-1": 1200})
    shift = client.post(
        "/api/admin/shift-codes",
        json={"role": "bartender", "label": "Bar"},
        headers=_headers(token),
    )
    assert shift.status_code == 201
    staff = TestClient(client.app)
    login = staff.post("/api/staff/session", json={"code": shift.json()["code"]})
    assert login.status_code == 200
    edit = staff.patch(
        "/api/staff/menu/drinks/drink-1", json={"price_cents": 1300}
    )
    assert edit.status_code == 200
    assert _bar_row(db, bar_id)["menu_version"] == base_version + 1
    response = _post_reentry(
        client,
        token,
        _reentry_body(
            [{"drink_id": "drink-1", "price_cents": 500}],
            base_menu_version=base_version,
            base_menu_digest=base_digest,
        ),
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "Menu version is stale"}
    assert _audit_rows(db, bar_id) == []


class _RacingReentryBarDatabase:
    """Simulate a completed re-entry landing after PATCH reads the bar snapshot."""

    def __init__(self, inner: LocalDatabase, bar_id: str) -> None:
        self._inner = inner
        self._bar_id = bar_id
        self._injected = False

    async def fetch_all(self, sql, params=()):
        return await self._inner.fetch_all(sql, params)

    async def fetch_one(self, sql, params=()):
        row = await self._inner.fetch_one(sql, params)
        if (
            not self._injected
            and "FROM bars WHERE id = ?" in sql
            and "price_exponent_mode" in sql
        ):
            self._injected = True
            await self._inner.execute(
                "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'minor_units', "
                "price_reentry_pending = 0, price_reentry_at = ?, updated_at = ? "
                "WHERE id = ?",
                (NOW, NOW, self._bar_id),
            )
        return row

    async def execute(self, sql, params=()):
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements):
        return await self._inner.execute_many(statements)

    async def batch(self, statements):
        return await self._inner.batch(statements)


def test_patch_bar_does_not_clobber_concurrent_reentry_state(db: LocalDatabase) -> None:
    app = create_app()
    app.state.db = db
    with TestClient(app) as client:
        signup, token = _signup(client)
        bar_id = signup["bar"]["id"]
        # Start on a different currency than the concurrent re-entry target so a stale
        # write-back would visibly clobber USD over the completed JPY re-entry.
        asyncio.run(
            db.execute(
                "UPDATE bars SET currency = 'USD', price_exponent_mode = 'legacy_100', "
                "price_reentry_pending = 1 WHERE id = ?",
                (bar_id,),
            )
        )
        app.state.db = _RacingReentryBarDatabase(db, bar_id)
        response = _patch_bar(client, token, {"tagline": "After re-entry"})
    assert response.status_code == 200
    body = response.json()
    assert body["tagline"] == "After re-entry"
    assert body["currency"] == "JPY"
    assert body["price_exponent_mode"] == "minor_units"
    assert body["price_reentry_pending"] == 0
    assert body["price_reentry_at"] == NOW
    row = _bar_row(db, bar_id)
    assert row["tagline"] == "After re-entry"
    assert row["currency"] == "JPY"
    assert row["price_exponent_mode"] == "minor_units"
    assert row["price_reentry_pending"] == 0
    assert row["price_reentry_at"] == NOW


class _ConcurrentBarChangeDatabase:
    """Inject a concurrent currency/pending change right before PATCH's UPDATE."""

    def __init__(self, inner: LocalDatabase, bar_id: str) -> None:
        self._inner = inner
        self._bar_id = bar_id
        self._injected = False

    async def fetch_all(self, sql, params=()):
        return await self._inner.fetch_all(sql, params)

    async def fetch_one(self, sql, params=()):
        return await self._inner.fetch_one(sql, params)

    async def execute(self, sql, params=()):
        if not self._injected and sql.startswith("UPDATE bars SET"):
            self._injected = True
            await self._inner.execute(
                "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'legacy_100', "
                "price_reentry_pending = 1 WHERE id = ?",
                (self._bar_id,),
            )
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements):
        return await self._inner.execute_many(statements)

    async def batch(self, statements):
        return await self._inner.batch(statements)


def test_patch_bar_returns_409_when_guarded_state_changed_concurrently(
    db: LocalDatabase,
) -> None:
    app = create_app()
    app.state.db = db
    with TestClient(app) as client:
        signup, token = _signup(client)
        bar_id = signup["bar"]["id"]
        before = _bar_row(db, bar_id)
        app.state.db = _ConcurrentBarChangeDatabase(db, bar_id)
        response = _patch_bar(
            client, token, {"tagline": "Should not write", "currency": "GBP"}
        )
    assert response.status_code == 409
    assert response.json() == {
        "detail": "Bar was modified concurrently; refresh and retry"
    }
    row = _bar_row(db, bar_id)
    assert row["tagline"] == before["tagline"]
    assert row["currency"] == "JPY"
    assert row["price_reentry_pending"] == 1
    assert row["price_exponent_mode"] == "legacy_100"


class _RacingMenuDatabase:
    """Inject an old-Worker-style drink edit right before the reentry batch."""

    def __init__(self, inner: LocalDatabase, drink_id: str) -> None:
        self._inner = inner
        self._drink_id = drink_id
        self._injected = False

    async def fetch_all(self, sql, params=()):
        return await self._inner.fetch_all(sql, params)

    async def fetch_one(self, sql, params=()):
        return await self._inner.fetch_one(sql, params)

    async def execute(self, sql, params=()):
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements):
        return await self._inner.execute_many(statements)

    async def batch(self, statements):
        if not self._injected:
            self._injected = True
            await self._inner.execute(
                "UPDATE drinks SET price_cents = price_cents + 50 WHERE id = ?",
                (self._drink_id,),
            )
        await self._inner.batch(statements)


def test_price_reentry_rolls_back_when_menu_changes_before_batch(
    db: LocalDatabase,
) -> None:
    app = create_app()
    app.state.db = db
    with TestClient(app) as client:
        signup, token = _signup(client)
        bar_id = signup["bar"]["id"]
        base_version, base_digest, _ = _setup_menu(
            db, bar_id, {"drink-1": 1200, "drink-2": 900}
        )
        app.state.db = _RacingMenuDatabase(db, "drink-1")
        response = _post_reentry(
            client,
            token,
            _reentry_body(
                [
                    {"drink_id": "drink-1", "price_cents": 500},
                    {"drink_id": "drink-2", "price_cents": 300},
                ],
                base_menu_version=base_version,
                base_menu_digest=base_digest,
            ),
        )
    assert response.status_code == 409
    assert "Menu changed" in response.json()["detail"]
    assert _bar_row(db, bar_id)["currency"] == "USD"
    assert _bar_row(db, bar_id)["price_exponent_mode"] == "legacy_100"
    assert _bar_row(db, bar_id)["price_reentry_pending"] == 0
    assert _bar_row(db, bar_id)["menu_version"] == base_version + 1
    assert asyncio.run(
        db.fetch_all(
            "SELECT id, price_cents FROM drinks WHERE bar_id = ? ORDER BY id ASC",
            (bar_id,),
        )
    ) == [
        {"id": "drink-1", "price_cents": 1250},
        {"id": "drink-2", "price_cents": 900},
    ]
    assert _audit_rows(db, bar_id) == []
