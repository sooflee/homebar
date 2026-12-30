from __future__ import annotations

import asyncio
import inspect
import json
import time

import pytest
from fastapi.testclient import TestClient

import auth
from auth import (
    PBKDF2_ITERATIONS,
    RESERVED_SLUGS,
    SESSION_COOKIE,
    hash_password,
    is_valid_email,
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


def _post_json_ascii(client: TestClient, path: str, body: dict):
    """Send JSON with ``\\uXXXX`` escapes (httpx's json= uses ensure_ascii=False)."""
    return client.post(
        path,
        content=json.dumps(body).encode("ascii"),
        headers={"Content-Type": "application/json"},
    )


async def _asgi_get(app, path: str, headers: list[tuple[bytes, bytes]]) -> tuple[int, bytes]:
    """Drive the ASGI app directly so raw (non-ASCII latin-1) headers can be sent."""
    messages: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("test", 1),
        "server": ("test", 80),
    }
    await app(scope, receive, send)
    start = next(m for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return start["status"], body


class _ConflictingDatabase:
    """Wraps LocalDatabase and inserts a competing row right before execute_many."""

    def __init__(self, inner: LocalDatabase, competing: list[tuple[str, tuple]]) -> None:
        self._inner = inner
        self._competing = competing

    async def fetch_all(self, sql, params=()):
        return await self._inner.fetch_all(sql, params)

    async def fetch_one(self, sql, params=()):
        return await self._inner.fetch_one(sql, params)

    async def execute(self, sql, params=()):
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements):
        for sql, params in self._competing:
            await self._inner.execute(sql, params)
        await self._inner.execute_many(statements)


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
        "price_exponent_mode": "legacy_100",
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


@pytest.mark.parametrize(
    ("email", "expected"),
    [
        ("host@example.com", True),
        ("a@b..c", True),
        ("a@" + "." * 250, True),
        ("a@.b.c", True),
        ("a@b.c.", True),
        ("a@..", False),
        ("@example.com", False),
        ("a@", False),
        ("!" * 250, False),
        ("a@b", False),
        ("a@.b", False),
        ("a@b.", False),
        ("a@@b.com", False),
        ("a b@c.com", False),
        ("a@" + "b" * 252 + ".com", False),
        ("\ud800@example.com", False),
    ],
)
def test_is_valid_email_handles_pathological_inputs(email: str, expected: bool) -> None:
    assert is_valid_email(email) is expected


def test_is_valid_email_does_not_use_compiled_regex() -> None:
    # Static/security regression guard for CodeQL py/polynomial-redos: keep the
    # validator as a plain linear scan rather than reintroducing a compiled regex.
    assert not hasattr(auth, "_EMAIL_RE")
    source = inspect.getsource(auth.is_valid_email)
    assert "fullmatch" not in source
    assert "re." not in source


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
    assert verify_password("\ud800" * 8, stored) is False


def test_verify_session_rejects_non_ascii_tokens() -> None:
    assert verify_session("abc.\u00e9", SECRET) is None
    assert verify_session("\u00e9.abc", SECRET) is None
    assert verify_session("pi\u00f1ata.signature", SECRET) is None
    assert verify_session("abc." + "\u00e9" * 43, SECRET) is None
    assert verify_session("abc.def", "\u00e9" * 32) is None
    assert verify_session("abc.def", "\ud800") is None


def test_me_rejects_non_ascii_cookie_without_500(client: TestClient) -> None:
    for cookie in (
        b"homebar_admin=abc.\xe9",
        b"homebar_admin=\xff.\xfe",
        b"homebar_admin=\xc3\xa9.sig",
    ):
        status, body = asyncio.run(
            _asgi_get(client.app, "/api/auth/me", [(b"cookie", cookie)])
        )
        assert status == 401
        assert body == b'{"detail":"Not authenticated"}'


@pytest.mark.parametrize(
    "overrides",
    [
        {"email": "\ud800host@example.com"},
        {"password": "\ud800" * 8},
        {"bar_name": "Bad\ud800Bar"},
    ],
)
def test_signup_rejects_non_utf8_encodable_strings(
    client: TestClient, db: LocalDatabase, overrides: dict
) -> None:
    response = _post_json_ascii(client, "/api/auth/signup", {**SIGNUP, **overrides})

    assert response.status_code == 422
    assert "detail" in response.json()
    assert _count(db, "bars") == 0
    assert _count(db, "users") == 0


def test_login_rejects_non_utf8_encodable_strings(
    client: TestClient, db: LocalDatabase
) -> None:
    assert _signup(client).status_code == 201
    assert client.post("/api/auth/logout").status_code == 204

    for body in (
        {"email": "host@example.com", "password": "\ud800" * 8},
        {"email": "\ud800@example.com", "password": SIGNUP["password"]},
    ):
        response = _post_json_ascii(client, "/api/auth/login", body)
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid email or password"}
        assert "set-cookie" not in response.headers


def test_signup_concurrent_duplicate_email_returns_409(db: LocalDatabase) -> None:
    app = create_app()
    app.state.db = _ConflictingDatabase(
        db,
        [
            (
                "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
                "created_at, updated_at) VALUES ('racebar', 'race-bar', 'Race', '', 'USD', 0, "
                "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
                (),
            ),
            (
                "INSERT INTO users (id, bar_id, email, password_hash, role, created_at) "
                "VALUES ('raceuser', 'racebar', 'host@example.com', 'x', 'admin', "
                "'2026-01-01T00:00:00Z')",
                (),
            ),
        ],
    )
    with TestClient(app) as race_client:
        response = _signup(race_client)

    assert response.status_code == 409
    assert response.json() == {"detail": "Email is already registered"}
    assert asyncio.run(db.fetch_all("SELECT id FROM bars WHERE slug = 'my-bar'")) == []
    assert _count(db, "bars") == 1
    assert _count(db, "users") == 1


def test_signup_concurrent_duplicate_slug_returns_409(db: LocalDatabase) -> None:
    app = create_app()
    app.state.db = _ConflictingDatabase(
        db,
        [
            (
                "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
                "created_at, updated_at) VALUES ('racebar', 'my-bar', 'Race', '', 'USD', 0, "
                "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
                (),
            )
        ],
    )
    with TestClient(app) as race_client:
        response = _signup(race_client)

    assert response.status_code == 409
    assert response.json() == {"detail": "Slug is already taken"}
    assert _count(db, "bars") == 1
    assert _count(db, "users") == 0


def test_signup_trims_slug_whitespace(client: TestClient, db: LocalDatabase) -> None:
    response = _signup(client, slug="  my-bar\t")

    assert response.status_code == 201
    body = response.json()
    assert body["bar"]["slug"] == "my-bar"
    row = asyncio.run(db.fetch_one("SELECT slug FROM bars WHERE id = ?", (body["bar"]["id"],)))
    assert row is not None
    assert row["slug"] == "my-bar"
    assert client.get("/api/bars/my-bar").status_code == 200


def test_signup_padded_reserved_slug_is_reserved(client: TestClient, db: LocalDatabase) -> None:
    response = _signup(client, slug="  admin  ")

    assert response.status_code == 422
    assert response.json() == {"detail": "Slug is reserved"}
    assert _count(db, "bars") == 0


def test_auth_bar_payloads_expose_persisted_price_exponent_mode(
    client: TestClient, db: LocalDatabase
) -> None:
    response = _signup(client)
    assert response.status_code == 201
    token = response.cookies[SESSION_COOKIE]
    bar_id = response.json()["bar"]["id"]
    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'minor_units' "
            "WHERE id = ?",
            (bar_id,),
        )
    )

    me = _me(client, token)
    assert me.status_code == 200
    assert me.json()["bar"]["price_exponent_mode"] == "minor_units"
    login = client.post(
        "/api/auth/login",
        json={"email": SIGNUP["email"], "password": SIGNUP["password"]},
    )
    assert login.status_code == 200
    assert login.json()["bar"]["price_exponent_mode"] == "minor_units"
    assert client.get("/api/auth/me").json()["bar"]["price_exponent_mode"] == "minor_units"
