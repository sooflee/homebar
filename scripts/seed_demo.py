"""Seed a deterministic demo bar into a local SQLite database.

Used by Playwright e2e tests and screenshot runs (scripts/e2e-backend.sh) so the UI always
has predictable content. This is local tooling only: Cloudflare Workers use D1 and never
run this script.

Usage:
    PYTHONPATH=src uv run python scripts/seed_demo.py --db /tmp/homebar-e2e.db
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from auth import hash_shift_code
from local_db import LocalDatabase

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
NOW = "2026-12-21T00:00:00Z"

DEMO_SLUG = "demo-bar"
DEMO_BAR_ID = "demo-bar"
DEMO_SHIFT_CODE = "DEMO-2345-6789"
DEMO_REVOKED_CODE = "REVOKED-2345"
DEMO_GUEST_TOKEN = "demo-guest-token"

# (id, guest_token, guest_name, status, payment_status, total_cents, note, created_at, updated_at)
ORDERS = [
    (
        "order-preparing",
        DEMO_GUEST_TOKEN,
        "Alex",
        "preparing",
        "not_required",
        2300,
        "No ice please",
        "2026-12-21T00:10:00Z",
        "2026-12-21T00:14:00Z",
    ),
    (
        "order-served",
        DEMO_GUEST_TOKEN,
        "Alex",
        "served",
        "not_required",
        0,
        "",
        "2026-12-20T23:40:00Z",
        "2026-12-21T00:05:00Z",
    ),
    (
        "order-other-guest",
        "other-guest-token",
        "Sam",
        "pending",
        "not_required",
        900,
        "",
        "2026-12-21T00:15:00Z",
        "2026-12-21T00:15:00Z",
    ),
]

# (id, order_id, drink_id, drink_name, unit_price_cents, quantity, note)
ORDER_ITEMS = [
    (
        "item-preparing-negroni",
        "order-preparing",
        "drink-negroni",
        "Negroni",
        1200,
        1,
        "extra orange",
    ),
    (
        "item-preparing-margarita",
        "order-preparing",
        "drink-margarita",
        "Margarita",
        1100,
        1,
        "",
    ),
    ("item-served-water", "order-served", "drink-sparkling-water", "Sparkling Water", 0, 2, ""),
    ("item-other-wine", "order-other-guest", "drink-red-wine", "Red Wine", 900, 1, ""),
]

# (id, order_id, status, actor_role, created_at)
ORDER_EVENTS = [
    ("event-preparing-pending", "order-preparing", "pending", "guest", "2026-12-21T00:10:00Z"),
    ("event-preparing-accepted", "order-preparing", "accepted", "staff", "2026-12-21T00:12:00Z"),
    (
        "event-preparing-preparing",
        "order-preparing",
        "preparing",
        "staff",
        "2026-12-21T00:14:00Z",
    ),
    ("event-served-pending", "order-served", "pending", "guest", "2026-12-20T23:40:00Z"),
    ("event-served-accepted", "order-served", "accepted", "staff", "2026-12-20T23:45:00Z"),
    ("event-served-preparing", "order-served", "preparing", "staff", "2026-12-20T23:50:00Z"),
    ("event-served-ready", "order-served", "ready", "staff", "2026-12-20T23:55:00Z"),
    ("event-served-served", "order-served", "served", "staff", "2026-12-21T00:05:00Z"),
    ("event-other-pending", "order-other-guest", "pending", "guest", "2026-12-21T00:15:00Z"),
]

CATEGORIES = [
    ("cat-classics", "Classics", 0),
    ("cat-beer-wine", "Beer & Wine", 1),
    ("cat-zero-proof", "Zero Proof", 2),
]

# (id, category_id, name, description, price_cents, is_available, sort_order)
DRINKS = [
    ("drink-negroni", "cat-classics", "Negroni", "Gin, Campari, sweet vermouth", 1200, 1, 0),
    ("drink-margarita", "cat-classics", "Margarita", "Tequila, lime, orange liqueur", 1100, 1, 1),
    ("drink-old-fashioned", "cat-classics", "Old Fashioned", "Bourbon, bitters, sugar", 1300, 1, 2),
    ("drink-house-lager", "cat-beer-wine", "House Lager", "Crisp local lager", 600, 0, 0),
    ("drink-red-wine", "cat-beer-wine", "Red Wine", "Medium-bodied house red", 900, 1, 1),
    (
        "drink-sparkling-water",
        "cat-zero-proof",
        "Sparkling Water",
        "Lime, no alcohol",
        0,
        1,
        0,
    ),
]


async def seed(db: LocalDatabase) -> None:
    # Idempotent: remove any previous demo bar (cascades to categories/drinks/orders).
    await db.execute("DELETE FROM bars WHERE slug = ?", (DEMO_SLUG,))
    statements: list[tuple[str, tuple[object, ...]]] = [
        (
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                DEMO_BAR_ID,
                DEMO_SLUG,
                "The Home Bar",
                "Cocktails, cold beer, good company",
                "USD",
                0,
                NOW,
                NOW,
            ),
        )
    ]
    for category_id, name, sort_order in CATEGORIES:
        statements.append(
            (
                "INSERT INTO categories (id, bar_id, name, sort_order, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (category_id, DEMO_BAR_ID, name, sort_order, NOW, NOW),
            )
        )
    for drink_id, category_id, name, description, price_cents, available, sort_order in DRINKS:
        statements.append(
            (
                "INSERT INTO drinks (id, bar_id, category_id, name, description, price_cents, "
                "image_url, is_available, sort_order, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    drink_id,
                    DEMO_BAR_ID,
                    category_id,
                    name,
                    description,
                    price_cents,
                    None,
                    available,
                    sort_order,
                    NOW,
                    NOW,
                ),
            )
        )
    for (
        order_id,
        guest_token,
        guest_name,
        status,
        payment_status,
        total_cents,
        note,
        created_at,
        updated_at,
    ) in ORDERS:
        statements.append(
            (
                "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
                "payment_status, total_cents, note, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    order_id,
                    DEMO_BAR_ID,
                    guest_token,
                    guest_name,
                    status,
                    payment_status,
                    total_cents,
                    note,
                    created_at,
                    updated_at,
                ),
            )
        )
    for item_id, order_id, drink_id, drink_name, unit_price_cents, quantity, note in ORDER_ITEMS:
        statements.append(
            (
                "INSERT INTO order_items (id, order_id, drink_id, drink_name, "
                "unit_price_cents, quantity, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (item_id, order_id, drink_id, drink_name, unit_price_cents, quantity, note),
            )
        )
    for event_id, order_id, status, actor_role, created_at in ORDER_EVENTS:
        statements.append(
            (
                "INSERT INTO order_events (id, order_id, status, actor_role, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (event_id, order_id, status, actor_role, created_at),
            )
        )
    statements.append(
        (
            "INSERT INTO shift_codes (id, bar_id, code_hash, label, role, created_by, "
            "created_at, expires_at, revoked_at) "
            "VALUES (?, ?, ?, ?, ?, NULL, ?, NULL, NULL)",
            (
                "shift-demo-bartender",
                DEMO_BAR_ID,
                hash_shift_code(DEMO_SHIFT_CODE),
                "Demo bartender",
                "bartender",
                NOW,
            ),
        )
    )
    statements.append(
        (
            "INSERT INTO shift_codes (id, bar_id, code_hash, label, role, created_by, "
            "created_at, expires_at, revoked_at) "
            "VALUES (?, ?, ?, ?, ?, NULL, ?, NULL, ?)",
            (
                "shift-demo-revoked",
                DEMO_BAR_ID,
                hash_shift_code(DEMO_REVOKED_CODE),
                "Revoked server",
                "server",
                NOW,
                NOW,
            ),
        )
    )
    await db.execute_many(statements)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="/tmp/homebar-e2e.db", help="Path to the SQLite file")
    args = parser.parse_args()

    db = LocalDatabase(args.db, MIGRATIONS_DIR)
    try:
        asyncio.run(seed(db))
    finally:
        db.close()
    print(
        f"Seeded demo bar '{DEMO_SLUG}' with {len(CATEGORIES)} categories and {len(DRINKS)} drinks"
    )


if __name__ == "__main__":
    main()
