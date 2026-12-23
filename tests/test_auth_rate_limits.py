from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import error_store
import routes_auth
import routes_staff
from local_db import LocalDatabase

SECRET = "test-session-secret"
HEX64 = re.compile(r"^[0-9a-f]{64}$")
CLOCK_START = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)
IP = "203.0.113.5"


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)


def _count(db: LocalDatabase, table: str) -> int:
    row = asyncio.run(db.fetch_one(f"SELECT COUNT(*) AS count FROM {table}"))
    assert row is not None
    return int(row["count"])


def _key(scope: str, client_ip: str, window_key: str) -> str:
    return error_store.hashlib.sha256(
        f"auth|{scope}|{client_ip}|{window_key}".encode()
    ).hexdigest()


def test_login_rate_limit_returns_429_before_pbkdf2_and_isolates_scope_and_ip(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(error_store.AUTH_RATE_LIMITS, "login", (2, 60))
    monkeypatch.setattr(error_store, "_utcnow", lambda: CLOCK_START)
    dummy_calls = {"count": 0}
    verify_calls = {"count": 0}

    def fake_dummy(password: str) -> None:
        dummy_calls["count"] += 1

    def fake_verify(password: str, stored: str) -> bool:
        verify_calls["count"] += 1
        return False

    monkeypatch.setattr(routes_auth, "dummy_password_check", fake_dummy)
    monkeypatch.setattr(routes_auth, "verify_password", fake_verify)
    headers = {"CF-Connecting-IP": IP}
    body = {"email": "nobody@example.com", "password": "wrong-password"}

    for _ in range(2):
        response = client.post("/api/auth/login", json=body, headers=headers)
        assert response.status_code == 401
    assert dummy_calls["count"] == 2
    assert verify_calls["count"] == 0

    blocked = client.post("/api/auth/login", json=body, headers=headers)
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": "Too many requests"}
    assert blocked.headers["Retry-After"].isdigit()
    assert dummy_calls["count"] == 2
    assert verify_calls["count"] == 0

    signup = client.post(
        "/api/auth/signup",
        json={"email": "bad", "password": "short", "bar_name": "", "slug": "x"},
        headers=headers,
    )
    assert signup.status_code == 422

    staff = client.post("/api/staff/session", json={"code": "bad"}, headers=headers)
    assert staff.status_code == 401

    other_ip = client.post(
        "/api/auth/login", json=body, headers={"CF-Connecting-IP": "198.51.100.7"}
    )
    assert other_ip.status_code == 401


def test_signup_rate_limit_creates_no_bar_or_user_on_overflow(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(error_store.AUTH_RATE_LIMITS, "signup", (2, 600))
    monkeypatch.setattr(error_store, "_utcnow", lambda: CLOCK_START)
    hash_calls = {"count": 0}

    def fake_hash(password: str) -> str:
        hash_calls["count"] += 1
        return f"pbkdf2_sha256$600000$c2FsdA$hash{hash_calls['count']}"

    monkeypatch.setattr(routes_auth, "hash_password", fake_hash)
    headers = {"CF-Connecting-IP": IP}

    for index in range(2):
        response = client.post(
            "/api/auth/signup",
            json={
                "email": f"host{index}@example.com",
                "password": "correct horse",
                "bar_name": f"Bar {index}",
                "slug": f"bar-{index}",
            },
            headers=headers,
        )
        assert response.status_code == 201
    assert hash_calls["count"] == 2
    assert _count(db, "bars") == 2
    assert _count(db, "users") == 2

    blocked = client.post(
        "/api/auth/signup",
        json={
            "email": "host-extra@example.com",
            "password": "correct horse",
            "bar_name": "Extra Bar",
            "slug": "bar-extra",
        },
        headers=headers,
    )
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": "Too many requests"}
    assert "set-cookie" not in blocked.headers
    assert _count(db, "bars") == 2
    assert _count(db, "users") == 2
    assert hash_calls["count"] == 2


def test_staff_session_rate_limit_returns_429_without_lookup_or_cookie(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(error_store.AUTH_RATE_LIMITS, "staff_session", (2, 60))
    monkeypatch.setattr(error_store, "_utcnow", lambda: CLOCK_START)
    hash_calls = {"count": 0}

    def fake_hash(code: str) -> str:
        hash_calls["count"] += 1
        return "sha256$" + "0" * 64

    monkeypatch.setattr(routes_staff, "hash_shift_code", fake_hash)
    headers = {"CF-Connecting-IP": IP}
    body = {"code": "ABCD-EFGH-JKLM"}

    for _ in range(2):
        response = client.post("/api/staff/session", json=body, headers=headers)
        assert response.status_code == 401
    assert hash_calls["count"] == 2

    blocked = client.post("/api/staff/session", json=body, headers=headers)
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": "Too many requests"}
    assert blocked.headers["Retry-After"].isdigit()
    assert "set-cookie" not in blocked.headers
    assert hash_calls["count"] == 2


def test_auth_rate_limit_keys_are_hashed_pruned_and_expire(db: LocalDatabase) -> None:
    original = error_store.AUTH_RATE_LIMITS["login"]
    error_store.AUTH_RATE_LIMITS["login"] = (1, 60)
    try:
        ip = "203.0.113.9"
        asyncio.run(
            db.execute(
                "INSERT INTO auth_rate_limits (key, count, expires_at) VALUES (?, ?, ?)",
                ("expired-key", 5, "2026-12-23T11:59:00Z"),
            )
        )
        allowed, retry_after = asyncio.run(
            error_store.allow_auth_attempt(db, "login", ip, now=CLOCK_START)
        )
        assert allowed is True
        assert retry_after == 60

        blocked, retry_after = asyncio.run(
            error_store.allow_auth_attempt(
                db, "login", ip, now=CLOCK_START + timedelta(seconds=15)
            )
        )
        assert blocked is False
        assert retry_after == 45

        rows = asyncio.run(
            db.fetch_all("SELECT key, count, expires_at FROM auth_rate_limits")
        )
        assert len(rows) == 1
        row = rows[0]
        assert row["key"] == _key("login", ip, "2026-12-23T12:00:00Z")
        assert HEX64.match(row["key"])
        assert row["count"] == 2
        assert row["expires_at"] == "2026-12-23T12:01:00Z"
        serialized = json.dumps(rows)
        assert ip not in serialized
        assert "login" not in serialized

        later = CLOCK_START + timedelta(seconds=61)
        allowed, retry_after = asyncio.run(
            error_store.allow_auth_attempt(db, "login", ip, now=later)
        )
        assert allowed is True
        assert retry_after == 59
        rows = asyncio.run(
            db.fetch_all("SELECT key, count FROM auth_rate_limits")
        )
        assert {r["key"] for r in rows} == {_key("login", ip, "2026-12-23T12:01:00Z")}
        assert rows[0]["count"] == 1
    finally:
        error_store.AUTH_RATE_LIMITS["login"] = original
