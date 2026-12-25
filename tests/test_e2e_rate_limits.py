from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

import error_store
import routes_auth
import routes_public
from local_db import LocalDatabase

NOW = "2026-12-21T00:00:00Z"
CLOCK_START = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)
IP = "203.0.113.5"


@pytest.fixture(autouse=True)
def clear_e2e_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HOMEBAR_E2E_DISABLE_RATE_LIMITS", raising=False)
    monkeypatch.delenv("HOMEBAR_LOCAL_DB", raising=False)


def _count(db: LocalDatabase, table: str) -> int:
    row = asyncio.run(db.fetch_one(f"SELECT COUNT(*) AS count FROM {table}"))
    assert row is not None
    return int(row["count"])


def _insert_bar(db: LocalDatabase, bar_id: str, slug: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, "My Bar", "", "USD", 0, NOW, NOW),
        )
    )


def _insert_drink(db: LocalDatabase, drink_id: str, bar_id: str, name: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, name, price_cents, is_available, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (drink_id, bar_id, name, 1200, 1, NOW, NOW),
        )
    )


def test_local_e2e_rate_limits_disabled_requires_both_env_vars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert error_store.local_e2e_rate_limits_disabled() is False

    monkeypatch.setenv("HOMEBAR_E2E_DISABLE_RATE_LIMITS", "1")
    assert error_store.local_e2e_rate_limits_disabled() is False

    monkeypatch.setenv("HOMEBAR_E2E_DISABLE_RATE_LIMITS", "true")
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-e2e.db")
    assert error_store.local_e2e_rate_limits_disabled() is False

    monkeypatch.setenv("HOMEBAR_E2E_DISABLE_RATE_LIMITS", "1")
    assert error_store.local_e2e_rate_limits_disabled() is True

    monkeypatch.delenv("HOMEBAR_LOCAL_DB")
    assert error_store.local_e2e_rate_limits_disabled() is False


def test_e2e_env_bypasses_auth_rate_limits_only_when_local_db_is_set(
    client: TestClient,
    db: LocalDatabase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret")
    monkeypatch.setattr(error_store, "_utcnow", lambda: CLOCK_START)
    monkeypatch.setitem(error_store.AUTH_RATE_LIMITS, "signup", (1, 600))
    monkeypatch.setitem(error_store.AUTH_RATE_LIMITS, "login", (1, 60))
    monkeypatch.setitem(error_store.AUTH_RATE_LIMITS, "staff_session", (1, 60))
    monkeypatch.setattr(routes_auth, "dummy_password_check", lambda password: None)
    monkeypatch.setattr(routes_auth, "verify_password", lambda password, stored: False)
    hash_calls = {"count": 0}

    def fake_hash(password: str) -> str:
        hash_calls["count"] += 1
        return f"pbkdf2_sha256$600000$c2FsdA$hash{hash_calls['count']}"

    monkeypatch.setattr(routes_auth, "hash_password", fake_hash)
    headers = {"CF-Connecting-IP": IP}

    def signup(index: int):
        return client.post(
            "/api/auth/signup",
            json={
                "email": f"host{index}@example.com",
                "password": "correct horse",
                "bar_name": f"Bar {index}",
                "slug": f"bar-{index}",
            },
            headers=headers,
        )

    def login():
        return client.post(
            "/api/auth/login",
            json={"email": "nobody@example.com", "password": "wrong-password"},
            headers=headers,
        )

    def staff_session():
        return client.post(
            "/api/staff/session",
            json={"code": "ABCD-EFGH-JKLM"},
            headers=headers,
        )

    # The flag alone, without HOMEBAR_LOCAL_DB, must not bypass any auth throttle.
    monkeypatch.setenv("HOMEBAR_E2E_DISABLE_RATE_LIMITS", "1")
    assert signup(0).status_code == 201
    assert signup(1).status_code == 429
    assert login().status_code == 401
    assert login().status_code == 429
    assert staff_session().status_code == 401
    assert staff_session().status_code == 429
    rows_before = _count(db, "auth_rate_limits")
    assert rows_before == 3
    hash_calls_before = hash_calls["count"]

    # Both env vars set: local e2e bypasses throttles and writes no rate-limit rows.
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-e2e.db")
    assert signup(2).status_code == 201
    assert login().status_code == 401
    assert staff_session().status_code == 401
    assert _count(db, "auth_rate_limits") == rows_before
    assert hash_calls["count"] == hash_calls_before + 1


def test_e2e_env_bypasses_guest_order_client_error_funnel_and_feedback_limits(
    client: TestClient,
    db: LocalDatabase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOMEBAR_E2E_DISABLE_RATE_LIMITS", "1")
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-e2e.db")
    monkeypatch.setattr(error_store, "ORDER_RATE_MAX_PER_GUEST_TOKEN", 1)
    monkeypatch.setattr(routes_public, "FUNNEL_RATE_MAX_PER_SCOPE_EVENT", 1)
    monkeypatch.setattr(routes_public, "FEEDBACK_RATE_MAX_PER_BAR", 1)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni")
    headers = {"CF-Connecting-IP": IP}

    order_body = {
        "guest_token": "guest-token",
        "guest_name": "Guest",
        "items": [{"drink_id": "drink-1", "quantity": 1}],
    }
    for _ in range(2):
        response = client.post(
            "/api/bars/my-bar/orders", json=order_body, headers=headers
        )
        assert response.status_code == 201
    assert _count(db, "order_rate_limits") == 0
    assert _count(db, "orders") == 2

    for _ in range(2):
        response = client.post(
            "/api/bars/funnel-events",
            json={"event": "menu_viewed", "bar_slug": "my-bar"},
        )
        assert response.status_code == 202
    assert _count(db, "funnel_events") == 2

    for _ in range(2):
        response = client.post(
            "/api/bars/my-bar/feedback", json={"message": "hello"}
        )
        assert response.status_code == 201
    assert _count(db, "feedback") == 2

    for _ in range(2):
        allowed = asyncio.run(
            error_store.allow_client_error_report(
                db, IP, now=CLOCK_START, limit=1
            )
        )
        assert allowed is True
    assert _count(db, "client_error_rate_limits") == 0
