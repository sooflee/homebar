from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from auth import SESSION_COOKIE, sign_session
from local_db import LocalDatabase
from main import create_app
from payments import StubPaymentProvider, create_payment, menu_price_digest

SECRET = "test-session-secret"
SIGNUP = {
    "email": "host@example.com",
    "password": "correct horse",
    "bar_name": "My Bar",
    "slug": "my-bar",
}
RACE_SQL = (
    "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
    "created_at, updated_at) VALUES ('racebar', ?, 'Race', '', 'USD', 0, "
    "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
)


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)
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


def _get_bar(client: TestClient, token: str):
    return client.get("/api/admin/bar", headers=_headers(token))


def _patch_bar(client: TestClient, token: str, body: dict):
    return client.patch("/api/admin/bar", json=body, headers=_headers(token))


def _bar_row(db: LocalDatabase, bar_id: str) -> dict:
    row = asyncio.run(db.fetch_one("SELECT * FROM bars WHERE id = ?", (bar_id,)))
    assert row is not None
    return row


def _admin_bar_expected(bar: dict, **overrides) -> dict:
    return {
        **bar,
        "payments_configured": False,
        "price_reentry_pending": False,
        "price_reentry_at": None,
        "menu_version": 0,
        "menu_digest": menu_price_digest([]),
        **overrides,
    }


class _ConflictingExecuteDatabase:
    """Wraps LocalDatabase and inserts a competing bar right before execute."""

    def __init__(self, inner: LocalDatabase, slug: str) -> None:
        self._inner, self._slug, self._inserted = inner, slug, False

    async def fetch_all(self, sql, params=()):
        return await self._inner.fetch_all(sql, params)

    async def fetch_one(self, sql, params=()):
        return await self._inner.fetch_one(sql, params)

    async def execute(self, sql, params=()):
        if not self._inserted:
            self._inserted = True
            await self._inner.execute(RACE_SQL, (self._slug,))
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements):
        return await self._inner.execute_many(statements)


def test_get_admin_bar_returns_session_bar_without_private_fields(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    response = _get_bar(client, token)
    assert response.status_code == 200
    assert response.json() == _admin_bar_expected(signup["bar"])
    assert set(response.json()) == {
        "id", "slug", "name", "tagline", "currency", "payments_enabled",
        "price_exponent_mode", "payments_configured", "price_reentry_pending",
        "price_reentry_at", "menu_version", "menu_digest",
    }
    assert "payments_configured" not in signup["bar"]
    assert isinstance(response.json()["payments_enabled"], bool)
    assert isinstance(response.json()["payments_configured"], bool)
    assert menu_price_digest([]) == response.json()["menu_digest"]
    assert "password_hash" not in response.text
    assert signup["user"]["email"] not in response.text


def test_admin_bar_requires_admin_session(client: TestClient, db: LocalDatabase) -> None:
    signup, token = _signup(client)
    user, bar = signup["user"], signup["bar"]
    now = int(time.time())

    def check_invalid(headers: dict[str, str]) -> None:
        get = client.get("/api/admin/bar", headers=headers)
        patch = client.patch(
            "/api/admin/bar",
            json={"name": "Hacked", "payments_enabled": True},
            headers=headers,
        )
        for response in (get, patch):
            assert response.status_code == 401
            assert response.json() == {"detail": "Not authenticated"}

    check_invalid({})
    tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
    check_invalid(_headers(tampered))
    check_invalid(_headers(sign_session({"sub": user["id"], "bar_id": bar["id"], "role": "admin",
                                        "iat": now, "exp": now + 60}, "wrong-secret")))
    check_invalid(_headers(sign_session({"sub": user["id"], "bar_id": bar["id"], "role": "admin",
                                         "iat": now - 1000, "exp": now - 10}, SECRET)))
    for role in ("bartender", "server"):
        check_invalid(_headers(sign_session({"bar_id": bar["id"], "role": role,
                                             "shift_code_id": "code", "iat": now,
                                             "exp": now + 60}, SECRET)))
    check_invalid(_headers(sign_session({"sub": user["id"], "bar_id": "other-bar",
                                         "role": "admin", "iat": now, "exp": now + 60}, SECRET)))
    unchanged = _bar_row(db, bar["id"])
    assert unchanged["name"] == "My Bar"
    assert unchanged["payments_enabled"] == 0
    asyncio.run(db.execute("DELETE FROM users WHERE id = ?", (user["id"],)))
    check_invalid(_headers(token))


def test_admin_bar_fails_closed_without_session_secret(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = _signup(client)
    monkeypatch.delenv("SESSION_SECRET")
    expected = {"detail": "SESSION_SECRET is not configured"}
    for response in (_get_bar(client, token), _patch_bar(client, token, {"name": "New"})):
        assert response.status_code == 500
        assert response.json() == expected


def test_patch_bar_updates_fields_and_public_menu_reflects_slug_change(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    asyncio.run(db.execute("UPDATE bars SET updated_at = '2000-01-01T00:00:00Z' WHERE id = ?",
                           (bar_id,)))
    response = _patch_bar(client, token, {"name": "  New Bar  ", "tagline": "  Cocktails  ",
                                          "slug": "new-bar", "currency": " eur "})
    assert response.status_code == 200
    assert response.json() == _admin_bar_expected(
        {
            "id": bar_id, "slug": "new-bar", "name": "New Bar",
            "tagline": "Cocktails", "currency": "EUR",
            "payments_enabled": False, "price_exponent_mode": "legacy_100",
        }
    )
    row = _bar_row(db, bar_id)
    assert (row["name"], row["tagline"], row["slug"], row["currency"]) == (
        "New Bar", "Cocktails", "new-bar", "EUR"
    )
    assert row["updated_at"] != "2000-01-01T00:00:00Z" and row["updated_at"].endswith("Z")
    assert client.get("/api/bars/my-bar").status_code == 404
    menu = client.get("/api/bars/new-bar")
    assert menu.status_code == 200
    assert menu.json()["bar"] == {"slug": "new-bar", "name": "New Bar", "tagline": "Cocktails",
                                  "currency": "EUR", "payments_enabled": False,
                                  "price_exponent_mode": "legacy_100"}


def test_patch_bar_partial_update_and_ignores_uneditable_fields(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    initial, bar_id = signup["bar"], signup["bar"]["id"]
    partial = _patch_bar(client, token, {"tagline": "  Happy hour  "})
    assert partial.status_code == 200
    assert partial.json() == _admin_bar_expected(initial, tagline="Happy hour")
    assert _bar_row(db, bar_id)["name"] == "My Bar" and _bar_row(db, bar_id)["slug"] == "my-bar"
    ignored = _patch_bar(client, token, {"id": "hacked"})
    assert ignored.status_code == 200
    assert ignored.json() == _admin_bar_expected(initial, tagline="Happy hour")
    gated = _patch_bar(client, token, {"id": "hacked", "payments_enabled": True})
    assert gated.status_code == 409
    assert gated.json() == {"detail": "Payments provider is not configured"}
    row = _bar_row(db, bar_id)
    assert row["id"] == bar_id and row["payments_enabled"] == 0 and row["name"] == "My Bar"
    before_empty = row["updated_at"]
    empty = _patch_bar(client, token, {})
    assert empty.status_code == 200 and empty.json() == _admin_bar_expected(
        initial, tagline="Happy hour"
    )
    assert _bar_row(db, bar_id)["updated_at"] == before_empty
    own_slug = _patch_bar(client, token, {"slug": "my-bar"})
    assert own_slug.status_code == 200 and own_slug.json() == _admin_bar_expected(
        initial, tagline="Happy hour"
    )


BAD_NAME = "Bar name must be 1-80 characters"
BAD_TAGLINE = "Tagline must be at most 120 characters"
BAD_CURRENCY = "Currency must be a 3-letter code"


@pytest.mark.parametrize(
    ("field", "value", "detail"),
    [("name", v, BAD_NAME) for v in ("   ", "x" * 81, "", None, 123)]
    + [("tagline", v, BAD_TAGLINE) for v in ("x" * 121, None, 5)]
    + [("slug", v, "Slug is reserved") for v in ("admin", "signup")]
    + [("slug", v, "Invalid slug")
       for v in ("UpperCase", "-leading", "a", "", "double--hyphen", "x" * 41, "bad_slug",
                 None, 42)]
    + [("currency", v, BAD_CURRENCY)
       for v in ("us", "usdd", "123", "U$D", "   ", None, 840)],
)
def test_patch_bar_rejects_invalid_fields(
    client: TestClient, db: LocalDatabase, field: str, value: object, detail: str
) -> None:
    signup, token = _signup(client)
    before = _bar_row(db, signup["bar"]["id"])
    response = _patch_bar(client, token, {field: value})
    assert response.status_code == 422
    assert response.json() == {"detail": detail}
    assert _bar_row(db, signup["bar"]["id"]) == before


@pytest.mark.parametrize("field", ["name", "tagline", "slug", "currency"])
def test_patch_bar_rejects_non_utf8_strings(
    client: TestClient, db: LocalDatabase, field: str
) -> None:
    signup, token = _signup(client)
    before = _bar_row(db, signup["bar"]["id"])
    response = client.patch(
        "/api/admin/bar",
        content=json.dumps({field: "\ud800"}).encode("ascii"),
        headers={"Content-Type": "application/json", **_headers(token)},
    )
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid UTF-8 string"}
    assert _bar_row(db, signup["bar"]["id"]) == before


def test_patch_bar_duplicate_slug_returns_409_without_changes(
    client: TestClient, db: LocalDatabase
) -> None:
    signup_a, token_a = _signup(client)
    signup_b, _ = _signup(client, email="other@example.com", bar_name="Bar B", slug="bar-b")
    response = _patch_bar(client, token_a, {"slug": "bar-b", "name": "Changed"})
    assert response.status_code == 409
    assert response.json() == {"detail": "Slug is already taken"}
    assert _bar_row(db, signup_a["bar"]["id"])["name"] == "My Bar"
    assert _bar_row(db, signup_a["bar"]["id"])["slug"] == "my-bar"
    assert _bar_row(db, signup_b["bar"]["id"])["slug"] == "bar-b"
    assert client.get("/api/bars/my-bar").json()["bar"]["name"] == "My Bar"
    assert client.get("/api/bars/bar-b").json()["bar"]["name"] == "Bar B"


def test_patch_bar_is_scoped_to_session_bar(client: TestClient, db: LocalDatabase) -> None:
    signup_a, token_a = _signup(client)
    signup_b, token_b = _signup(client, email="other@example.com", bar_name="Bar B",
                                slug="bar-b")
    response = _patch_bar(client, token_a, {"name": "A Updated", "slug": "bar-a",
                                            "tagline": "A tag", "currency": "gbp"})
    assert response.status_code == 200
    assert _get_bar(client, token_a).json()["name"] == "A Updated"
    assert _get_bar(client, token_a).json()["slug"] == "bar-a"
    assert _get_bar(client, token_b).json() == _admin_bar_expected(signup_b["bar"])
    assert _bar_row(db, signup_b["bar"]["id"])["name"] == "Bar B"
    assert client.get("/api/bars/bar-a").json()["bar"]["name"] == "A Updated"
    assert client.get("/api/bars/bar-b").json()["bar"]["name"] == "Bar B"
    assert signup_a["bar"]["id"] != signup_b["bar"]["id"]


def test_patch_bar_concurrent_slug_conflict_returns_409(db: LocalDatabase) -> None:
    app = create_app()
    app.state.db = _ConflictingExecuteDatabase(db, "taken-slug")
    with TestClient(app) as race_client:
        signup, token = _signup(race_client)
        response = _patch_bar(race_client, token, {"slug": "taken-slug"})
    assert response.status_code == 409
    assert response.json() == {"detail": "Slug is already taken"}
    assert _bar_row(db, signup["bar"]["id"])["slug"] == "my-bar"
    assert asyncio.run(db.fetch_one("SELECT id FROM bars WHERE slug = 'taken-slug'")) is not None


def test_patch_bar_trims_slug_whitespace(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    response = _patch_bar(client, token, {"slug": "  new-bar  "})
    assert response.status_code == 200
    assert response.json()["slug"] == "new-bar"
    assert _bar_row(db, signup["bar"]["id"])["slug"] == "new-bar"
    assert client.get("/api/bars/my-bar").status_code == 404
    assert client.get("/api/bars/new-bar").status_code == 200


def test_patch_bar_padded_reserved_slug_is_reserved(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    before = _bar_row(db, signup["bar"]["id"])
    response = _patch_bar(client, token, {"slug": "  admin  "})
    assert response.status_code == 422
    assert response.json() == {"detail": "Slug is reserved"}
    assert _bar_row(db, signup["bar"]["id"]) == before


def test_admin_bar_reports_payments_configured_false_without_provider(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    response = _get_bar(client, token)
    assert response.status_code == 200
    assert response.json()["payments_configured"] is False
    assert response.json()["payments_enabled"] is False
    assert _bar_row(db, signup["bar"]["id"])["payments_enabled"] == 0


def test_patch_payments_enabled_fails_closed_without_provider(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    before = _bar_row(db, signup["bar"]["id"])
    response = _patch_bar(client, token, {"payments_enabled": True})
    assert response.status_code == 409
    assert response.json() == {"detail": "Payments provider is not configured"}
    assert _bar_row(db, signup["bar"]["id"]) == before

    disabled = _patch_bar(client, token, {"payments_enabled": False})
    assert disabled.status_code == 200
    assert disabled.json()["payments_enabled"] is False
    assert disabled.json()["payments_configured"] is False
    assert _bar_row(db, signup["bar"]["id"])["payments_enabled"] == 0


@pytest.mark.parametrize("value", [0, 1, "true", "false", None, [], {}, 1.0])
def test_patch_payments_enabled_requires_boolean(
    client: TestClient, db: LocalDatabase, value: object
) -> None:
    signup, token = _signup(client)
    before = _bar_row(db, signup["bar"]["id"])
    response = _patch_bar(client, token, {"payments_enabled": value})
    assert response.status_code == 422
    assert response.json() == {"detail": "Payments enabled must be a boolean"}
    assert _bar_row(db, signup["bar"]["id"]) == before


@pytest.mark.parametrize(
    ("body", "status", "detail"),
    [
        ({"name": "Changed", "payments_enabled": True}, 409,
         "Payments provider is not configured"),
        ({"name": "Changed", "tagline": "Tag", "payments_enabled": True}, 409,
         "Payments provider is not configured"),
        ({"name": "Changed", "payments_enabled": "yes"}, 422,
         "Payments enabled must be a boolean"),
    ],
)
def test_patch_payments_enabled_failure_writes_nothing(
    client: TestClient,
    db: LocalDatabase,
    body: dict,
    status: int,
    detail: str,
) -> None:
    signup, token = _signup(client)
    before = _bar_row(db, signup["bar"]["id"])
    response = _patch_bar(client, token, body)
    assert response.status_code == status
    assert response.json() == {"detail": detail}
    assert _bar_row(db, signup["bar"]["id"]) == before


def test_admin_can_enable_and_disable_payments_with_local_stub_provider(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    asyncio.run(db.execute(
        "UPDATE bars SET updated_at = '2000-01-01T00:00:00Z' WHERE id = ?", (bar_id,)
    ))
    assert _get_bar(client, token).json()["payments_configured"] is True

    enabled = _patch_bar(client, token, {"payments_enabled": True})
    assert enabled.status_code == 200
    assert enabled.json() == _admin_bar_expected(
        signup["bar"], payments_enabled=True, payments_configured=True
    )
    row = _bar_row(db, bar_id)
    assert row["payments_enabled"] == 1
    assert row["updated_at"] != "2000-01-01T00:00:00Z"
    assert row["updated_at"].endswith("Z")
    public = client.get("/api/bars/my-bar").json()["bar"]
    assert public["payments_enabled"] is True
    assert "payments_configured" not in public

    disabled = _patch_bar(client, token, {"payments_enabled": False})
    assert disabled.status_code == 200
    assert disabled.json() == _admin_bar_expected(
        signup["bar"], payments_enabled=False, payments_configured=True
    )
    assert _bar_row(db, bar_id)["payments_enabled"] == 0
    assert client.get("/api/bars/my-bar").json()["bar"]["payments_enabled"] is False


def test_payments_toggle_is_scoped_to_session_bar(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup_a, token_a = _signup(client)
    signup_b, token_b = _signup(
        client, email="other@example.com", bar_name="Bar B", slug="bar-b"
    )
    response = _patch_bar(client, token_a, {"payments_enabled": True})
    assert response.status_code == 200
    assert _bar_row(db, signup_a["bar"]["id"])["payments_enabled"] == 1
    assert _bar_row(db, signup_b["bar"]["id"])["payments_enabled"] == 0
    other = _get_bar(client, token_b)
    assert other.status_code == 200
    assert other.json()["payments_enabled"] is False
    assert other.json()["payments_configured"] is True
    assert client.get("/api/bars/bar-b").json()["bar"]["payments_enabled"] is False
    assert client.get("/api/bars/my-bar").json()["bar"]["payments_enabled"] is True


def test_admin_bar_responses_never_include_provider_secret(
    client: TestClient,
    db: LocalDatabase,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "sk_test_homebar_secret_redaction_probe_9f3a"
    _configure_stub_provider(monkeypatch, secret=secret)
    _, token = _signup(client)
    responses = [
        _get_bar(client, token),
        _patch_bar(client, token, {"payments_enabled": True}),
        _patch_bar(client, token, {"payments_enabled": "not-a-bool"}),
        _patch_bar(client, token, {"name": "  "}),
    ]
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
    responses.append(_patch_bar(client, token, {"payments_enabled": True}))
    assert responses[-1].status_code == 409
    for response in responses:
        assert secret not in response.text
        assert "PAYMENT_PROVIDER" not in response.text
    for record in caplog.records:
        assert secret not in record.getMessage()
        assert "PAYMENT_PROVIDER" not in record.getMessage()


def test_disabled_payments_never_call_provider_checkout(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, int, str]] = []

    def record_checkout(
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
    ) -> dict:
        calls.append((order_id, amount_cents, currency))
        raise AssertionError("create_checkout must not be called while payments are disabled")

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", record_checkout)
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    now = "2026-01-01T00:00:00Z"
    asyncio.run(db.execute(
        "INSERT INTO categories (id, bar_id, name, sort_order, created_at, updated_at) "
        "VALUES ('cat-1', ?, 'Classics', 0, ?, ?)",
        (bar_id, now, now),
    ))
    asyncio.run(db.execute(
        "INSERT INTO drinks (id, bar_id, category_id, name, description, price_cents, "
        "image_url, is_available, sort_order, created_at, updated_at) "
        "VALUES ('drink-1', ?, 'cat-1', 'Negroni', '', 1200, '', 1, 0, ?, ?)",
        (bar_id, now, now),
    ))

    assert _get_bar(client, token).json()["payments_enabled"] is False
    assert _patch_bar(client, token, {"payments_enabled": False}).status_code == 200
    assert client.get("/api/bars/my-bar").status_code == 200
    order = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-token-1",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    )
    assert order.status_code == 201
    assert order.json()["payment_status"] == "not_required"
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            create_payment(db, bar_id, order.json()["id"], idempotency_key="key-1")
        )
    assert exc.value.status_code == 409
    assert exc.value.detail == "Payments are disabled"
    assert calls == []


def test_admin_orders_expose_order_snapshots_and_payment_state(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    now = "2026-12-21T00:00:00Z"
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, status, payment_status, "
            "total_cents, currency, price_exponent_mode, created_at, updated_at) "
            "VALUES ('order-usd', ?, 'guest-1', 'pending', 'unpaid', 1200, 'USD', "
            "'legacy_100', ?, ?)",
            (bar_id, now, now),
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, status, payment_status, "
            "total_cents, currency, price_exponent_mode, created_at, updated_at) "
            "VALUES ('order-new', ?, 'guest-1', 'pending', 'unpaid', 900, 'EUR', "
            "'minor_units', ?, ?)",
            (bar_id, now, now),
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, status, payment_status, "
            "total_cents, created_at, updated_at) "
            "VALUES ('order-null', ?, 'guest-1', 'pending', 'not_required', 500, ?, ?)",
            (bar_id, now, now),
        )
    )
    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'GBP', price_exponent_mode = 'minor_units' "
            "WHERE id = ?",
            (bar_id,),
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO payment_sessions (id, bar_id, order_id, provider, amount_cents, "
            "currency, status, create_claim_token, checkout_url, expires_at, created_at, "
            "updated_at) VALUES ('ps-admin', ?, 'order-usd', 'stub', 1200, 'USD', 'open', "
            "'claim-admin', 'https://checkout.example/admin', '2099-01-01T00:00:00Z', ?, ?)",
            (bar_id, now, now),
        )
    )

    response = client.get("/api/admin/orders", headers=_headers(token))
    assert response.status_code == 200
    orders = {order["id"]: order for order in response.json()["orders"]}

    assert orders["order-usd"]["currency"] == "USD"
    assert orders["order-usd"]["price_exponent_mode"] == "legacy_100"
    assert orders["order-usd"]["payment_state"] == "open"
    assert orders["order-usd"]["checkout_url"] == "https://checkout.example/admin"
    assert orders["order-usd"]["expires_at"] == "2099-01-01T00:00:00Z"
    assert orders["order-new"]["currency"] == "EUR"
    assert orders["order-new"]["price_exponent_mode"] == "minor_units"
    assert orders["order-new"]["payment_state"] is None
    assert orders["order-new"]["checkout_url"] is None
    assert orders["order-null"]["currency"] == "GBP"
    assert orders["order-null"]["price_exponent_mode"] == "legacy_100"
    assert "guest_token" not in response.text


def test_admin_bar_exposes_persisted_price_exponent_mode(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'minor_units' "
            "WHERE id = ?",
            (bar_id,),
        )
    )

    got = _get_bar(client, token)
    assert got.status_code == 200
    assert got.json()["price_exponent_mode"] == "minor_units"
    patched = _patch_bar(client, token, {"tagline": "Updated"})
    assert patched.status_code == 200
    assert patched.json()["price_exponent_mode"] == "minor_units"


@pytest.mark.parametrize("code", ["CHF", "BHD", "MGA", "ZZZ"])
def test_patch_bar_rejects_unsupported_currency(
    client: TestClient, db: LocalDatabase, code: str
) -> None:
    signup, token = _signup(client)
    before = _bar_row(db, signup["bar"]["id"])
    response = _patch_bar(client, token, {"currency": code})
    assert response.status_code == 422
    assert response.json() == {"detail": "Unsupported currency"}
    assert _bar_row(db, signup["bar"]["id"]) == before


def test_admin_accepts_configured_stripe_provider_without_leaking_secrets(
    client: TestClient,
    db: LocalDatabase,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_key = "sk_test_stripe_secret_probe_123"
    webhook_secret = "whsec_stripe_secret_probe_456"
    monkeypatch.setenv("PAYMENT_PROVIDER", "stripe")
    monkeypatch.setenv("STRIPE_SECRET_KEY", secret_key)
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", webhook_secret)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bars.example")
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]

    assert _get_bar(client, token).json()["payments_configured"] is True
    enabled = _patch_bar(client, token, {"payments_enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["payments_enabled"] is True
    assert enabled.json()["payments_configured"] is True
    assert _bar_row(db, bar_id)["payments_enabled"] == 1
    for response in (enabled, _get_bar(client, token)):
        assert secret_key not in response.text
        assert webhook_secret not in response.text
    for record in caplog.records:
        assert secret_key not in record.getMessage()
        assert webhook_secret not in record.getMessage()


def test_patch_bar_cross_exponent_guard_and_reentry_pending_blocks_enable(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    assert _patch_bar(client, token, {"payments_enabled": True}).status_code == 200
    before_enabled = _bar_row(db, bar_id)
    blocked_enabled = _patch_bar(client, token, {"currency": "JPY"})
    assert blocked_enabled.status_code == 409
    assert _bar_row(db, bar_id) == before_enabled

    assert _patch_bar(client, token, {"payments_enabled": False}).status_code == 200
    changed = _patch_bar(client, token, {"currency": "JPY"})
    assert changed.status_code == 200
    row = _bar_row(db, bar_id)
    assert row["price_exponent_mode"] == "legacy_100"
    assert row["price_reentry_pending"] == 1

    before_attempt = _bar_row(db, bar_id)
    blocked_pending = _patch_bar(client, token, {"payments_enabled": True})
    assert blocked_pending.status_code == 409
    assert blocked_pending.json() == {
        "detail": "Price re-entry is required before enabling payments"
    }
    assert _bar_row(db, bar_id) == before_attempt


def test_kill_switch_blocks_enabling_payments_until_cleared(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    monkeypatch.setenv("PAYMENTS_KILL_SWITCH", "1")

    assert _get_bar(client, token).json()["payments_configured"] is False
    blocked = _patch_bar(client, token, {"payments_enabled": True})
    assert blocked.status_code == 409
    assert blocked.json() == {"detail": "Payments provider is not configured"}
    assert _bar_row(db, bar_id)["payments_enabled"] == 0

    monkeypatch.setenv("PAYMENTS_KILL_SWITCH", "0")
    assert _get_bar(client, token).json()["payments_configured"] is True
    enabled = _patch_bar(client, token, {"payments_enabled": True})
    assert enabled.status_code == 200
    assert _bar_row(db, bar_id)["payments_enabled"] == 1


def test_patch_bar_ignores_confirm_price_reentry_flag(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    bar_id = signup["bar"]["id"]
    asyncio.run(
        db.execute("UPDATE bars SET currency = 'JPY' WHERE id = ?", (bar_id,))
    )
    before = _bar_row(db, bar_id)
    response = _patch_bar(client, token, {"confirm_price_reentry": True})
    assert response.status_code == 200
    assert response.json()["price_exponent_mode"] == "legacy_100"
    assert _bar_row(db, bar_id) == before
