"""Public read-only bar menu queries.

Worker-safe: uses only the ``Database`` protocol, never a native database module.
"""

from __future__ import annotations

from typing import Any

from db import Database

ORDER_BY = "ORDER BY sort_order ASC, name COLLATE NOCASE ASC, id ASC"


async def fetch_bar_by_slug(db: Database, slug: str) -> dict[str, Any] | None:
    """Return the bar row for ``slug`` (case-insensitive), or ``None`` if no bar."""
    return await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled "
        "FROM bars WHERE slug = ? COLLATE NOCASE",
        (slug,),
    )


async def fetch_public_menu(db: Database, slug: str) -> dict[str, Any] | None:
    """Return the public menu for ``slug`` (case-insensitive), or ``None`` if no bar."""
    bar = await fetch_bar_by_slug(db, slug)
    if bar is None:
        return None

    categories = await db.fetch_all(
        f"SELECT id, name, sort_order FROM categories WHERE bar_id = ? {ORDER_BY}",
        (bar["id"],),
    )
    drinks = await db.fetch_all(
        "SELECT id, category_id, name, description, price_cents, image_url, is_available, "
        f"sort_order FROM drinks WHERE bar_id = ? {ORDER_BY}",
        (bar["id"],),
    )

    return {
        "bar": {
            "slug": bar["slug"],
            "name": bar["name"],
            "tagline": bar["tagline"],
            "currency": bar["currency"],
            "payments_enabled": bool(bar["payments_enabled"]),
        },
        "categories": [
            {"id": row["id"], "name": row["name"], "sort_order": row["sort_order"]}
            for row in categories
        ],
        "drinks": [
            {
                "id": row["id"],
                "category_id": row["category_id"],
                "name": row["name"],
                "description": row["description"],
                "price_cents": row["price_cents"],
                "image_url": row["image_url"],
                "is_available": bool(row["is_available"]),
                "sort_order": row["sort_order"],
            }
            for row in drinks
        ],
    }
