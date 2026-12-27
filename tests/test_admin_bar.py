from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from auth import SESSION_COOKIE, sign_session
from local_db import LocalDatabase
from main import create_app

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
    assert response.json() == signup["bar"]
    assert set(response.json()) == {
        "id", "slug", "name", "tagline", "currency", "payments_enabled"
    }
    assert isinstance(response.json()["payments_enabled"], bool)
    assert "password_hash" not in response.text
    assert signup["user"]["email"] not in response.text


def test_admin_bar_requires_admin_session(client: TestClient, db: LocalDatabase) -> None:
    signup, token = _signup(client)
    user, bar = signup["user"], signup["bar"]
    now = int(time.time())

    def check_invalid(headers: dict[str, str]) -> None:
        get = client.get("/api/admin/bar", headers=headers)
        patch = client.patch("/api/admin/bar", json={"name": "Hacked"}, headers=headers)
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
    assert response.json() == {"id": bar_id, "slug": "new-bar", "name": "New Bar",
                               "tagline": "Cocktails", "currency": "EUR",
                               "payments_enabled": False}
    row = _bar_row(db, bar_id)
    assert (row["name"], row["tagline"], row["slug"], row["currency"]) == (
        "New Bar", "Cocktails", "new-bar", "EUR"
    )
    assert row["updated_at"] != "2000-01-01T00:00:00Z" and row["updated_at"].endswith("Z")
    assert client.get("/api/bars/my-bar").status_code == 404
    menu = client.get("/api/bars/new-bar")
    assert menu.status_code == 200
    assert menu.json()["bar"] == {"slug": "new-bar", "name": "New Bar", "tagline": "Cocktails",
                                  "currency": "EUR", "payments_enabled": False}


def test_patch_bar_partial_update_and_ignores_uneditable_fields(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    initial, bar_id = signup["bar"], signup["bar"]["id"]
    partial = _patch_bar(client, token, {"tagline": "  Happy hour  "})
    assert partial.status_code == 200
    assert partial.json() == {**initial, "tagline": "Happy hour"}
    assert _bar_row(db, bar_id)["name"] == "My Bar" and _bar_row(db, bar_id)["slug"] == "my-bar"
    ignored = _patch_bar(client, token, {"id": "hacked", "payments_enabled": True})
    assert ignored.status_code == 200
    assert ignored.json() == {**initial, "tagline": "Happy hour"}
    row = _bar_row(db, bar_id)
    assert row["id"] == bar_id and row["payments_enabled"] == 0
    before_empty = row["updated_at"]
    empty = _patch_bar(client, token, {})
    assert empty.status_code == 200 and empty.json() == {**initial, "tagline": "Happy hour"}
    assert _bar_row(db, bar_id)["updated_at"] == before_empty
    own_slug = _patch_bar(client, token, {"slug": "my-bar"})
    assert own_slug.status_code == 200 and own_slug.json() == {**initial, "tagline": "Happy hour"}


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
    assert _get_bar(client, token_b).json() == signup_b["bar"]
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
