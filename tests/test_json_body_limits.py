"""JSON body size + nesting guards (#169, #242): public, auth, staff and admin routes."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

import routes_public
from local_db import LocalDatabase
from main import create_app

SECRET = "test-session-secret"

UNAUTHENTICATED_JSON_ROUTES = [
    ("POST", "/api/bars/client-errors"),
    ("POST", "/api/bars/funnel-events"),
    ("POST", "/api/bars/demo-bar/feedback"),
    ("POST", "/api/bars/demo-bar/orders"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/signup"),
    ("POST", "/api/staff/session"),
    ("POST", "/api/staff/feedback"),
    ("POST", "/api/staff/orders"),
    ("PATCH", "/api/staff/orders/order-1"),
    ("POST", "/api/staff/menu/categories"),
    ("PATCH", "/api/staff/menu/categories/cat-1"),
    ("POST", "/api/staff/menu/drinks"),
    ("PATCH", "/api/staff/menu/drinks/drink-1"),
    ("PATCH", "/api/admin/bar"),
    ("POST", "/api/admin/shift-codes"),
]

AUTHENTICATED_STAFF_JSON_ROUTES = [
    ("POST", "/api/staff/feedback"),
    ("POST", "/api/staff/orders"),
    ("PATCH", "/api/staff/orders/order-1"),
    ("POST", "/api/staff/menu/categories"),
    ("PATCH", "/api/staff/menu/categories/cat-1"),
    ("POST", "/api/staff/menu/drinks"),
    ("PATCH", "/api/staff/menu/drinks/drink-1"),
]

AUTHENTICATED_ADMIN_JSON_ROUTES = [
    ("PATCH", "/api/admin/bar"),
    ("POST", "/api/admin/bar/price-reentry"),
    ("POST", "/api/admin/shift-codes"),
]

NEWLY_GUARDED_JSON_ROUTES = [
    ("PATCH", "/api/admin/bar"),
    ("POST", "/api/admin/bar/price-reentry"),
    ("POST", "/api/admin/shift-codes"),
    ("POST", "/api/staff/menu/categories"),
    ("PATCH", "/api/staff/menu/categories/cat-1"),
    ("POST", "/api/staff/menu/drinks"),
    ("PATCH", "/api/staff/menu/drinks/drink-1"),
]

ALL_JSON_ROUTES = [
    *[("none", method, path) for method, path in UNAUTHENTICATED_JSON_ROUTES],
    *[("staff", method, path) for method, path in AUTHENTICATED_STAFF_JSON_ROUTES],
    *[("admin", method, path) for method, path in AUTHENTICATED_ADMIN_JSON_ROUTES],
]


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)


def _new_client(db: LocalDatabase) -> TestClient:
    app = create_app()
    app.state.db = db
    return TestClient(app)


def _signup_admin(db: LocalDatabase) -> TestClient:
    admin = _new_client(db)
    response = admin.post(
        "/api/auth/signup",
        json={
            "email": "host@example.com",
            "password": "correct horse",
            "bar_name": "My Bar",
            "slug": "my-bar",
        },
    )
    assert response.status_code == 201, response.text
    return admin


def _staff_client(db: LocalDatabase) -> TestClient:
    admin = _signup_admin(db)
    created = admin.post("/api/admin/shift-codes", json={"role": "bartender"})
    assert created.status_code == 201, created.text
    staff = _new_client(db)
    login = staff.post("/api/staff/session", json={"code": created.json()["code"]})
    assert login.status_code == 200, login.text
    return staff


def _client_for_role(db: LocalDatabase, role: str) -> TestClient:
    if role == "staff":
        return _staff_client(db)
    if role == "admin":
        return _signup_admin(db)
    return _new_client(db)


def _server_error_count(db: LocalDatabase) -> int:
    row = asyncio.run(db.fetch_one("SELECT COUNT(*) AS count FROM server_errors"))
    assert row is not None
    return row["count"]


def _oversized_body() -> bytes:
    return ('{"code":"' + ("a" * (70 * 1024)) + '"}').encode("utf-8")


def _deeply_nested_body() -> bytes:
    return (("[" * 2000) + ("]" * 2000)).encode("utf-8")


def _nested_body(levels: int) -> bytes:
    return (("[" * levels) + "0" + ("]" * levels)).encode("utf-8")


def _lone_surrogate_body() -> bytes:
    return json.dumps(["\ud800"]).encode("ascii")


def test_oversized_json_body_is_rejected_413(client: TestClient) -> None:
    body = '{"error_name":"x","error_message":"' + ("a" * (70 * 1024)) + '"}'
    response = client.post(
        "/api/bars/client-errors",
        content=body.encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json()["detail"] == "Request body too large"


def test_deeply_nested_json_is_rejected_400_not_500(client: TestClient) -> None:
    nested = ("[" * 2000) + ("]" * 2000)
    for path in ("/api/bars/client-errors", "/api/auth/login"):
        response = client.post(
            path,
            content=nested.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 400, path
        assert response.status_code < 500


@pytest.mark.parametrize(("role", "method", "path"), ALL_JSON_ROUTES)
def test_oversized_json_body_is_rejected_413_on_every_json_route(
    db: LocalDatabase, role: str, method: str, path: str
) -> None:
    client = _client_for_role(db, role)
    response = client.request(
        method,
        path,
        content=_oversized_body(),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413, path
    assert response.json()["detail"] == "Request body too large"
    assert _server_error_count(db) == 0


@pytest.mark.parametrize(("role", "method", "path"), ALL_JSON_ROUTES)
def test_deeply_nested_json_is_rejected_400_on_every_json_route(
    db: LocalDatabase, role: str, method: str, path: str
) -> None:
    client = _client_for_role(db, role)
    response = client.request(
        method,
        path,
        content=_deeply_nested_body(),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 400, path
    assert response.json()["detail"] == "JSON nesting too deep"
    assert _server_error_count(db) == 0


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/staff/session"),
        ("PATCH", "/api/admin/bar"),
        ("POST", "/api/staff/menu/drinks"),
    ],
)
def test_malformed_json_behavior_is_unchanged(
    db: LocalDatabase, method: str, path: str
) -> None:
    client = _new_client(db)
    response = client.request(
        method,
        path,
        content=b"{not json",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422, path
    assert _server_error_count(db) == 0


@pytest.mark.parametrize(("method", "path"), NEWLY_GUARDED_JSON_ROUTES)
def test_lone_surrogate_body_is_rejected_before_validation(
    db: LocalDatabase, method: str, path: str
) -> None:
    client = _new_client(db)
    response = client.request(
        method,
        path,
        content=_lone_surrogate_body(),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422, path
    assert response.json() == {"detail": "Invalid UTF-8 string"}
    assert _server_error_count(db) == 0


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/staff/menu/drinks"),
        ("PATCH", "/api/staff/menu/drinks/drink-1"),
    ],
)
def test_staff_menu_drink_rejects_non_utf8_category_id(
    db: LocalDatabase, method: str, path: str
) -> None:
    staff = _staff_client(db)
    body = json.dumps(
        {"name": "Negroni", "price_cents": 100, "category_id": "\ud800"}
    ).encode("ascii")
    response = staff.request(
        method,
        path,
        content=body,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422, path
    assert response.json() == {"detail": "Invalid UTF-8 string"}
    assert _server_error_count(db) == 0


@pytest.mark.parametrize(("levels", "expected_status"), [(32, 422), (33, 400)])
def test_json_nesting_depth_limit_boundary(
    db: LocalDatabase, levels: int, expected_status: int
) -> None:
    client = _new_client(db)
    response = client.post(
        "/api/staff/session",
        content=_nested_body(levels),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == expected_status
    if expected_status == 400:
        assert response.json() == {"detail": "JSON nesting too deep"}
    assert _server_error_count(db) == 0


def test_staff_session_code_length_is_bounded(db: LocalDatabase) -> None:
    client = _new_client(db)
    too_long = client.post("/api/staff/session", json={"code": "A" * 65})
    assert too_long.status_code == 422
    assert _server_error_count(db) == 0

    admin = _signup_admin(db)
    created = admin.post("/api/admin/shift-codes", json={"role": "bartender"})
    assert created.status_code == 201, created.text
    code = created.json()["code"]
    assert len(code) == 14
    ok = client.post("/api/staff/session", json={"code": code})
    assert ok.status_code == 200, ok.text
    assert _server_error_count(db) == 0


class _RaisingJson:
    def __getattr__(self, name: str):
        return getattr(json, name)

    def loads(self, *_args, **_kwargs):
        raise RecursionError("maximum recursion depth exceeded")


def test_recursion_error_from_json_parser_is_rejected_400(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes_public, "json", _RaisingJson())
    response = client.post(
        "/api/staff/session",
        content=b'{"code":"bad"}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "JSON nesting too deep"
    assert _server_error_count(db) == 0
