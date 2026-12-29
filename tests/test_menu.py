from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from local_db import LocalDatabase

NOW = "2026-12-21T00:00:00Z"


def _insert_bar(
    db: LocalDatabase,
    bar_id: str,
    slug: str,
    *,
    name: str = "My Bar",
    tagline: str = "Cocktails at home",
    currency: str = "USD",
    payments_enabled: int = 0,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, name, tagline, currency, payments_enabled, NOW, NOW),
        )
    )


def _insert_category(
    db: LocalDatabase, category_id: str, bar_id: str, name: str, sort_order: int = 0
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO categories (id, bar_id, name, sort_order, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (category_id, bar_id, name, sort_order, NOW, NOW),
        )
    )


def _insert_drink(
    db: LocalDatabase,
    drink_id: str,
    bar_id: str,
    name: str,
    *,
    category_id: str | None = None,
    description: str = "",
    price_cents: int = 0,
    image_url: str | None = None,
    is_available: int = 1,
    sort_order: int = 0,
    kind: str | None = None,
) -> None:
    if kind is None:
        sql = (
            "INSERT INTO drinks (id, bar_id, category_id, name, description, price_cents, "
            "image_url, is_available, sort_order, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        params: tuple[object, ...] = (
            drink_id, bar_id, category_id, name, description, price_cents, image_url,
            is_available, sort_order, NOW, NOW,
        )
    else:
        sql = (
            "INSERT INTO drinks (id, bar_id, category_id, name, description, price_cents, "
            "image_url, is_available, sort_order, kind, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        params = (
            drink_id, bar_id, category_id, name, description, price_cents, image_url,
            is_available, sort_order, kind, NOW, NOW,
        )
    asyncio.run(db.execute(sql, params))


def test_public_menu_returns_bar_categories_and_drinks(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_category(db, "cat-1", "bar-1", "Classics", 0)
    _insert_drink(
        db,
        "drink-1",
        "bar-1",
        "Negroni",
        category_id="cat-1",
        description="Gin, Campari, vermouth",
        price_cents=700,
        sort_order=0,
    )

    response = client.get("/api/bars/my-bar")

    assert response.status_code == 200
    assert response.json() == {
        "bar": {
            "slug": "my-bar",
            "name": "My Bar",
            "tagline": "Cocktails at home",
            "currency": "USD",
            "payments_enabled": False,
            "price_exponent_mode": "legacy_100",
        },
        "categories": [{"id": "cat-1", "name": "Classics", "sort_order": 0}],
        "drinks": [
            {
                "id": "drink-1",
                "category_id": "cat-1",
                "name": "Negroni",
                "description": "Gin, Campari, vermouth",
                "price_cents": 700,
                "image_url": None,
                "is_available": True,
                "sort_order": 0,
                "kind": "drink",
            }
        ],
    }


def test_public_menu_sorts_categories_by_sort_order_then_name_then_id(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_category(db, "cat-b2", "bar-1", "beer", 1)
    _insert_category(db, "cat-z", "bar-1", "Zeros", 0)
    _insert_category(db, "cat-b1", "bar-1", "Beer", 1)
    _insert_category(db, "cat-a", "bar-1", "Alcohol", 1)

    response = client.get("/api/bars/my-bar")

    assert response.status_code == 200
    assert [c["id"] for c in response.json()["categories"]] == [
        "cat-z",
        "cat-a",
        "cat-b1",
        "cat-b2",
    ]


def test_public_menu_sorts_drinks_by_sort_order_then_name_then_id(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "d-b2", "bar-1", "lager", sort_order=1)
    _insert_drink(db, "d-z", "bar-1", "Zinfandel", sort_order=0)
    _insert_drink(db, "d-b1", "bar-1", "Lager", sort_order=1)
    _insert_drink(db, "d-a", "bar-1", "Ale", sort_order=1)

    response = client.get("/api/bars/my-bar")

    assert response.status_code == 200
    assert [d["id"] for d in response.json()["drinks"]] == [
        "d-z",
        "d-a",
        "d-b1",
        "d-b2",
    ]


def test_public_menu_unknown_slug_returns_404(client: TestClient, db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "my-bar")

    response = client.get("/api/bars/does-not-exist")
    assert response.status_code == 404
    assert response.json() == {"detail": "Bar not found"}


def test_public_menu_lookup_is_case_insensitive(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_category(db, "cat-1", "bar-1", "Classics", 0)
    _insert_drink(db, "drink-1", "bar-1", "Negroni", category_id="cat-1", price_cents=700)

    expected = client.get("/api/bars/my-bar")
    assert expected.status_code == 200

    for slug in ("MY-BAR", "My-Bar"):
        response = client.get(f"/api/bars/{slug}")
        assert response.status_code == 200
        body = response.json()
        assert body["bar"]["slug"] == "my-bar"
        assert body == expected.json()


def test_public_menu_includes_unavailable_and_zero_price_drinks(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(
        db,
        "d-soldout",
        "bar-1",
        "House Lager",
        price_cents=600,
        is_available=0,
    )
    _insert_drink(
        db,
        "d-free",
        "bar-1",
        "Sparkling Water",
        price_cents=0,
        image_url=None,
        category_id=None,
    )

    response = client.get("/api/bars/my-bar")

    assert response.status_code == 200
    drinks = {d["id"]: d for d in response.json()["drinks"]}
    assert drinks["d-soldout"]["is_available"] is False
    assert drinks["d-soldout"]["price_cents"] == 600
    assert drinks["d-free"]["price_cents"] == 0
    assert drinks["d-free"]["category_id"] is None
    assert drinks["d-free"]["image_url"] is None


def test_public_menu_is_scoped_to_bar_and_exposes_no_private_fields(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(
        db,
        "bar-1",
        "my-bar",
        name="My Bar",
        payments_enabled=1,
    )
    _insert_bar(db, "bar-2", "other-bar", name="Other Bar")
    asyncio.run(
        db.execute(
            "INSERT INTO users (id, bar_id, email, password_hash, role, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("user-1", "bar-1", "admin@example.com", "secret-hash", "admin", NOW),
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO shift_codes (id, bar_id, code_hash, label, role, created_by, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("shift-1", "bar-1", "shift-hash", "Friday", "bartender", "user-1", NOW),
        )
    )
    _insert_category(db, "cat-1", "bar-1", "Classics")
    _insert_category(db, "cat-other", "bar-2", "Other Classics")
    _insert_drink(db, "d-1", "bar-1", "Negroni", category_id="cat-1", price_cents=700)
    _insert_drink(db, "d-other", "bar-2", "Other Drink", category_id="cat-other", price_cents=500)

    response = client.get("/api/bars/my-bar")

    assert response.status_code == 200
    body = response.json()
    assert body["bar"]["payments_enabled"] is True
    assert set(body["bar"]) == {
        "slug", "name", "tagline", "currency", "payments_enabled", "price_exponent_mode"
    }
    assert [c["id"] for c in body["categories"]] == ["cat-1"]
    assert [d["id"] for d in body["drinks"]] == ["d-1"]
    assert "Other Bar" not in response.text
    assert "Other Drink" not in response.text
    assert "admin@example.com" not in response.text
    assert "secret-hash" not in response.text
    assert "shift-hash" not in response.text


def test_public_menu_includes_persisted_price_exponent_mode(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'minor_units' "
            "WHERE id = 'bar-1'"
        )
    )

    body = client.get("/api/bars/my-bar").json()

    assert body["bar"]["price_exponent_mode"] == "minor_units"


def test_public_menu_exposes_item_kind_and_defaults_legacy_rows_to_drink(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_category(db, "cat-1", "bar-1", "Menu", 0)
    _insert_drink(db, "d-legacy", "bar-1", "Negroni", category_id="cat-1")
    _insert_drink(
        db, "d-food", "bar-1", "Truffle Fries", category_id="cat-1", kind="food"
    )

    response = client.get("/api/bars/my-bar")

    assert response.status_code == 200
    kinds = {d["id"]: d["kind"] for d in response.json()["drinks"]}
    assert kinds == {"d-legacy": "drink", "d-food": "food"}
