"""Seed a deterministic demo bar into a local SQLite database (or emit SQL for D1).

Used by Playwright e2e/persona tests and screenshot runs (scripts/e2e-backend.sh) so the UI
always has predictable content, and by scripts/seed_demo_d1.sh to seed the production D1
database with a safe demo bar for live smoke tests.

The local demo bar also has an admin host account for local/e2e sign-in:
``demo@example.com`` / ``demo-password``. This local-only fixture is seeded by
``seed()`` and is never emitted by ``--emit-sql`` (which seeds the production D1 demo bar).

Usage:
    PYTHONPATH=src uv run python scripts/seed_demo.py --db /tmp/homebar-e2e.db
    PYTHONPATH=src uv run python scripts/seed_demo.py --emit-sql > /tmp/seed.sql
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

from auth import hash_password, hash_shift_code
from local_db import LocalDatabase

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
NOW = "2026-12-21T00:00:00Z"


def _seed_time(now: datetime | None) -> datetime:
    if now is None:
        seed_time = datetime.now(UTC)
    elif now.tzinfo is None:
        seed_time = now.replace(tzinfo=UTC)
    else:
        seed_time = now.astimezone(UTC)
    return seed_time.replace(microsecond=0)


def _at(seed_time: datetime, minutes: int) -> str:
    return (seed_time + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

DEMO_SLUG = "demo-bar"
DEMO_BAR_ID = "demo-bar"
DEMO_ADMIN_ID = "user-demo-admin"
DEMO_ADMIN_EMAIL = "demo@example.com"
DEMO_ADMIN_PASSWORD = "demo-password"
DEMO_SHIFT_CODE = "DEMO-2345-6789"
DEMO_REVOKED_CODE = "REVOKED-2345"
DEMO_GUEST_TOKEN = "demo-guest-token"
DEMO_TABLE_ID = "table-demo-4"
DEMO_TABLE_LABEL = "4"
DEMO_TABLE_TOKEN = "demo-table-token"
DEMO_INACTIVE_TABLE_ID = "table-demo-12"
DEMO_INACTIVE_TABLE_LABEL = "12"
DEMO_INACTIVE_TABLE_TOKEN = "demo-table-inactive-token"

HISTORY_SLUG = "history-bar"
HISTORY_BAR_ID = "history-bar"
HISTORY_GUEST_TOKEN = "history-guest-token"
HISTORY_ADMIN_EMAIL = "history-host@example.com"
HISTORY_ADMIN_PASSWORD = "history-password-123"

# (id, guest_token, guest_name, status, payment_status, total_cents, note,
#  created_minutes, updated_minutes) relative to the seed time T.
ORDERS = [
    (
        "order-preparing",
        DEMO_GUEST_TOKEN,
        "Alex",
        "preparing",
        "not_required",
        2300,
        "No ice please",
        -7,
        -4,
    ),
    (
        "order-served",
        DEMO_GUEST_TOKEN,
        "Alex",
        "served",
        "not_required",
        0,
        "",
        -37,
        -12,
    ),
    (
        "order-other-guest",
        "other-guest-token",
        "Sam",
        "pending",
        "not_required",
        900,
        "",
        -2,
        -2,
    ),
    (
        "order-mixed",
        DEMO_GUEST_TOKEN,
        "Alex",
        "served",
        "not_required",
        3200,
        "",
        -87,
        -72,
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
    (
        "item-mixed-old-fashioned",
        "order-mixed",
        "drink-old-fashioned",
        "Old Fashioned",
        1300,
        2,
        "",
    ),
    ("item-mixed-lager", "order-mixed", "drink-house-lager", "House Lager", 600, 1, ""),
]

# (id, order_id, status, actor_role, created_minutes) relative to the seed time T.
ORDER_EVENTS = [
    ("event-preparing-pending", "order-preparing", "pending", "guest", -7),
    ("event-preparing-accepted", "order-preparing", "accepted", "staff", -5),
    (
        "event-preparing-preparing",
        "order-preparing",
        "preparing",
        "staff",
        -4,
    ),
    ("event-served-pending", "order-served", "pending", "guest", -37),
    ("event-served-accepted", "order-served", "accepted", "staff", -32),
    ("event-served-preparing", "order-served", "preparing", "staff", -27),
    ("event-served-ready", "order-served", "ready", "staff", -22),
    ("event-served-served", "order-served", "served", "staff", -12),
    ("event-other-pending", "order-other-guest", "pending", "guest", -2),
    ("event-mixed-pending", "order-mixed", "pending", "guest", -87),
    ("event-mixed-served", "order-mixed", "served", "staff", -72),
]

# (id, label, qr_token, is_active)
TABLES = [
    (DEMO_TABLE_ID, DEMO_TABLE_LABEL, DEMO_TABLE_TOKEN, 1),
    (DEMO_INACTIVE_TABLE_ID, DEMO_INACTIVE_TABLE_LABEL, DEMO_INACTIVE_TABLE_TOKEN, 0),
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


def build_statements(now: datetime | None = None) -> list[tuple[str, tuple[object, ...]]]:
    """All INSERT statements for the demo bar (orders, menu, shift codes)."""
    seed_time = _seed_time(now)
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
        ),
    ]
    for table_id, label, qr_token, is_active in TABLES:
        statements.append(
            (
                "INSERT INTO tables (id, bar_id, label, qr_token, is_active, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (table_id, DEMO_BAR_ID, label, qr_token, is_active, NOW, NOW),
            )
        )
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
        created_minutes,
        updated_minutes,
    ) in ORDERS:
        statements.append(
            (
                "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
                "payment_status, total_cents, note, currency, price_exponent_mode, "
                "created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    order_id,
                    DEMO_BAR_ID,
                    guest_token,
                    guest_name,
                    status,
                    payment_status,
                    total_cents,
                    note,
                    "USD",
                    "legacy_100",
                    _at(seed_time, created_minutes),
                    _at(seed_time, updated_minutes),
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
    for event_id, order_id, status, actor_role, created_minutes in ORDER_EVENTS:
        statements.append(
            (
                "INSERT INTO order_events (id, order_id, status, actor_role, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (event_id, order_id, status, actor_role, _at(seed_time, created_minutes)),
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
    return statements


def build_local_admin_statements() -> list[tuple[str, tuple[object, ...]]]:
    """Local-only demo admin login fixture (never emitted to production D1)."""
    return [
        (
            "INSERT INTO users (id, bar_id, email, password_hash, role, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                DEMO_ADMIN_ID,
                DEMO_BAR_ID,
                DEMO_ADMIN_EMAIL,
                hash_password(DEMO_ADMIN_PASSWORD),
                "admin",
                NOW,
            ),
        )
    ]


def build_fixture_statements() -> list[tuple[str, tuple[object, ...]]]:
    """Local-only e2e fixtures: an isolated bar with a deterministic admin and order history."""
    statements: list[tuple[str, tuple[object, ...]]] = [
        (
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (HISTORY_BAR_ID, HISTORY_SLUG, "History Bar", "", "USD", 0, NOW, NOW),
        ),
        (
            "INSERT INTO users (id, bar_id, email, password_hash, role, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                "user-history-admin",
                HISTORY_BAR_ID,
                HISTORY_ADMIN_EMAIL,
                hash_password(HISTORY_ADMIN_PASSWORD),
                "admin",
                NOW,
            ),
        ),
        (
            "INSERT INTO tables (id, bar_id, label, qr_token, is_active, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "history-table-7",
                HISTORY_BAR_ID,
                "7",
                "qr-history-table-7",
                1,
                NOW,
                NOW,
            ),
        ),
    ]
    orders = [
        (
            "history-order-pending",
            "Sam",
            "pending",
            900,
            "",
            None,
            "2026-12-21T00:15:00Z",
            "2026-12-21T00:15:00Z",
        ),
        (
            "history-order-preparing",
            "Alex",
            "preparing",
            2300,
            "No ice please",
            None,
            "2026-12-21T00:10:00Z",
            "2026-12-21T00:14:00Z",
        ),
        (
            "history-order-served",
            "Alex",
            "served",
            0,
            "",
            "history-table-7",
            "2026-12-20T23:40:00Z",
            "2026-12-21T00:05:00Z",
        ),
    ]
    for (
        order_id,
        guest_name,
        status,
        total_cents,
        note,
        table_id,
        created_at,
        updated_at,
    ) in orders:
        statements.append(
            (
                "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
                "payment_status, total_cents, note, currency, price_exponent_mode, "
                "table_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    order_id,
                    HISTORY_BAR_ID,
                    HISTORY_GUEST_TOKEN,
                    guest_name,
                    status,
                    "not_required",
                    total_cents,
                    note,
                    "USD",
                    "legacy_100",
                    table_id,
                    created_at,
                    updated_at,
                ),
            )
        )
    items = [
        ("history-item-pending-wine", "history-order-pending", "Red Wine", 900, 1, ""),
        (
            "history-item-preparing-negroni",
            "history-order-preparing",
            "Negroni",
            1200,
            1,
            "extra orange",
        ),
        (
            "history-item-preparing-margarita",
            "history-order-preparing",
            "Margarita",
            1100,
            1,
            "",
        ),
        ("history-item-served-water", "history-order-served", "Sparkling Water", 0, 2, ""),
    ]
    for item_id, order_id, drink_name, unit_price_cents, quantity, note in items:
        statements.append(
            (
                "INSERT INTO order_items (id, order_id, drink_id, drink_name, "
                "unit_price_cents, quantity, note) VALUES (?, ?, NULL, ?, ?, ?, ?)",
                (item_id, order_id, drink_name, unit_price_cents, quantity, note),
            )
        )
    for index in range(21):
        order_id = f"history-order-old-{index:02d}"
        minute = index
        timestamp = f"2026-12-01T00:{minute:02d}:00Z"
        payment_status = (
            "comped" if index == 20 else "void" if index == 19 else "not_required"
        )
        statements.append(
            (
                "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, "
                "payment_status, total_cents, note, currency, price_exponent_mode, "
                "created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    order_id,
                    HISTORY_BAR_ID,
                    HISTORY_GUEST_TOKEN,
                    f"History Guest {index + 1:02d}",
                    "served",
                    payment_status,
                    1200,
                    "",
                    "USD",
                    "legacy_100",
                    timestamp,
                    timestamp,
                ),
            )
        )
        statements.append(
            (
                "INSERT INTO order_items (id, order_id, drink_id, drink_name, "
                "unit_price_cents, quantity, note) VALUES (?, ?, NULL, ?, ?, ?, ?)",
                (f"history-item-old-{index:02d}", order_id, "Negroni", 1200, 1, ""),
            )
        )
    for (
        event_id, order_id, action, to_status, actor_role, reason, created_at
    ) in (
        (
            "history-payment-action-old-20",
            "history-order-old-20",
            "comp",
            "comped",
            "bartender",
            "Spilled drink — remade",
            "2026-12-01T00:30:00Z",
        ),
        (
            "history-payment-action-old-19",
            "history-order-old-19",
            "void",
            "void",
            "server",
            "Guest left before paying",
            "2026-12-01T00:31:00Z",
        ),
    ):
        statements.append(
            (
                "INSERT INTO payment_action_events (id, bar_id, order_id, action, "
                "from_status, to_status, actor_role, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event_id, HISTORY_BAR_ID, order_id, action, "unpaid",
                    to_status, actor_role, reason, created_at,
                ),
            )
        )
    return statements


async def seed(
    db: LocalDatabase,
    *,
    with_e2e_fixtures: bool = False,
    now: datetime | None = None,
) -> None:
    # Idempotent: remove any previous bars (cascades to categories/drinks/orders/codes).
    await db.execute("DELETE FROM bars WHERE slug = ?", (DEMO_SLUG,))
    if with_e2e_fixtures:
        await db.execute("DELETE FROM bars WHERE slug = ?", (HISTORY_SLUG,))
    statements = build_statements(now)
    statements.extend(build_local_admin_statements())
    if with_e2e_fixtures:
        statements.extend(build_fixture_statements())
    await db.execute_many(statements)


def _sql_literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def emit_sql(now: datetime | None = None) -> str:
    """Idempotent SQL for D1: delete the demo bar (cascades), then insert fresh rows."""
    lines = ["DELETE FROM bars WHERE slug = " + _sql_literal(DEMO_SLUG) + ";"]
    for sql, params in build_statements(now):
        rendered = sql
        for param in params:
            rendered = rendered.replace("?", _sql_literal(param), 1)
        lines.append(rendered + ";")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="/tmp/homebar-e2e.db", help="Path to the SQLite file")
    parser.add_argument(
        "--emit-sql", action="store_true", help="Print idempotent SQL for D1 instead of seeding"
    )
    parser.add_argument(
        "--with-e2e-fixtures",
        action="store_true",
        help="Also seed the local-only history-bar e2e fixture bar",
    )
    args = parser.parse_args()

    if args.emit_sql:
        print(emit_sql(), end="")
        return

    db = LocalDatabase(args.db, MIGRATIONS_DIR)
    try:
        asyncio.run(seed(db, with_e2e_fixtures=args.with_e2e_fixtures))
    finally:
        db.close()
    print(
        f"Seeded demo bar '{DEMO_SLUG}' with {len(CATEGORIES)} categories and {len(DRINKS)} drinks"
    )


if __name__ == "__main__":
    main()
