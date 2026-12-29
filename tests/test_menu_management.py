from __future__ import annotations

import asyncio
import json
import re

import pytest
from fastapi.testclient import TestClient

from local_db import LocalDatabase
from main import create_app

SECRET = "test-session-secret"
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
IMG_MSG = "image_url must be an http(s) URL or null"
CATEGORY_KEYS = {"id", "name", "sort_order"}
DRINK_KEYS = {
    "id",
    "category_id",
    "name",
    "description",
    "price_cents",
    "image_url",
    "is_available",
    "sort_order",
    "kind",
}


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)


def _client(db: LocalDatabase) -> TestClient:
    app = create_app()
    app.state.db = db
    return TestClient(app)


def _signup(
    db: LocalDatabase,
    *,
    email: str = "host@example.com",
    slug: str = "my-bar",
    bar_name: str = "My Bar",
) -> tuple[TestClient, dict]:
    client = _client(db)
    response = client.post(
        "/api/auth/signup",
        json={
            "email": email,
            "password": "correct horse",
            "bar_name": bar_name,
            "slug": slug,
        },
    )
    assert response.status_code == 201, response.text
    return client, response.json()


def _staff_client(db: LocalDatabase, admin: TestClient, role: str = "bartender") -> TestClient:
    created = admin.post("/api/admin/shift-codes", json={"role": role})
    assert created.status_code == 201, created.text
    staff = _client(db)
    login = staff.post("/api/staff/session", json={"code": created.json()["code"]})
    assert login.status_code == 200, login.text
    return staff


def _ascii_request(client: TestClient, method: str, path: str, body: dict):
    return client.request(
        method,
        path,
        content=json.dumps(body).encode("ascii"),
        headers={"Content-Type": "application/json"},
    )


def _create_category(client: TestClient, name: str = "Classics", sort_order: int = 0) -> dict:
    response = client.post(
        "/api/staff/menu/categories", json={"name": name, "sort_order": sort_order}
    )
    assert response.status_code == 201, response.text
    return response.json()["category"]


def _create_drink(client: TestClient, **overrides) -> dict:
    payload = {
        "name": "Negroni",
        "description": "Gin, Campari, sweet vermouth",
        "price_cents": 1200,
        "is_available": True,
        "sort_order": 0,
        **overrides,
    }
    response = client.post("/api/staff/menu/drinks", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["drink"]


def test_menu_categories_crud(client: TestClient, db: LocalDatabase) -> None:
    signup = client.post(
        "/api/auth/signup",
        json={
            "email": "host@example.com",
            "password": "correct horse",
            "bar_name": "My Bar",
            "slug": "my-bar",
        },
    )
    assert signup.status_code == 201
    bar_id = signup.json()["bar"]["id"]

    first = client.post("/api/staff/menu/categories", json={"name": "  Classics  "})
    assert first.status_code == 201
    category = first.json()["category"]
    assert set(category) == CATEGORY_KEYS
    assert UUID4_HEX.fullmatch(category["id"])
    assert category["name"] == "Classics"
    assert category["sort_order"] == 0

    second = client.post(
        "/api/staff/menu/categories", json={"name": "Beer & Wine", "sort_order": 1}
    )
    assert second.status_code == 201
    assert second.json()["category"]["sort_order"] == 1
    # Default sort_order 0 ties with Classics; case-insensitive name ordering breaks the tie.
    third = client.post("/api/staff/menu/categories", json={"name": "appetizers"})
    assert third.status_code == 201

    listing = client.get("/api/staff/menu/categories")
    assert listing.status_code == 200
    assert listing.json() == {
        "categories": [
            third.json()["category"],
            category,
            second.json()["category"],
        ]
    }

    row = asyncio.run(db.fetch_one("SELECT * FROM categories WHERE id = ?", (category["id"],)))
    assert row is not None
    assert row["bar_id"] == bar_id
    assert TIMESTAMP_Z.fullmatch(row["created_at"])
    assert TIMESTAMP_Z.fullmatch(row["updated_at"])

    patched = client.patch(
        f"/api/staff/menu/categories/{category['id']}", json={"name": " Signature "}
    )
    assert patched.status_code == 200
    assert patched.json()["category"]["name"] == "Signature"
    assert patched.json()["category"]["sort_order"] == 0

    reordered = client.patch(
        f"/api/staff/menu/categories/{category['id']}", json={"sort_order": 5}
    )
    assert reordered.status_code == 200
    assert reordered.json()["category"] == {
        "id": category["id"],
        "name": "Signature",
        "sort_order": 5,
    }

    empty = client.patch(f"/api/staff/menu/categories/{category['id']}", json={})
    assert empty.status_code == 422
    assert empty.json() == {"detail": "No fields to update"}
    unknown = client.patch(
        f"/api/staff/menu/categories/{category['id']}", json={"bogus": 1}
    )
    assert unknown.status_code == 422
    assert unknown.json() == {"detail": "No fields to update"}

    deleted = client.delete(f"/api/staff/menu/categories/{category['id']}")
    assert deleted.status_code == 204
    assert deleted.content == b""
    missing = client.delete(f"/api/staff/menu/categories/{category['id']}")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Category not found"}
    missing_patch = client.patch(
        f"/api/staff/menu/categories/{category['id']}", json={"name": "Nope"}
    )
    assert missing_patch.status_code == 404
    assert missing_patch.json() == {"detail": "Category not found"}

    remaining = client.get("/api/staff/menu/categories").json()["categories"]
    assert category["id"] not in {item["id"] for item in remaining}


def test_menu_drinks_crud_and_availability_toggle(
    client: TestClient, db: LocalDatabase
) -> None:
    signup = client.post(
        "/api/auth/signup",
        json={
            "email": "host@example.com",
            "password": "correct horse",
            "bar_name": "My Bar",
            "slug": "my-bar",
        },
    )
    assert signup.status_code == 201
    bar_id = signup.json()["bar"]["id"]
    category = _create_category(client, "Zero Proof")

    response = client.post(
        "/api/staff/menu/drinks",
        json={
            "name": "  Sparkling Water  ",
            "category_id": category["id"],
            "description": "  Lime, no alcohol  ",
            "price_cents": 0,
            "image_url": "https://example.com/water.png",
            "is_available": False,
            "sort_order": 2,
        },
    )
    assert response.status_code == 201
    drink = response.json()["drink"]
    assert set(drink) == DRINK_KEYS
    assert UUID4_HEX.fullmatch(drink["id"])
    assert drink == {
        "id": drink["id"],
        "category_id": category["id"],
        "name": "Sparkling Water",
        "description": "Lime, no alcohol",
        "price_cents": 0,
        "image_url": "https://example.com/water.png",
        "is_available": False,
        "sort_order": 2,
        "kind": "drink",
    }

    second = _create_drink(
        client, name="Negroni", category_id=category["id"], price_cents=1200, sort_order=0
    )
    third = _create_drink(
        client, name="Old Fashioned", category_id=category["id"], sort_order=2
    )

    row = asyncio.run(db.fetch_one("SELECT * FROM drinks WHERE id = ?", (drink["id"],)))
    assert row is not None
    assert row["bar_id"] == bar_id
    assert row["is_available"] == 0
    assert TIMESTAMP_Z.fullmatch(row["created_at"])
    assert TIMESTAMP_Z.fullmatch(row["updated_at"])

    listing = client.get("/api/staff/menu/drinks")
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()["drinks"]] == [
        second["id"],
        third["id"],
        drink["id"],
    ]

    patched = client.patch(
        f"/api/staff/menu/drinks/{drink['id']}",
        json={
            "name": "Soda Water",
            "description": "Bubbles",
            "price_cents": 250,
            "category_id": None,
            "image_url": None,
            "sort_order": 1,
        },
    )
    assert patched.status_code == 200
    assert patched.json()["drink"] == {
        "id": drink["id"],
        "category_id": None,
        "name": "Soda Water",
        "description": "Bubbles",
        "price_cents": 250,
        "image_url": None,
        "is_available": False,
        "sort_order": 1,
        "kind": "drink",
    }

    sold_out = client.patch(
        f"/api/staff/menu/drinks/{drink['id']}", json={"is_available": False}
    )
    assert sold_out.status_code == 200
    assert sold_out.json()["drink"]["is_available"] is False
    available = client.patch(
        f"/api/staff/menu/drinks/{drink['id']}", json={"is_available": True}
    )
    assert available.status_code == 200
    assert available.json()["drink"]["is_available"] is True

    empty = client.patch(f"/api/staff/menu/drinks/{drink['id']}", json={})
    assert empty.status_code == 422
    assert empty.json() == {"detail": "No fields to update"}
    unknown = client.patch(
        f"/api/staff/menu/drinks/{drink['id']}", json={"bogus": True}
    )
    assert unknown.status_code == 422
    assert unknown.json() == {"detail": "No fields to update"}

    deleted = client.delete(f"/api/staff/menu/drinks/{drink['id']}")
    assert deleted.status_code == 204
    assert deleted.content == b""
    missing = client.delete(f"/api/staff/menu/drinks/{drink['id']}")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Drink not found"}
    missing_patch = client.patch(
        f"/api/staff/menu/drinks/{drink['id']}", json={"name": "Nope"}
    )
    assert missing_patch.status_code == 404
    assert missing_patch.json() == {"detail": "Drink not found"}


def test_menu_item_kind_round_trip_and_edit(client: TestClient) -> None:
    assert (
        client.post(
            "/api/auth/signup",
            json={
                "email": "host@example.com",
                "password": "correct horse",
                "bar_name": "My Restaurant",
                "slug": "my-restaurant",
            },
        ).status_code
        == 201
    )
    category = _create_category(client, "Kitchen")

    created = client.post(
        "/api/staff/menu/drinks",
        json={
            "name": "Truffle Fries",
            "category_id": category["id"],
            "price_cents": 800,
            "kind": "food",
        },
    )
    assert created.status_code == 201, created.text
    food = created.json()["drink"]
    assert food["kind"] == "food"

    public = client.get("/api/bars/my-restaurant").json()
    assert public["drinks"][0]["kind"] == "food"

    defaulted = _create_drink(client, name="House Soda", category_id=category["id"])
    assert defaulted["kind"] == "drink"

    patched = client.patch(
        f"/api/staff/menu/drinks/{food['id']}", json={"kind": "drink"}
    )
    assert patched.status_code == 200
    assert patched.json()["drink"]["kind"] == "drink"
    assert client.get("/api/bars/my-restaurant").json()["drinks"][0]["kind"] == "drink"


def test_menu_changes_reflect_on_public_menu(client: TestClient) -> None:
    assert (
        client.post(
            "/api/auth/signup",
            json={
                "email": "host@example.com",
                "password": "correct horse",
                "bar_name": "My Bar",
                "slug": "my-bar",
            },
        ).status_code
        == 201
    )
    category = _create_category(client, "Classics")
    drink = _create_drink(client, name="Negroni", category_id=category["id"], price_cents=1200)

    menu = client.get("/api/bars/my-bar")
    assert menu.status_code == 200
    assert menu.json()["categories"] == [category]
    assert menu.json()["drinks"] == [drink]

    toggled = client.patch(
        f"/api/staff/menu/drinks/{drink['id']}", json={"is_available": False}
    )
    assert toggled.status_code == 200
    public_drink = client.get("/api/bars/my-bar").json()["drinks"][0]
    assert public_drink["is_available"] is False

    updated = client.patch(
        f"/api/staff/menu/drinks/{drink['id']}",
        json={"name": "Negroni Sbagliato", "price_cents": 1400},
    )
    assert updated.status_code == 200
    public_drink = client.get("/api/bars/my-bar").json()["drinks"][0]
    assert public_drink["name"] == "Negroni Sbagliato"
    assert public_drink["price_cents"] == 1400

    assert client.delete(f"/api/staff/menu/drinks/{drink['id']}").status_code == 204
    assert client.get("/api/bars/my-bar").json()["drinks"] == []


def test_menu_category_delete_unassigns_drinks(client: TestClient) -> None:
    assert (
        client.post(
            "/api/auth/signup",
            json={
                "email": "host@example.com",
                "password": "correct horse",
                "bar_name": "My Bar",
                "slug": "my-bar",
            },
        ).status_code
        == 201
    )
    category = _create_category(client, "Classics")
    drink = _create_drink(client, name="Negroni", category_id=category["id"])

    assert client.delete(f"/api/staff/menu/categories/{category['id']}").status_code == 204
    drinks = client.get("/api/staff/menu/drinks").json()["drinks"]
    assert drinks == [{**drink, "category_id": None}]
    public = client.get("/api/bars/my-bar").json()
    assert public["categories"] == []
    assert public["drinks"][0]["id"] == drink["id"]
    assert public["drinks"][0]["category_id"] is None


@pytest.mark.parametrize(
    ("body", "status", "detail"),
    [
        ({"name": ""}, 422, "Drink name must be 1-80 characters"),
        ({"name": "   "}, 422, "Drink name must be 1-80 characters"),
        ({"name": "x" * 81}, 422, "Drink name must be 1-80 characters"),
        ({"description": "x" * 501}, 422, "Description must be 0-500 characters"),
        ({"price_cents": -1}, 422, "price_cents must be an integer >= 0"),
        ({"price_cents": "100"}, 422, None),
        ({"price_cents": 1.5}, 422, None),
        ({"price_cents": True}, 422, None),
        ({"price_cents": None}, 422, None),
        ({"sort_order": "first"}, 422, None),
        ({"sort_order": 1.5}, 422, None),
        ({"sort_order": True}, 422, None),
        ({"is_available": 1}, 422, None),
        ({"is_available": "true"}, 422, None),
        ({"is_available": None}, 422, None),
        ({"image_url": "javascript:alert(1)"}, 422, IMG_MSG),
        ({"image_url": "data:image/png;base64,abc"}, 422, IMG_MSG),
        ({"image_url": "ftp://example.com/a.png"}, 422, IMG_MSG),
        ({"image_url": "http://"}, 422, IMG_MSG),
        ({"image_url": "https:///path"}, 422, IMG_MSG),
        ({"image_url": "/relative.png"}, 422, IMG_MSG),
        ({"category_id": "unknown-id"}, 422, "Category must belong to this bar"),
        ({"kind": "snack"}, 422, "kind must be food or drink"),
        ({"kind": None}, 422, None),
    ],
)
def test_menu_drink_validation(
    client: TestClient, body: dict, status: int, detail: str | None
) -> None:
    assert (
        client.post(
            "/api/auth/signup",
            json={
                "email": "host@example.com",
                "password": "correct horse",
                "bar_name": "My Bar",
                "slug": "my-bar",
            },
        ).status_code
        == 201
    )
    payload = {
        "name": "Negroni",
        "description": "Gin and Campari",
        "price_cents": 1200,
        "is_available": True,
        "sort_order": 0,
        **body,
    }
    response = client.post("/api/staff/menu/drinks", json=payload)
    assert response.status_code == status
    if detail is not None:
        assert response.json() == {"detail": detail}
    assert client.get("/api/staff/menu/drinks").json() == {"drinks": []}


def test_menu_drink_validation_unicode_and_normalization(client: TestClient) -> None:
    assert (
        client.post(
            "/api/auth/signup",
            json={
                "email": "host@example.com",
                "password": "correct horse",
                "bar_name": "My Bar",
                "slug": "my-bar",
            },
        ).status_code
        == 201
    )
    bad_name = _ascii_request(
        client,
        "POST",
        "/api/staff/menu/drinks",
        {"name": "\ud800", "price_cents": 100},
    )
    assert bad_name.status_code == 422
    assert bad_name.json() == {"detail": "Invalid UTF-8 string"}
    bad_description = _ascii_request(
        client,
        "POST",
        "/api/staff/menu/drinks",
        {"name": "Negroni", "description": "\ud800", "price_cents": 100},
    )
    assert bad_description.status_code == 422
    assert bad_description.json() == {"detail": "Invalid UTF-8 string"}
    bad_image = _ascii_request(
        client,
        "POST",
        "/api/staff/menu/drinks",
        {"name": "Negroni", "price_cents": 100, "image_url": "https://example.com/\ud800"},
    )
    assert bad_image.status_code == 422
    assert bad_image.json() == {"detail": "Invalid UTF-8 string"}

    blank = client.post(
        "/api/staff/menu/drinks",
        json={
            "name": "Free Water",
            "category_id": "   ",
            "price_cents": 0,
            "image_url": "   ",
        },
    )
    assert blank.status_code == 201
    assert blank.json()["drink"]["category_id"] is None
    assert blank.json()["drink"]["image_url"] is None
    assert blank.json()["drink"]["price_cents"] == 0
    assert blank.json()["drink"]["description"] == ""
    assert blank.json()["drink"]["is_available"] is True
    assert blank.json()["drink"]["sort_order"] == 0

    with_url = client.post(
        "/api/staff/menu/drinks",
        json={
            "name": "Spritz",
            "price_cents": 950,
            "image_url": "  http://example.com/spritz.jpg  ",
        },
    )
    assert with_url.status_code == 201
    assert with_url.json()["drink"]["image_url"] == "http://example.com/spritz.jpg"


def test_menu_drink_patch_validation(client: TestClient) -> None:
    assert (
        client.post(
            "/api/auth/signup",
            json={
                "email": "host@example.com",
                "password": "correct horse",
                "bar_name": "My Bar",
                "slug": "my-bar",
            },
        ).status_code
        == 201
    )
    category = _create_category(client, "Classics")
    drink = _create_drink(
        client,
        name="Negroni",
        category_id=category["id"],
        image_url="https://example.com/negroni.png",
    )
    path = f"/api/staff/menu/drinks/{drink['id']}"

    for body in (
        {"name": None},
        {"description": None},
        {"price_cents": None},
        {"is_available": None},
        {"sort_order": None},
        {"kind": None},
    ):
        response = client.patch(path, json=body)
        assert response.status_code == 422, body
        assert isinstance(response.json()["detail"], str)
    for body in (
        {"name": "x" * 81},
        {"description": "x" * 501},
        {"price_cents": -5},
        {"sort_order": "abc"},
        {"is_available": 0},
        {"image_url": "javascript:alert(1)"},
        {"category_id": "missing"},
        {"kind": "snack"},
    ):
        response = client.patch(path, json=body)
        assert response.status_code == 422, body
    assert client.get("/api/staff/menu/drinks").json()["drinks"] == [drink]

    cleared = client.patch(path, json={"category_id": None, "image_url": None})
    assert cleared.status_code == 200
    assert cleared.json()["drink"]["category_id"] is None
    assert cleared.json()["drink"]["image_url"] is None


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        ({"name": ""}, "Category name must be 1-80 characters"),
        ({"name": "   "}, "Category name must be 1-80 characters"),
        ({"name": "x" * 81}, "Category name must be 1-80 characters"),
        ({"name": None}, None),
        ({"sort_order": None}, None),
    ],
)
def test_menu_category_validation(
    client: TestClient, body: dict, detail: str | None
) -> None:
    assert (
        client.post(
            "/api/auth/signup",
            json={
                "email": "host@example.com",
                "password": "correct horse",
                "bar_name": "My Bar",
                "slug": "my-bar",
            },
        ).status_code
        == 201
    )
    response = client.post("/api/staff/menu/categories", json=body)
    assert response.status_code == 422
    if detail is not None:
        assert response.json() == {"detail": detail}
    assert client.get("/api/staff/menu/categories").json() == {"categories": []}

    for bad_order in ("first", 1.5, True):
        response = client.post(
            "/api/staff/menu/categories", json={"name": "Classics", "sort_order": bad_order}
        )
        assert response.status_code == 422
    assert client.get("/api/staff/menu/categories").json() == {"categories": []}

    category = _create_category(client, "Classics")
    for patch_body in (
        {"name": ""},
        {"name": None},
        {"sort_order": None},
        {"sort_order": "abc"},
        {},
        {"unknown": "value"},
    ):
        response = client.patch(
            f"/api/staff/menu/categories/{category['id']}", json=patch_body
        )
        assert response.status_code == 422, patch_body
    assert client.get("/api/staff/menu/categories").json() == {"categories": [category]}


def test_menu_requires_session_and_accepts_all_staff_roles(db: LocalDatabase) -> None:
    anonymous = _client(db)
    requests = [
        ("get", "/api/staff/menu/categories", None),
        ("post", "/api/staff/menu/categories", {"name": "Classics"}),
        ("patch", "/api/staff/menu/categories/abc", {"name": "Classics"}),
        ("delete", "/api/staff/menu/categories/abc", None),
        ("get", "/api/staff/menu/drinks", None),
        ("post", "/api/staff/menu/drinks", {"name": "Negroni", "price_cents": 1200}),
        ("patch", "/api/staff/menu/drinks/abc", {"name": "Negroni"}),
        ("delete", "/api/staff/menu/drinks/abc", None),
    ]
    for method, path, body in requests:
        kwargs = {"json": body} if body is not None else {}
        response = getattr(anonymous, method)(path, **kwargs)
        assert response.status_code == 401, (method, path)
        assert response.json() == {"detail": "Not authenticated"}

    tampered = {"Cookie": "homebar_staff=tampered.token"}
    assert anonymous.get("/api/staff/menu/categories", headers=tampered).status_code == 401
    assert anonymous.get("/api/staff/menu/drinks", headers=tampered).status_code == 401

    admin, _ = _signup(db)
    bartender = _staff_client(db, admin, "bartender")
    server = _staff_client(db, admin, "server")

    for index, session in enumerate((admin, bartender, server)):
        categories = session.get("/api/staff/menu/categories")
        assert categories.status_code == 200, index
        drinks = session.get("/api/staff/menu/drinks")
        assert drinks.status_code == 200, index
        created_category = session.post(
            "/api/staff/menu/categories", json={"name": f"Category {index}"}
        )
        assert created_category.status_code == 201, index
        created_drink = session.post(
            "/api/staff/menu/drinks",
            json={"name": f"Drink {index}", "price_cents": 500},
        )
        assert created_drink.status_code == 201, index


def test_menu_is_scoped_to_session_bar(db: LocalDatabase) -> None:
    admin_a, signup_a = _signup(
        db, email="a@example.com", slug="bar-a", bar_name="Bar A"
    )
    admin_b, signup_b = _signup(
        db, email="b@example.com", slug="bar-b", bar_name="Bar B"
    )
    assert signup_a["bar"]["id"] != signup_b["bar"]["id"]

    category_a = _create_category(admin_a, "A Classics")
    category_b = _create_category(admin_b, "B Classics")
    drink_a = _create_drink(admin_a, name="A Negroni", category_id=category_a["id"])
    drink_b = _create_drink(admin_b, name="B Negroni", category_id=category_b["id"])

    assert admin_a.get("/api/staff/menu/categories").json() == {"categories": [category_a]}
    assert admin_b.get("/api/staff/menu/categories").json() == {"categories": [category_b]}
    assert admin_a.get("/api/staff/menu/drinks").json() == {"drinks": [drink_a]}
    assert admin_b.get("/api/staff/menu/drinks").json() == {"drinks": [drink_b]}

    assert (
        admin_a.patch(
            f"/api/staff/menu/categories/{category_b['id']}", json={"name": "Hacked"}
        ).status_code
        == 404
    )
    assert admin_a.delete(f"/api/staff/menu/categories/{category_b['id']}").status_code == 404
    assert (
        admin_a.patch(
            f"/api/staff/menu/drinks/{drink_b['id']}", json={"is_available": False}
        ).status_code
        == 404
    )
    assert admin_a.delete(f"/api/staff/menu/drinks/{drink_b['id']}").status_code == 404
    assert admin_b.get("/api/staff/menu/categories").json() == {"categories": [category_b]}
    assert admin_b.get("/api/staff/menu/drinks").json() == {"drinks": [drink_b]}

    cross_create = admin_a.post(
        "/api/staff/menu/drinks",
        json={"name": "Cross", "price_cents": 100, "category_id": category_b["id"]},
    )
    assert cross_create.status_code == 422
    assert cross_create.json() == {"detail": "Category must belong to this bar"}
    cross_update = admin_a.patch(
        f"/api/staff/menu/drinks/{drink_a['id']}",
        json={"category_id": category_b["id"]},
    )
    assert cross_update.status_code == 422
    assert cross_update.json() == {"detail": "Category must belong to this bar"}
    assert admin_a.get("/api/staff/menu/drinks").json() == {"drinks": [drink_a]}

    # Public menus stay isolated too.
    assert admin_a.get("/api/bars/bar-a").json()["drinks"] == [drink_a]
    assert admin_b.get("/api/bars/bar-b").json()["drinks"] == [drink_b]
    assert admin_a.get("/api/bars/bar-b").json()["drinks"] == [drink_b]

    # Staff of bar A are scoped to bar A as well.
    staff_a = _staff_client(db, admin_a, "bartender")
    assert staff_a.get("/api/staff/menu/categories").json() == {"categories": [category_a]}
    assert staff_a.delete(f"/api/staff/menu/drinks/{drink_b['id']}").status_code == 404
