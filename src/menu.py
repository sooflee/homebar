"""Bar menu queries and validation helpers shared by public and staff routes.

Worker-safe: uses only the ``Database`` protocol, never a native database module.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from db import Database

ORDER_BY = "ORDER BY sort_order ASC, name COLLATE NOCASE ASC, id ASC"

CATEGORY_NAME_MAX = 80
DRINK_NAME_MAX = 80
DESCRIPTION_MAX = 500
IMAGE_URL_MAX = 2048
ITEM_KINDS = ("drink", "food")


def category_json(row: dict[str, Any]) -> dict[str, Any]:
    """Serialize a ``categories`` row to the menu API shape."""
    return {"id": row["id"], "name": row["name"], "sort_order": row["sort_order"]}


def item_kind(value: Any) -> str:
    """Return a known menu item kind, defaulting legacy/missing values to ``drink``."""
    return "food" if value == "food" else "drink"


def drink_json(row: dict[str, Any]) -> dict[str, Any]:
    """Serialize a ``drinks`` row to the menu API shape."""
    return {
        "id": row["id"],
        "category_id": row["category_id"],
        "name": row["name"],
        "description": row["description"],
        "price_cents": row["price_cents"],
        "image_url": row["image_url"],
        "is_available": bool(row["is_available"]),
        "sort_order": row["sort_order"],
        "kind": item_kind(row.get("kind")),
    }


def is_valid_image_url(value: str) -> bool:
    """Return whether ``value`` is a usable http(s) image URL with a host."""
    if not isinstance(value, str):
        return False
    url = value.strip()
    if not url or len(url) > IMAGE_URL_MAX:
        return False
    try:
        url.encode("utf-8")
    except UnicodeEncodeError:
        return False
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
    except ValueError:
        return False
    return parts.scheme in {"http", "https"} and bool(parts.netloc) and bool(hostname)


BAR_COLUMNS = (
    "id, slug, name, tagline, currency, payments_enabled, price_exponent_mode"
)


async def fetch_bar_by_slug(db: Database, slug: str) -> dict[str, Any] | None:
    """Return the bar row for ``slug`` (case-insensitive), or ``None`` if no bar."""
    return await db.fetch_one(
        f"SELECT {BAR_COLUMNS} FROM bars WHERE slug = ? COLLATE NOCASE",
        (slug,),
    )


async def fetch_bar_by_id(db: Database, bar_id: str) -> dict[str, Any] | None:
    """Return the bar row for ``bar_id``, or ``None`` if no bar."""
    return await db.fetch_one(f"SELECT {BAR_COLUMNS} FROM bars WHERE id = ?", (bar_id,))


async def fetch_table_by_qr_token(
    db: Database, qr_token: str
) -> dict[str, Any] | None:
    """Return the dining table row for ``qr_token``, or ``None`` if unknown."""
    return await db.fetch_one(
        "SELECT id, bar_id, label, qr_token, is_active, session_epoch "
        "FROM tables WHERE qr_token = ?",
        (qr_token,),
    )


async def fetch_categories(db: Database, bar_id: str) -> list[dict[str, Any]]:
    return await db.fetch_all(
        f"SELECT id, name, sort_order FROM categories WHERE bar_id = ? {ORDER_BY}",
        (bar_id,),
    )


async def fetch_drinks(db: Database, bar_id: str) -> list[dict[str, Any]]:
    return await db.fetch_all(
        "SELECT id, category_id, name, description, price_cents, image_url, is_available, "
        f"sort_order, kind FROM drinks WHERE bar_id = ? {ORDER_BY}",
        (bar_id,),
    )


async def fetch_category(
    db: Database, bar_id: str, category_id: str
) -> dict[str, Any] | None:
    return await db.fetch_one(
        "SELECT id, name, sort_order FROM categories WHERE id = ? AND bar_id = ?",
        (category_id, bar_id),
    )


async def fetch_drink(db: Database, bar_id: str, drink_id: str) -> dict[str, Any] | None:
    return await db.fetch_one(
        "SELECT id, category_id, name, description, price_cents, image_url, is_available, "
        "sort_order, kind FROM drinks WHERE id = ? AND bar_id = ?",
        (drink_id, bar_id),
    )


async def fetch_public_menu_for_bar(
    db: Database, bar: dict[str, Any]
) -> dict[str, Any]:
    """Return the public menu payload for an already-resolved bar row."""
    categories = await fetch_categories(db, bar["id"])
    drinks = await fetch_drinks(db, bar["id"])

    return {
        "bar": {
            "slug": bar["slug"],
            "name": bar["name"],
            "tagline": bar["tagline"],
            "currency": bar["currency"],
            "payments_enabled": bool(bar["payments_enabled"]),
            "price_exponent_mode": bar.get("price_exponent_mode") or "legacy_100",
        },
        "categories": [category_json(row) for row in categories],
        "drinks": [drink_json(row) for row in drinks],
    }


async def fetch_public_menu(db: Database, slug: str) -> dict[str, Any] | None:
    """Return the public menu for ``slug`` (case-insensitive), or ``None`` if no bar."""
    bar = await fetch_bar_by_slug(db, slug)
    if bar is None:
        return None
    return await fetch_public_menu_for_bar(db, bar)
