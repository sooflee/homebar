from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from auth import (
    SESSION_COOKIE,
    SHIFT_CODE_ALPHABET,
    STAFF_ROLES,
    STAFF_SESSION_COOKIE,
    STAFF_SESSION_MAX_AGE,
    generate_shift_code,
    hash_shift_code,
    make_staff_token,
    normalize_shift_code,
    require_staff_roles,
    require_staff_session,
    sign_session,
    verify_session,
)
from local_db import LocalDatabase
from main import create_app

SECRET = "test-session-secret"
ADMIN = {
    "email": "host@example.com",
    "password": "correct horse",
    "bar_name": "My Bar",
    "slug": "my-bar",
}
SHIFT_CODE_RE = re.compile(
    rf"^[{SHIFT_CODE_ALPHABET}]{{4}}-[{SHIFT_CODE_ALPHABET}]{{4}}-[{SHIFT_CODE_ALPHABET}]{{4}}$"
)
_SESSION_DEP = Annotated[dict, Depends(require_staff_session)]
_BARTENDER_DEP = Annotated[dict, Depends(require_staff_roles("bartender"))]


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)


def _signup(client: TestClient, **overrides):
    return client.post("/api/auth/signup", json={**ADMIN, **overrides})


def _create_code(client: TestClient, **body):
    return client.post("/api/admin/shift-codes", json={"role": "bartender", **body})


def _post_json_ascii(client: TestClient, path: str, body: dict):
    """Send JSON with ``\\uXXXX`` escapes (httpx's json= uses ensure_ascii=False)."""
    return client.post(
        path,
        content=json.dumps(body).encode("ascii"),
        headers={"Content-Type": "application/json"},
    )


def _other_client(db: LocalDatabase) -> TestClient:
    app = create_app()
    app.state.db = db
    return TestClient(app)


def _me_with_staff_cookie(client: TestClient, token: str):
    return client.get("/api/staff/me", headers={"Cookie": f"{STAFF_SESSION_COOKIE}={token}"})


def test_admin_create_shift_code_returns_plaintext_once_and_stores_hash(
    client: TestClient, db: LocalDatabase
) -> None:
    signup = _signup(client)
    assert signup.status_code == 201
    admin, bar = signup.json()["user"], signup.json()["bar"]

    response = client.post(
        "/api/admin/shift-codes",
        json={
            "label": "  Friday night  ",
            "role": "bartender",
            "expires_at": "2999-01-01T00:00:00Z",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"shift_code", "code"}
    code = body["code"]
    assert SHIFT_CODE_RE.fullmatch(code)
    assert response.text.count(code) == 1

    shift = body["shift_code"]
    assert set(shift) == {"id", "label", "role", "created_at", "expires_at", "revoked_at"}
    assert len(shift["id"]) == 32
    assert shift["label"] == "Friday night"
    assert shift["role"] == "bartender"
    assert shift["created_at"].endswith("Z")
    assert shift["expires_at"] == "2999-01-01T00:00:00Z"
    assert shift["revoked_at"] is None
    assert "code_hash" not in response.text
    assert "sha256$" not in response.text

    rows = asyncio.run(db.fetch_all("SELECT * FROM shift_codes"))
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == shift["id"]
    assert row["bar_id"] == bar["id"]
    assert row["created_by"] == admin["id"]
    assert row["label"] == "Friday night"
    assert row["role"] == "bartender"
    assert row["expires_at"] == "2999-01-01T00:00:00Z"
    assert row["revoked_at"] is None
    assert row["code_hash"].startswith("sha256$")
    assert row["code_hash"] != code
    assert row["code_hash"] == hash_shift_code(code)

    listing = client.get("/api/admin/shift-codes")
    assert listing.status_code == 200
    assert listing.json() == {"shift_codes": [shift]}
    assert code not in listing.text
    assert "code_hash" not in listing.text
    assert "sha256$" not in listing.text


def test_admin_list_shift_codes_returns_only_own_bar_newest_first(
    client: TestClient, db: LocalDatabase
) -> None:
    assert _signup(client).status_code == 201
    first_id = _create_code(client, label="First").json()["shift_code"]["id"]
    second_id = _create_code(client, label="Second").json()["shift_code"]["id"]
    asyncio.run(
        db.execute(
            "UPDATE shift_codes SET created_at = ? WHERE id = ?",
            ("2026-01-01T00:00:00Z", first_id),
        )
    )
    asyncio.run(
        db.execute(
            "UPDATE shift_codes SET created_at = ? WHERE id = ?",
            ("2026-01-02T00:00:00Z", second_id),
        )
    )

    with _other_client(db) as other:
        assert _signup(
            other,
            email="other@example.com",
            bar_name="Other Bar",
            slug="other-bar",
        ).status_code == 201
        other_id = _create_code(other, label="Other").json()["shift_code"]["id"]

    response = client.get("/api/admin/shift-codes")

    assert response.status_code == 200
    items = response.json()["shift_codes"]
    assert [item["id"] for item in items] == [second_id, first_id]
    assert [item["label"] for item in items] == ["Second", "First"]
    assert other_id not in {item["id"] for item in items}


def test_admin_revoke_sets_revoked_at_is_idempotent_and_bar_scoped(
    client: TestClient, db: LocalDatabase
) -> None:
    assert _signup(client).status_code == 201
    shift_code_id = _create_code(client).json()["shift_code"]["id"]

    response = client.delete(f"/api/admin/shift-codes/{shift_code_id}")
    assert response.status_code == 204
    assert response.content == b""
    row = asyncio.run(
        db.fetch_one("SELECT revoked_at FROM shift_codes WHERE id = ?", (shift_code_id,))
    )
    assert row is not None and row["revoked_at"] is not None

    asyncio.run(
        db.execute(
            "UPDATE shift_codes SET revoked_at = ? WHERE id = ?",
            ("2026-01-01T00:00:00Z", shift_code_id),
        )
    )
    again = client.delete(f"/api/admin/shift-codes/{shift_code_id}")
    assert again.status_code == 204
    row = asyncio.run(
        db.fetch_one("SELECT revoked_at FROM shift_codes WHERE id = ?", (shift_code_id,))
    )
    assert row is not None and row["revoked_at"] == "2026-01-01T00:00:00Z"

    unknown = client.delete("/api/admin/shift-codes/does-not-exist")
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "Shift code not found"}

    with _other_client(db) as other:
        assert _signup(
            other,
            email="other@example.com",
            bar_name="Other Bar",
            slug="other-bar",
        ).status_code == 201
        other_id = _create_code(other).json()["shift_code"]["id"]
    cross_bar = client.delete(f"/api/admin/shift-codes/{other_id}")
    assert cross_bar.status_code == 404
    assert cross_bar.json() == {"detail": "Shift code not found"}
    other_row = asyncio.run(
        db.fetch_one("SELECT revoked_at FROM shift_codes WHERE id = ?", (other_id,))
    )
    assert other_row is not None and other_row["revoked_at"] is None


def test_admin_shift_code_endpoints_require_admin_session(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected_auth = {"detail": "Not authenticated"}
    assert client.get("/api/admin/shift-codes").status_code == 401
    assert client.post("/api/admin/shift-codes", json={"role": "bartender"}).json() == expected_auth
    assert client.delete("/api/admin/shift-codes/nope").json() == expected_auth

    assert _signup(client).status_code == 201
    created = _create_code(client).json()
    assert client.post("/api/auth/logout").status_code == 204
    assert client.post("/api/staff/session", json={"code": created["code"]}).status_code == 200

    assert client.get("/api/admin/shift-codes").status_code == 401
    assert client.post("/api/admin/shift-codes", json={"role": "bartender"}).status_code == 401
    assert client.delete(f"/api/admin/shift-codes/{created['shift_code']['id']}").status_code == 401

    monkeypatch.delenv("SESSION_SECRET")
    expected_secret = {"detail": "SESSION_SECRET is not configured"}
    for response in (
        client.get("/api/admin/shift-codes"),
        client.post("/api/admin/shift-codes", json={"role": "bartender"}),
        client.delete(f"/api/admin/shift-codes/{created['shift_code']['id']}"),
    ):
        assert response.status_code == 500
        assert response.json() == expected_secret


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"role": "manager"}, "Role must be bartender or server"),
        ({"role": ""}, "Role must be bartender or server"),
        ({"role": 123}, "Role must be bartender or server"),
        ({"role": "bartender", "label": "x" * 81}, "Label must be 0-80 characters"),
        ({"role": "bartender", "label": "  " + "x" * 81}, "Label must be 0-80 characters"),
        (
            {"role": "bartender", "expires_at": "not-a-date"},
            "Expires at must be a future UTC timestamp",
        ),
        (
            {"role": "bartender", "expires_at": "2026-01-01T00:00:00"},
            "Expires at must be a future UTC timestamp",
        ),
        (
            {"role": "bartender", "expires_at": "2026-01-01T00:00:00+00:00"},
            "Expires at must be a future UTC timestamp",
        ),
        (
            {"role": "bartender", "expires_at": "2026-13-01T00:00:00Z"},
            "Expires at must be a future UTC timestamp",
        ),
        (
            {"role": "bartender", "expires_at": "2020-01-01T00:00:00Z"},
            "Expires at must be a future UTC timestamp",
        ),
        (
            {"role": "bartender", "expires_at": 1234567890},
            "Expires at must be a future UTC timestamp",
        ),
    ],
)
def test_admin_create_shift_code_validation(
    client: TestClient, db: LocalDatabase, body: dict, detail: str
) -> None:
    assert _signup(client).status_code == 201

    response = client.post("/api/admin/shift-codes", json=body)

    assert response.status_code == 422
    assert response.json() == {"detail": detail}
    assert asyncio.run(db.fetch_all("SELECT id FROM shift_codes")) == []


def test_admin_create_shift_code_rejects_non_utf8_label_and_allows_blank_label(
    client: TestClient, db: LocalDatabase
) -> None:
    assert _signup(client).status_code == 201

    bad = _post_json_ascii(
        client, "/api/admin/shift-codes", {"role": "bartender", "label": "Bad\ud800"}
    )
    assert bad.status_code == 422
    assert bad.json() == {"detail": "Invalid UTF-8 string"}

    ok = client.post("/api/admin/shift-codes", json={"role": "server", "label": "   "})
    assert ok.status_code == 201
    assert ok.json()["shift_code"]["label"] == ""
    assert len(asyncio.run(db.fetch_all("SELECT id FROM shift_codes"))) == 1


def test_staff_login_with_valid_code_sets_cookie_and_me_returns_bar_role(
    client: TestClient,
) -> None:
    signup = _signup(client)
    assert signup.status_code == 201
    bar = signup.json()["bar"]
    created = _create_code(client, label="Friday shift", role="bartender").json()
    assert client.post("/api/auth/logout").status_code == 204

    typed = "  " + created["code"].lower().replace("-", " ") + "  "
    response = client.post("/api/staff/session", json={"code": typed})

    assert response.status_code == 200
    body = response.json()
    assert body == {"bar": bar, "role": "bartender", "label": "Friday shift"}
    set_cookie = response.headers.get("set-cookie", "")
    assert f"{STAFF_SESSION_COOKIE}=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    assert "Path=/" in set_cookie
    assert "Max-Age=43200" in set_cookie
    assert "Secure" not in set_cookie

    me = client.get("/api/staff/me")
    assert me.status_code == 200
    assert me.json() == body

    token = client.cookies.get(STAFF_SESSION_COOKIE)
    payload = verify_session(token, SECRET)
    assert payload is not None
    assert payload["bar_id"] == bar["id"]
    assert payload["role"] == "bartender"
    assert payload["shift_code_id"] == created["shift_code"]["id"]
    assert payload["exp"] - payload["iat"] == STAFF_SESSION_MAX_AGE
    assert "sub" not in payload


def test_staff_login_rejects_bad_unknown_expired_and_revoked_codes(
    client: TestClient, db: LocalDatabase
) -> None:
    assert _signup(client).status_code == 201
    expired = _create_code(client, label="Expired").json()
    revoked = _create_code(client, label="Revoked").json()
    asyncio.run(
        db.execute(
            "UPDATE shift_codes SET expires_at = ? WHERE id = ?",
            ("2020-01-01T00:00:00Z", expired["shift_code"]["id"]),
        )
    )
    assert client.delete(f"/api/admin/shift-codes/{revoked['shift_code']['id']}").status_code == 204
    assert client.post("/api/auth/logout").status_code == 204

    bad_codes = [
        "WRONG-CODE",
        "ZZZZ-ZZZZ-ZZZZ",
        "",
        "café-2345",
        expired["code"].lower().replace("-", " "),
        revoked["code"],
    ]
    for code in bad_codes:
        response = client.post("/api/staff/session", json={"code": code})
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid or expired code"}
        assert "set-cookie" not in response.headers
        assert STAFF_SESSION_COOKIE not in client.cookies
    too_long = client.post("/api/staff/session", json={"code": "A" * 65})
    assert too_long.status_code == 422
    assert "set-cookie" not in too_long.headers


def test_staff_cookie_secure_flag_in_https_requests(db: LocalDatabase) -> None:
    app = create_app()
    app.state.db = db
    with TestClient(app, base_url="https://testserver") as https_client:
        assert _signup(https_client).status_code == 201
        code = _create_code(https_client).json()["code"]
        assert https_client.post("/api/auth/logout").status_code == 204

        login = https_client.post("/api/staff/session", json={"code": code})
        assert login.status_code == 200
        set_cookie = login.headers.get("set-cookie", "")
        assert f"{STAFF_SESSION_COOKIE}=" in set_cookie
        assert "Secure" in set_cookie
        assert "HttpOnly" in set_cookie
        assert "SameSite=lax" in set_cookie
        assert "Max-Age=43200" in set_cookie

        logout = https_client.delete("/api/staff/session")
        assert logout.status_code == 204
        clear_cookie = logout.headers.get("set-cookie", "")
        assert "Secure" in clear_cookie
        assert "Max-Age=0" in clear_cookie


def test_staff_logout_clears_cookie_and_me_requires_session(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _signup(client).status_code == 201
    code = _create_code(client).json()["code"]
    assert client.post("/api/auth/logout").status_code == 204
    assert client.post("/api/staff/session", json={"code": code}).status_code == 200
    assert client.get("/api/staff/me").status_code == 200

    response = client.delete("/api/staff/session")
    assert response.status_code == 204
    assert response.content == b""
    set_cookie = response.headers.get("set-cookie", "")
    assert f"{STAFF_SESSION_COOKIE}=" in set_cookie
    assert "Max-Age=0" in set_cookie
    assert "Path=/" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    assert "Secure" not in set_cookie
    me = client.get("/api/staff/me")
    assert me.status_code == 401
    assert me.json() == {"detail": "Not authenticated"}

    again = client.delete("/api/staff/session")
    assert again.status_code == 204
    assert "Max-Age=0" in again.headers.get("set-cookie", "")

    # Logout does not require SESSION_SECRET.
    assert client.post("/api/staff/session", json={"code": code}).status_code == 200
    monkeypatch.delenv("SESSION_SECRET")
    assert client.delete("/api/staff/session").status_code == 204
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    assert client.get("/api/staff/me").status_code == 401


def test_revoking_shift_code_invalidates_existing_staff_session(
    client: TestClient, db: LocalDatabase
) -> None:
    assert _signup(client).status_code == 201
    first = _create_code(client, label="First").json()
    assert client.post("/api/auth/logout").status_code == 204
    assert client.post("/api/staff/session", json={"code": first["code"]}).status_code == 200
    assert client.get("/api/staff/me").status_code == 200

    with _other_client(db) as admin_client:
        login = admin_client.post(
            "/api/auth/login",
            json={"email": ADMIN["email"], "password": ADMIN["password"]},
        )
        assert login.status_code == 200
        revoked = admin_client.delete(
            f"/api/admin/shift-codes/{first['shift_code']['id']}"
        )
        assert revoked.status_code == 204
        second = _create_code(admin_client, label="Second").json()

    me = client.get("/api/staff/me")
    assert me.status_code == 401
    assert me.json() == {"detail": "Not authenticated"}

    assert client.post("/api/staff/session", json={"code": second["code"]}).status_code == 200
    assert client.get("/api/staff/me").status_code == 200
    asyncio.run(
        db.execute(
            "UPDATE shift_codes SET expires_at = ? WHERE id = ?",
            ("2020-01-01T00:00:00Z", second["shift_code"]["id"]),
        )
    )
    assert client.get("/api/staff/me").status_code == 401


def test_staff_session_is_scoped_to_its_bar(client: TestClient, db: LocalDatabase) -> None:
    signup = _signup(client)
    assert signup.status_code == 201
    bar_a_id = signup.json()["bar"]["id"]
    code_a = _create_code(client, label="Bar A").json()

    with _other_client(db) as other:
        other_signup = _signup(
            other,
            email="other@example.com",
            bar_name="Other Bar",
            slug="other-bar",
        )
        assert other_signup.status_code == 201
        bar_b_id = other_signup.json()["bar"]["id"]
        code_b = _create_code(other, label="Bar B").json()
        assert other.post("/api/auth/logout").status_code == 204
        login_b = other.post("/api/staff/session", json={"code": code_b["code"]})
        assert login_b.status_code == 200
        assert login_b.json()["bar"]["id"] == bar_b_id
        assert other.get("/api/staff/me").json()["bar"]["id"] == bar_b_id

    assert client.post("/api/auth/logout").status_code == 204
    assert client.post("/api/staff/session", json={"code": code_a["code"]}).status_code == 200
    me = client.get("/api/staff/me")
    assert me.status_code == 200
    assert me.json()["bar"]["id"] == bar_a_id

    token = client.cookies.get(STAFF_SESSION_COOKIE)
    assert token
    client.cookies.clear()
    assert _me_with_staff_cookie(client, token).status_code == 200

    tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
    assert _me_with_staff_cookie(client, tampered).status_code == 401

    swapped_bar = make_staff_token(bar_b_id, "bartender", code_a["shift_code"]["id"], SECRET)
    assert _me_with_staff_cookie(client, swapped_bar).status_code == 401

    other_bar_code = make_staff_token(
        bar_a_id, "bartender", code_b["shift_code"]["id"], SECRET
    )
    assert _me_with_staff_cookie(client, other_bar_code).status_code == 401

    wrong_role = make_staff_token(bar_a_id, "server", code_a["shift_code"]["id"], SECRET)
    assert _me_with_staff_cookie(client, wrong_role).status_code == 401


def test_staff_role_guards_require_session_and_enforce_roles(
    client: TestClient, db: LocalDatabase
) -> None:
    signup = _signup(client)
    assert signup.status_code == 201
    bar_id = signup.json()["bar"]["id"]
    admin_token = client.cookies.get(SESSION_COOKIE)
    assert admin_token
    bartender_code = _create_code(client, role="bartender").json()
    server_code = _create_code(client, role="server").json()
    assert client.post("/api/auth/logout").status_code == 204

    bartender_token = make_staff_token(
        bar_id, "bartender", bartender_code["shift_code"]["id"], SECRET
    )
    server_token = make_staff_token(bar_id, "server", server_code["shift_code"]["id"], SECRET)

    app = FastAPI()
    app.state.db = db

    @app.get("/session")
    async def session_route(session: _SESSION_DEP):
        return {"role": session["role"]}

    @app.get("/bartender")
    async def bartender_route(session: _BARTENDER_DEP):
        return {"role": session["role"]}

    with TestClient(app) as guard_client:
        for path in ("/session", "/bartender"):
            response = guard_client.get(path)
            assert response.status_code == 401
            assert response.json() == {"detail": "Not authenticated"}

        server_cookie = {"Cookie": f"{STAFF_SESSION_COOKIE}={server_token}"}
        response = guard_client.get("/session", headers=server_cookie)
        assert response.status_code == 200
        assert response.json() == {"role": "server"}
        denied = guard_client.get("/bartender", headers=server_cookie)
        assert denied.status_code == 403
        assert denied.json() == {"detail": "Insufficient role"}

        response = guard_client.get(
            "/bartender", headers={"Cookie": f"{STAFF_SESSION_COOKIE}={bartender_token}"}
        )
        assert response.status_code == 200
        assert response.json() == {"role": "bartender"}

        admin_cookie = {"Cookie": f"{SESSION_COOKIE}={admin_token}"}
        response = guard_client.get("/session", headers=admin_cookie)
        assert response.status_code == 200
        assert response.json() == {"role": "admin"}
        response = guard_client.get("/bartender", headers=admin_cookie)
        assert response.status_code == 200
        assert response.json() == {"role": "admin"}


def test_shift_code_helpers_normalize_generate_and_hash(client: TestClient) -> None:
    assert STAFF_ROLES == ("bartender", "server")
    generated = [generate_shift_code() for _ in range(20)]
    for code in generated:
        assert SHIFT_CODE_RE.fullmatch(code)
        assert set(code.replace("-", "")) <= set(SHIFT_CODE_ALPHABET)
    assert len(set(generated)) == 20

    assert normalize_shift_code(" demo-2345-6789 ") == "DEMO23456789"
    assert normalize_shift_code("demo 2345 6789") == "DEMO23456789"
    assert normalize_shift_code("d-e-m-o") == "DEMO"
    assert normalize_shift_code("A" * 64) == "A" * 64
    assert normalize_shift_code("A" * 65) is None
    assert normalize_shift_code("café") is None
    assert normalize_shift_code("\ud800") is None

    expected = "sha256$" + hashlib.sha256(b"DEMO23456789").hexdigest()
    assert hash_shift_code("demo-2345-6789") == expected
    assert hash_shift_code(" DEMO 2345 6789 ") == expected
    assert hash_shift_code(generate_shift_code()).startswith("sha256$")
    with pytest.raises(ValueError):
        hash_shift_code("café")
    with pytest.raises(ValueError):
        hash_shift_code("A" * 65)

    now = int(time.time())
    staff_payload = {
        "bar_id": "bar-1",
        "role": "bartender",
        "shift_code_id": "shift-1",
        "iat": now,
        "exp": now + 60,
    }
    assert verify_session(sign_session(staff_payload, SECRET), SECRET) == staff_payload
    server_payload = {**staff_payload, "role": "server"}
    assert verify_session(sign_session(server_payload, SECRET), SECRET) == server_payload
    missing_shift = {k: v for k, v in staff_payload.items() if k != "shift_code_id"}
    assert verify_session(sign_session(missing_shift, SECRET), SECRET) is None
    assert (
        verify_session(
            sign_session({"sub": "u", "role": "admin", "exp": now + 60}, SECRET), SECRET
        )
        is None
    )
    admin_payload = {"sub": "u", "bar_id": "b", "role": "admin", "iat": now, "exp": now + 60}
    assert verify_session(sign_session(admin_payload, SECRET), SECRET) == admin_payload
    expired_payload = {**admin_payload, "exp": now - 1}
    assert verify_session(sign_session(expired_payload, SECRET), SECRET) is None
    assert verify_session(sign_session({**staff_payload, "role": "guest"}, SECRET), SECRET) is None
    assert (
        verify_session(sign_session({**staff_payload, "bar_id": 123}, SECRET), SECRET) is None
    )
    assert (
        verify_session(sign_session({**staff_payload, "shift_code_id": 123}, SECRET), SECRET)
        is None
    )

    assert _signup(client).status_code == 201
    assert client.post("/api/auth/logout").status_code == 204
    response = _post_json_ascii(client, "/api/staff/session", {"code": "café"})
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid or expired code"}
    assert "set-cookie" not in response.headers
    invalid_utf8 = _post_json_ascii(client, "/api/staff/session", {"code": "\ud800"})
    assert invalid_utf8.status_code == 422
    assert invalid_utf8.json() == {"detail": "Invalid UTF-8 string"}
    assert "set-cookie" not in invalid_utf8.headers
    too_long = _post_json_ascii(client, "/api/staff/session", {"code": "A" * 65})
    assert too_long.status_code == 422
    assert "set-cookie" not in too_long.headers


def test_staff_login_fails_closed_without_session_secret(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _signup(client).status_code == 201
    code = _create_code(client).json()["code"]
    assert client.post("/api/auth/logout").status_code == 204

    monkeypatch.delenv("SESSION_SECRET")
    expected = {"detail": "SESSION_SECRET is not configured"}
    for candidate in (code, "WRONG-CODE"):
        response = client.post("/api/staff/session", json={"code": candidate})
        assert response.status_code == 500
        assert response.json() == expected
        assert "set-cookie" not in response.headers

    me = client.get("/api/staff/me")
    assert me.status_code == 500
    assert me.json() == expected
    assert client.delete("/api/staff/session").status_code == 204


def _set_cookie_headers(response) -> list[str]:
    return response.headers.get_list("set-cookie")


def _cookie_header(response, key: str) -> str:
    matches = [h for h in _set_cookie_headers(response) if h.startswith(f"{key}=")]
    assert len(matches) == 1, f"expected one Set-Cookie for {key}, got {matches}"
    return matches[0]


def _assert_cleared_cookie(header: str, key: str) -> None:
    assert header.startswith(f"{key}=\"\";") or header.startswith(f"{key}=;")
    assert "Max-Age=0" in header
    assert "HttpOnly" in header
    assert "SameSite=lax" in header
    assert "Path=/" in header


def test_host_login_overrides_stale_staff_cookie_from_another_bar(
    client: TestClient, db: LocalDatabase
) -> None:
    assert _signup(client).status_code == 201
    code_a = _create_code(client, label="Bar A").json()
    assert client.post("/api/auth/logout").status_code == 204
    staff_login = client.post("/api/staff/session", json={"code": code_a["code"]})
    assert staff_login.status_code == 200
    stale_staff_token = client.cookies.get(STAFF_SESSION_COOKIE)
    assert stale_staff_token

    with _other_client(db) as host_b:
        signup_b = _signup(
            host_b,
            email="host-b@example.com",
            bar_name="Bar B",
            slug="bar-b",
        )
        assert signup_b.status_code == 201
        bar_b_id = signup_b.json()["bar"]["id"]

    login = client.post(
        "/api/auth/login",
        json={"email": "host-b@example.com", "password": ADMIN["password"]},
    )
    assert login.status_code == 200
    clear_header = _cookie_header(login, STAFF_SESSION_COOKIE)
    _assert_cleared_cookie(clear_header, STAFF_SESSION_COOKIE)
    assert "Secure" not in clear_header
    assert STAFF_SESSION_COOKIE not in client.cookies
    admin_token = client.cookies.get(SESSION_COOKIE)
    assert admin_token

    me = client.get("/api/staff/me")
    assert me.status_code == 200
    assert me.json()["bar"]["id"] == bar_b_id
    assert me.json()["role"] == "admin"
    assert me.json()["label"] == ""

    # Both cookies sent together still resolve the admin session first.
    with _other_client(db) as mixed:
        both = mixed.get(
            "/api/staff/me",
            headers={
                "Cookie": f"{SESSION_COOKIE}={admin_token}; "
                f"{STAFF_SESSION_COOKIE}={stale_staff_token}"
            },
        )
        assert both.status_code == 200
        assert both.json()["bar"]["id"] == bar_b_id
        assert both.json()["role"] == "admin"
        assert both.json()["label"] == ""


def test_host_signup_overrides_stale_staff_cookie(
    client: TestClient, db: LocalDatabase
) -> None:
    assert _signup(client).status_code == 201
    code_a = _create_code(client, label="Bar A").json()
    assert client.post("/api/auth/logout").status_code == 204
    assert client.post("/api/staff/session", json={"code": code_a["code"]}).status_code == 200
    assert STAFF_SESSION_COOKIE in client.cookies

    signup = _signup(
        client,
        email="new-host@example.com",
        bar_name="New Bar",
        slug="new-bar",
    )
    assert signup.status_code == 201
    new_bar_id = signup.json()["bar"]["id"]
    _assert_cleared_cookie(
        _cookie_header(signup, STAFF_SESSION_COOKIE), STAFF_SESSION_COOKIE
    )
    assert STAFF_SESSION_COOKIE not in client.cookies

    me = client.get("/api/staff/me")
    assert me.status_code == 200
    assert me.json()["bar"]["id"] == new_bar_id
    assert me.json()["role"] == "admin"
    assert me.json()["label"] == ""


def test_admin_logout_clears_admin_and_stale_staff_cookies(
    client: TestClient, db: LocalDatabase
) -> None:
    signup = _signup(client)
    assert signup.status_code == 201
    bar_id = signup.json()["bar"]["id"]
    code = _create_code(client, label="Bar A").json()
    staff_token = make_staff_token(bar_id, "bartender", code["shift_code"]["id"], SECRET)
    client.cookies.set(STAFF_SESSION_COOKIE, staff_token, domain="testserver.local", path="/")
    assert SESSION_COOKIE in client.cookies
    assert STAFF_SESSION_COOKIE in client.cookies

    response = client.post("/api/auth/logout")
    assert response.status_code == 204
    _assert_cleared_cookie(_cookie_header(response, SESSION_COOKIE), SESSION_COOKIE)
    _assert_cleared_cookie(
        _cookie_header(response, STAFF_SESSION_COOKIE), STAFF_SESSION_COOKIE
    )
    assert SESSION_COOKIE not in client.cookies
    assert STAFF_SESSION_COOKIE not in client.cookies
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me").json() == {"detail": "Not authenticated"}
    staff_me = client.get("/api/staff/me")
    assert staff_me.status_code == 401
    assert staff_me.json() == {"detail": "Not authenticated"}

    # Idempotent even with no cookies present: still both clear headers.
    again = client.post("/api/auth/logout")
    assert again.status_code == 204
    _assert_cleared_cookie(_cookie_header(again, SESSION_COOKIE), SESSION_COOKIE)
    _assert_cleared_cookie(
        _cookie_header(again, STAFF_SESSION_COOKIE), STAFF_SESSION_COOKIE
    )


def test_staff_login_clears_stale_admin_cookie(client: TestClient) -> None:
    signup = _signup(client)
    assert signup.status_code == 201
    code = _create_code(client, label="Friday shift").json()
    assert SESSION_COOKIE in client.cookies

    response = client.post("/api/staff/session", json={"code": code["code"]})
    assert response.status_code == 200
    _assert_cleared_cookie(_cookie_header(response, SESSION_COOKIE), SESSION_COOKIE)
    assert SESSION_COOKIE not in client.cookies
    assert STAFF_SESSION_COOKIE in client.cookies

    me = client.get("/api/staff/me")
    assert me.status_code == 200
    assert me.json()["role"] == "bartender"
    assert me.json()["label"] == "Friday shift"

    # Failed staff sign-in emits no cookie headers.
    failed = client.post("/api/staff/session", json={"code": "WRONG-CODE"})
    assert failed.status_code == 401
    assert "set-cookie" not in failed.headers


def test_clear_cookie_headers_include_secure_for_https(db: LocalDatabase) -> None:
    app = create_app()
    app.state.db = db
    with TestClient(app, base_url="https://testserver") as https_client:
        assert _signup(https_client).status_code == 201
        code = _create_code(https_client).json()
        logout = https_client.post("/api/auth/logout")
        assert logout.status_code == 204
        for key in (SESSION_COOKIE, STAFF_SESSION_COOKIE):
            header = _cookie_header(logout, key)
            _assert_cleared_cookie(header, key)
            assert "Secure" in header

        staff_login = https_client.post("/api/staff/session", json={"code": code["code"]})
        assert staff_login.status_code == 200
        admin_clear = _cookie_header(staff_login, SESSION_COOKIE)
        _assert_cleared_cookie(admin_clear, SESSION_COOKIE)
        assert "Secure" in admin_clear

        assert https_client.post("/api/auth/login", json={
            "email": ADMIN["email"],
            "password": ADMIN["password"],
        }).status_code == 200
        logout2 = https_client.post("/api/auth/logout")
        assert logout2.status_code == 204
        assert "Secure" in _cookie_header(logout2, SESSION_COOKIE)
        assert "Secure" in _cookie_header(logout2, STAFF_SESSION_COOKIE)
