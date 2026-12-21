from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from auth import (
    PBKDF2_ITERATIONS,
    RESERVED_SLUGS,
    SESSION_COOKIE,
    hash_password,
    sign_session,
    verify_password,
    verify_session,
)
from local_db import LocalDatabase
from main import create_app

SECRET = "test-session-secret"
SIGNUP = {
    "email": "host@example.com",
    "password": "correct horse",
    "bar_name": "My Bar",
    "slug": "my-bar",
}


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)


def _signup(client: TestClient, **overrides):
    return client.post("/api/auth/signup", json={**SIGNUP, **overrides})


def _count(db: LocalDatabase, table: str) -> int:
    rows = asyncio.run(db.fetch_all(f"SELECT id FROM {table}"))
    return len(rows)


def _me(client: TestClient, token: str):
    return client.get("/api/auth/me", headers={"Cookie": f"{SESSION_COOKIE}={token}"})


def test_signup_creates_bar_and_admin_and_sets_session_cookie(
    client: TestClient, db: LocalDatabase
) -> None:
    response = _signup(client, email="  Host@Example.com ", bar_name="  My Bar  ")

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"user", "bar"}
    user, bar = body["user"], body["bar"]
    assert user["email"] == "host@example.com"
    assert user["role"] == "admin"
    assert len(user["id"]) == 32
    assert len(bar["id"]) == 32
    assert user["bar_id"] == bar["id"]
    assert bar == {
        "id": bar["id"],
        "slug": "my-bar",
        "name": "My Bar",
        "tagline": "",
        "currency": "USD",
        "payments_enabled": False,
    }
    assert "password_hash" not in response.text
    assert SIGNUP["password"] not in response.text

    set_cookie = response.headers.get("set-cookie", "")
    assert f"{SESSION_COOKIE}=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    assert "Path=/" in set_cookie
    assert "Max-Age=604800" in set_cookie
    assert "Secure" not in set_cookie

    bars = asyncio.run(db.fetch_all("SELECT * FROM bars"))
    users = asyncio.run(db.fetch_all("SELECT * FROM users"))
    assert len(bars) == 1
    assert len(users) == 1
    assert bars[0]["id"] == bar["id"]
    assert bars[0]["slug"] == "my-bar"
    assert users[0]["id"] == user["id"]
    assert users[0]["email"] == "host@example.com"
    stored = users[0]["password_hash"]
    assert stored.startswith(f"pbkdf2_sha256${PBKDF2_ITERATIONS}$")
    assert stored != SIGNUP["password"]
    assert verify_password(SIGNUP["password"], stored)

    payload = verify_session(client.cookies.get(SESSION_COOKIE), SECRET)
    assert payload is not None
    assert payload["sub"] == user["id"]
    assert payload["bar_id"] == bar["id"]
    assert payload["role"] == "admin"


def test_signup_duplicate_email_case_insensitive_returns_409_without_orphan_bar(
    client: TestClient, db: LocalDatabase
) -> None:
    assert _signup(client).status_code == 201

    response = _signup(client, email="HOST@example.COM", slug="other-bar")

    assert response.status_code == 409
    assert response.json() == {"detail": "Email is already registered"}
    assert asyncio.run(db.fetch_all("SELECT id FROM bars WHERE slug = 'other-bar'")) == []
    assert _count(db, "bars") == 1
    assert _count(db, "users") == 1


def test_signup_duplicate_slug_returns_409(client: TestClient, db: LocalDatabase) -> None:
    assert _signup(client).status_code == 201

    response = _signup(client, email="other@example.com")

    assert response.status_code == 409
    assert response.json() == {"detail": "Slug is already taken"}
    assert _count(db, "bars") == 1
    assert _count(db, "users") == 1


BAD_SLUGS = [
    "UpperCase",
    "has space",
    "-leading",
    "trailing-",
    "a",
    "under_score",
    "double--hyphen",
    "x" * 41,
    "",
]
RESERVED = ["api", "staff", "admin", "b", "login", "signup"]


@pytest.mark.parametrize("slug", BAD_SLUGS + RESERVED)
def test_signup_rejects_bad_slugs(client: TestClient, db: LocalDatabase, slug: str) -> None:
    response = _signup(client, slug=slug)

    assert response.status_code == 422
    assert "detail" in response.json()
    assert _count(db, "bars") == 0
    assert _count(db, "users") == 0


def test_reserved_slugs_constant_matches_spec() -> None:
    assert set(RESERVED) == RESERVED_SLUGS


@pytest.mark.parametrize("slug", RESERVED)
def test_signup_reserved_slug_message(client: TestClient, slug: str) -> None:
    response = _signup(client, slug=slug)
    assert response.status_code == 422
    assert response.json() == {"detail": "Slug is reserved"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"email": "not-an-email"},
        {"email": "a@b"},
        {"email": "a b@c.com"},
        {"email": "a@@b.com"},
        {"email": "a@" + "b" * 252 + ".com"},
        {"password": "short"},
        {"password": "x" * 129},
        {"bar_name": "   "},
        {"bar_name": "x" * 81},
    ],
)
def test_signup_rejects_invalid_email_and_short_password(
    client: TestClient, db: LocalDatabase, overrides: dict
) -> None:
    response = _signup(client, **overrides)

    assert response.status_code == 422
    assert "detail" in response.json()
    assert _count(db, "bars") == 0
    assert _count(db, "users") == 0


def test_login_success_sets_cookie_and_me_returns_profile(
    client: TestClient, db: LocalDatabase
) -> None:
    signup = _signup(client)
    assert signup.status_code == 201
    expected = signup.json()
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401

    login = client.post(
        "/api/auth/login",
        json={"email": "  HOST@Example.COM ", "password": SIGNUP["password"]},
    )

    assert login.status_code == 200
    assert login.json() == expected
    set_cookie = login.headers.get("set-cookie", "")
    assert f"{SESSION_COOKIE}=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    assert "Path=/" in set_cookie
    assert "Max-Age=604800" in set_cookie

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json() == expected


def test_login_rejects_bad_password_and_unknown_email(
    client: TestClient, db: LocalDatabase
) -> None:
    assert _signup(client).status_code == 201
    assert client.post("/api/auth/logout").status_code == 204

    wrong = client.post(
        "/api/auth/login",
        json={"email": "host@example.com", "password": "wrong password"},
    )
    unknown = client.post(
        "/api/auth/login",
        json={"email": "nobody@example.com", "password": "wrong password"},
    )

    for response in (wrong, unknown):
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid email or password"}
        assert "set-cookie" not in response.headers
    assert client.get("/api/auth/me").status_code == 401


def test_me_requires_valid_session(client: TestClient, db: LocalDatabase) -> None:
    no_cookie = client.get("/api/auth/me")
    assert no_cookie.status_code == 401
    assert no_cookie.json() == {"detail": "Not authenticated"}

    signup = _signup(client)
    user, bar = signup.json()["user"], signup.json()["bar"]
    valid = client.cookies.get(SESSION_COOKIE)
    assert valid
    client.cookies.clear()

    tampered = valid[:-1] + ("A" if valid[-1] != "A" else "B")
    response = _me(client, tampered)
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}

    expired = sign_session(
        {
            "sub": user["id"],
            "bar_id": bar["id"],
            "role": "admin",
            "iat": int(time.time()) - 1000,
            "exp": int(time.time()) - 10,
        },
        SECRET,
    )
    assert _me(client, expired).status_code == 401

    wrong_role = sign_session(
        {
            "sub": user["id"],
            "bar_id": bar["id"],
            "role": "bartender",
            "iat": int(time.time()),
            "exp": int(time.time()) + 1000,
        },
        SECRET,
    )
    assert _me(client, wrong_role).status_code == 401

    # Session token for another bar is rejected even though the user row exists.
    wrong_bar = sign_session(
        {
            "sub": user["id"],
            "bar_id": "some-other-bar",
            "role": "admin",
            "iat": int(time.time()),
            "exp": int(time.time()) + 1000,
        },
        SECRET,
    )
    assert _me(client, wrong_bar).status_code == 401

    assert _me(client, valid).status_code == 200
    asyncio.run(db.execute("DELETE FROM users WHERE id = ?", (user["id"],)))
    assert _me(client, valid).status_code == 401


def test_logout_clears_cookie_and_is_idempotent(client: TestClient, db: LocalDatabase) -> None:
    assert _signup(client).status_code == 201

    response = client.post("/api/auth/logout")
    assert response.status_code == 204
    set_cookie = response.headers.get("set-cookie", "")
    assert f"{SESSION_COOKIE}=" in set_cookie
    assert "Max-Age=0" in set_cookie
    assert "Path=/" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    assert "Secure" not in set_cookie
    assert client.get("/api/auth/me").status_code == 401

    again = client.post("/api/auth/logout")
    assert again.status_code == 204
    assert "Max-Age=0" in again.headers.get("set-cookie", "")


def test_cookie_secure_flag_in_https_requests(db: LocalDatabase) -> None:
    app = create_app()
    app.state.db = db
    with TestClient(app, base_url="https://testserver") as https_client:
        signup = _signup(https_client)
        assert signup.status_code == 201
        assert "Secure" in signup.headers.get("set-cookie", "")

        logout = https_client.post("/api/auth/logout")
        assert logout.status_code == 204
        assert "Secure" in logout.headers.get("set-cookie", "")

        login = https_client.post(
            "/api/auth/login",
            json={"email": SIGNUP["email"], "password": SIGNUP["password"]},
        )
        assert login.status_code == 200
        assert "Secure" in login.headers.get("set-cookie", "")


def test_auth_fails_closed_without_session_secret(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _signup(client).status_code == 201
    monkeypatch.delenv("SESSION_SECRET")

    expected = {"detail": "SESSION_SECRET is not configured"}
    signup = _signup(client, email="other@example.com", slug="other-bar")
    assert signup.status_code == 500
    assert signup.json() == expected

    login = client.post(
        "/api/auth/login",
        json={"email": SIGNUP["email"], "password": SIGNUP["password"]},
    )
    assert login.status_code == 500
    assert login.json() == expected

    me = client.get("/api/auth/me")
    assert me.status_code == 500
    assert me.json() == expected

    assert _count(db, "bars") == 1
    assert _count(db, "users") == 1
    assert client.post("/api/auth/logout").status_code == 204


def test_password_and_session_helpers_reject_malformed_input() -> None:
    assert verify_password("x", "not-a-hash") is False
    assert verify_password("x", "pbkdf2_sha256$notanint$c2FsdA$aGFzaA") is False
    assert verify_password("x", "bcrypt$10$x$y") is False
    assert verify_session("no-dot", SECRET) is None
    assert verify_session("a.b.c", SECRET) is None
    assert verify_session(".sig", SECRET) is None
    assert verify_session(sign_session({"sub": "u"}, SECRET) + "x", SECRET) is None

    stored = hash_password("password123")
    assert verify_password("password123", stored) is True
    assert verify_password("wrong", stored) is False
