"""Phase 3 payments schema migration, local migration tracking, and order snapshots (#330)."""

from __future__ import annotations

import asyncio
import importlib.util
import re
import sqlite3
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import payments
from local_db import LocalDatabase
from payments import run_scheduled_payments

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "migrations"
PHASE3_MIGRATION = "202612281200_issue-330_phase3_payment_schema.sql"
NOW = "2026-12-28T12:00:00Z"
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

PHASE3_INDEXES = {
    "idx_payment_sessions_order",
    "idx_payment_sessions_bar_status",
    "idx_payment_sessions_one_active",
    "idx_payment_sessions_one_succeeded",
    "idx_payment_webhook_events_order",
    "idx_payment_webhook_events_bar",
    "idx_payment_review_events_provider_dedupe",
    "idx_payment_review_events_internal_dedupe",
    "idx_payment_review_events_open",
    "idx_price_reentry_events_bar",
}
PHASE3_TRIGGERS = {
    "trg_drinks_menu_version_ai",
    "trg_drinks_menu_version_au",
    "trg_drinks_menu_version_ad",
    "trg_categories_menu_version_ai",
    "trg_categories_menu_version_au",
    "trg_categories_menu_version_ad",
}


def _write_migrations(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, sql in files.items():
        (directory / name).write_text(sql, encoding="utf-8")
    return directory


def _table_columns(db: LocalDatabase, table: str) -> set[str]:
    return {
        row["name"] for row in asyncio.run(db.fetch_all(f"PRAGMA table_info({table})"))
    }


def _menu_version(db: LocalDatabase, bar_id: str) -> int:
    row = asyncio.run(db.fetch_one("SELECT menu_version FROM bars WHERE id = ?", (bar_id,)))
    assert row is not None
    return row["menu_version"]


def _load_seed_demo() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "seed_demo_payment_schema", ROOT / "scripts" / "seed_demo.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_apply_migrations_records_applied_and_skips_on_reopen(tmp_path: Path) -> None:
    migrations = _write_migrations(
        tmp_path / "migrations",
        {
            "0001_create_items.sql": (
                "CREATE TABLE items (id TEXT PRIMARY KEY, name TEXT NOT NULL);"
            ),
            "0002_add_note.sql": "ALTER TABLE items ADD COLUMN note TEXT;",
        },
    )
    db_path = str(tmp_path / "local.db")

    db = LocalDatabase(db_path, migrations)
    try:
        rows = asyncio.run(
            db.fetch_all("SELECT name, applied_at FROM schema_migrations ORDER BY name")
        )
        assert [row["name"] for row in rows] == [
            "0001_create_items.sql",
            "0002_add_note.sql",
        ]
        assert all(TIMESTAMP_Z.match(row["applied_at"]) for row in rows)
        assert _table_columns(db, "items") == {"id", "name", "note"}
    finally:
        db.close()

    # Reopening skips both recorded files; re-running 0002's ALTER would fail.
    reopened = LocalDatabase(db_path, migrations)
    try:
        rows = asyncio.run(
            reopened.fetch_all("SELECT name FROM schema_migrations ORDER BY name")
        )
        assert [row["name"] for row in rows] == [
            "0001_create_items.sql",
            "0002_add_note.sql",
        ]
        assert _table_columns(reopened, "items") == {"id", "name", "note"}
    finally:
        reopened.close()


def test_apply_migrations_rolls_back_failed_file_without_recording(tmp_path: Path) -> None:
    migrations = _write_migrations(
        tmp_path / "migrations",
        {
            "0001_ok.sql": "CREATE TABLE ok_table (id TEXT PRIMARY KEY);",
            "0002_bad.sql": (
                "CREATE TABLE partial_table (id TEXT);\n"
                "INSERT INTO missing_table VALUES (1);\n"
            ),
        },
    )
    db_path = str(tmp_path / "local.db")

    db = LocalDatabase(db_path)
    try:
        with pytest.raises(sqlite3.OperationalError):
            db.apply_migrations(migrations)
    finally:
        db.close()

    conn = sqlite3.connect(db_path)
    try:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert "ok_table" in tables
        assert "partial_table" not in tables
        recorded = [
            row[0]
            for row in conn.execute("SELECT name FROM schema_migrations ORDER BY name")
        ]
        assert recorded == ["0001_ok.sql"]
    finally:
        conn.close()

    # A later attempt retries the fixed file and records it.
    (migrations / "0002_bad.sql").write_text(
        "CREATE TABLE fixed_table (id TEXT PRIMARY KEY);", encoding="utf-8"
    )
    retried = LocalDatabase(db_path, migrations)
    try:
        tables = {
            row["name"]
            for row in asyncio.run(
                retried.fetch_all("SELECT name FROM sqlite_master WHERE type = 'table'")
            )
        }
        assert {"ok_table", "fixed_table"} <= tables
        assert "partial_table" not in tables
        recorded = [
            row["name"]
            for row in asyncio.run(
                retried.fetch_all("SELECT name FROM schema_migrations ORDER BY name")
            )
        ]
        assert recorded == ["0001_ok.sql", "0002_bad.sql"]
    finally:
        retried.close()


def test_apply_migrations_records_legacy_db_files_once(tmp_path: Path) -> None:
    migrations = _write_migrations(
        tmp_path / "migrations",
        {
            "0001_base.sql": (
                "CREATE TABLE IF NOT EXISTS legacy_items (id TEXT PRIMARY KEY, name TEXT);\n"
                "CREATE INDEX IF NOT EXISTS idx_legacy_items_name ON legacy_items(name);\n"
            ),
            "0002_add_note.sql": "ALTER TABLE legacy_items ADD COLUMN note TEXT;\n",
        },
    )
    db_path = str(tmp_path / "legacy.db")

    conn = sqlite3.connect(db_path)
    try:
        conn.execute("CREATE TABLE legacy_items (id TEXT PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO legacy_items (id, name) VALUES ('item-1', 'Negroni')")
        conn.commit()
        assert conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'schema_migrations'"
        ).fetchone() is None
    finally:
        conn.close()

    db = LocalDatabase(db_path, migrations)
    try:
        rows = asyncio.run(
            db.fetch_all("SELECT name, applied_at FROM schema_migrations ORDER BY name")
        )
        assert [row["name"] for row in rows] == ["0001_base.sql", "0002_add_note.sql"]
        assert all(TIMESTAMP_Z.match(row["applied_at"]) for row in rows)
        indexes = {
            row["name"]
            for row in asyncio.run(
                db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'index'")
            )
        }
        assert "idx_legacy_items_name" in indexes
        item = asyncio.run(db.fetch_one("SELECT * FROM legacy_items WHERE id = 'item-1'"))
        assert item == {"id": "item-1", "name": "Negroni", "note": None}
    finally:
        db.close()

    reopened = LocalDatabase(db_path, migrations)
    try:
        rows = asyncio.run(
            reopened.fetch_all("SELECT name FROM schema_migrations ORDER BY name")
        )
        assert [row["name"] for row in rows] == ["0001_base.sql", "0002_add_note.sql"]
        item = asyncio.run(reopened.fetch_one("SELECT id FROM legacy_items"))
        assert item == {"id": "item-1"}
    finally:
        reopened.close()


def test_phase3_schema_tables_columns_and_indexes_exist(db: LocalDatabase) -> None:
    tables = {
        row["name"]
        for row in asyncio.run(
            db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'table'")
        )
    }
    assert {
        "payment_sessions",
        "payment_webhook_events",
        "payment_review_events",
        "price_reentry_events",
        "payments",
        "payment_events",
        "payment_action_events",
        "schema_migrations",
    } <= tables

    assert _table_columns(db, "payment_sessions") == {
        "id",
        "bar_id",
        "order_id",
        "provider",
        "provider_session_id",
        "provider_payment_intent_id",
        "amount_cents",
        "currency",
        "status",
        "provider_expire_pending",
        "expire_attempts",
        "expire_next_attempt_at",
        "expire_first_failed_at",
        "expire_last_error_code",
        "create_claim_token",
        "idempotency_key",
        "checkout_url",
        "expires_at",
        "paid_at",
        "created_at",
        "updated_at",
    }
    assert _table_columns(db, "payment_webhook_events") == {
        "id",
        "bar_id",
        "payment_session_id",
        "order_id",
        "provider_event_id",
        "event_type",
        "payment_status",
        "amount_cents",
        "currency",
        "base_outcome",
        "review_reason",
        "transition_applied",
        "outcome",
        "created_at",
    }
    assert _table_columns(db, "payment_review_events") == {
        "id",
        "bar_id",
        "order_id",
        "payment_session_id",
        "source",
        "reason",
        "provider_event_id",
        "detail",
        "resolution_status",
        "created_at",
        "resolved_at",
    }
    assert _table_columns(db, "price_reentry_events") == {
        "id",
        "bar_id",
        "actor_admin_id",
        "from_currency",
        "to_currency",
        "base_menu_version",
        "new_menu_version",
        "price_count",
        "price_digest",
        "created_at",
    }
    assert {
        "price_exponent_mode",
        "price_reentry_at",
        "price_reentry_pending",
        "menu_version",
    } <= _table_columns(db, "bars")
    assert {"currency", "price_exponent_mode"} <= _table_columns(db, "orders")

    indexes = {
        row["name"]
        for row in asyncio.run(
            db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'index'")
        )
    }
    assert indexes >= PHASE3_INDEXES

    triggers = {
        row["name"]
        for row in asyncio.run(
            db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'trigger'")
        )
    }
    assert triggers >= PHASE3_TRIGGERS

    recorded = asyncio.run(
        db.fetch_all("SELECT name FROM schema_migrations WHERE name = ?", (PHASE3_MIGRATION,))
    )
    assert len(recorded) == 1

    # Check constraints and partial unique indexes enforce the documented contracts.
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, created_at, updated_at) "
            "VALUES ('bar-1', 'my-bar', 'My Bar', ?, ?)",
            (NOW, NOW),
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, created_at, updated_at) "
            "VALUES ('order-1', 'bar-1', 'guest-1', ?, ?)",
            (NOW, NOW),
        )
    )
    with pytest.raises(sqlite3.IntegrityError):
        asyncio.run(
            db.execute(
                "INSERT INTO payment_webhook_events (id, bar_id, event_type, base_outcome, "
                "outcome, created_at) VALUES ('evt-1', 'bar-1', 'completed', 'needs_review', "
                "'needs_review', ?)",
                (NOW,),
            )
        )
    session_insert = (
        "INSERT INTO payment_sessions (id, bar_id, order_id, provider, amount_cents, "
        "currency, status, create_claim_token, created_at, updated_at) "
        "VALUES (?, 'bar-1', 'order-1', 'stub', 1200, 'USD', ?, ?, ?, ?)"
    )
    asyncio.run(db.execute(session_insert, ("session-1", "creating", "claim-1", NOW, NOW)))
    # A second active session for the same order fails the partial unique index.
    with pytest.raises(sqlite3.IntegrityError):
        asyncio.run(
            db.execute(session_insert, ("session-2", "open", "claim-2", NOW, NOW))
        )
    asyncio.run(
        db.execute(
            "UPDATE payment_sessions SET status = 'succeeded' WHERE id = 'session-1'"
        )
    )
    # A second succeeded session for the same order fails the partial unique index.
    with pytest.raises(sqlite3.IntegrityError):
        asyncio.run(
            db.execute(session_insert, ("session-3", "succeeded", "claim-3", NOW, NOW))
        )


def test_phase3_schema_backfills_existing_rows(tmp_path: Path) -> None:
    pre_phase3 = tmp_path / "pre-phase3"
    pre_phase3.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name != PHASE3_MIGRATION:
            (pre_phase3 / path.name).write_bytes(path.read_bytes())

    db_path = str(tmp_path / "existing.db")
    db = LocalDatabase(db_path, pre_phase3)
    try:
        for bar_id, slug, currency in (
            ("bar-usd", "usd-bar", "USD"),
            ("bar-eur", "eur-bar", "EUR"),
        ):
            asyncio.run(
                db.execute(
                    "INSERT INTO bars (id, slug, name, currency, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (bar_id, slug, "Bar", currency, NOW, NOW),
                )
            )
        for order_id, bar_id in (("order-usd", "bar-usd"), ("order-eur", "bar-eur")):
            asyncio.run(
                db.execute(
                    "INSERT INTO orders (id, bar_id, guest_token, created_at, updated_at) "
                    "VALUES (?, ?, 'guest-1', ?, ?)",
                    (order_id, bar_id, NOW, NOW),
                )
            )
    finally:
        db.close()

    migrated = LocalDatabase(db_path, MIGRATIONS_DIR)
    try:
        orders = asyncio.run(
            migrated.fetch_all(
                "SELECT id, currency, price_exponent_mode FROM orders ORDER BY id"
            )
        )
        assert orders == [
            {"id": "order-eur", "currency": "EUR", "price_exponent_mode": "legacy_100"},
            {"id": "order-usd", "currency": "USD", "price_exponent_mode": "legacy_100"},
        ]
        bars = asyncio.run(
            migrated.fetch_all(
                "SELECT id, price_exponent_mode, price_reentry_at, price_reentry_pending, "
                "menu_version FROM bars ORDER BY id"
            )
        )
        assert bars == [
            {
                "id": "bar-eur",
                "price_exponent_mode": "legacy_100",
                "price_reentry_at": None,
                "price_reentry_pending": 0,
                "menu_version": 0,
            },
            {
                "id": "bar-usd",
                "price_exponent_mode": "legacy_100",
                "price_reentry_at": None,
                "price_reentry_pending": 0,
                "menu_version": 0,
            },
        ]
    finally:
        migrated.close()


def test_phase3_menu_version_triggers_bump_on_menu_changes(db: LocalDatabase) -> None:
    for bar_id in ("bar-1", "bar-2"):
        asyncio.run(
            db.execute(
                "INSERT INTO bars (id, slug, name, created_at, updated_at) "
                "VALUES (?, ?, 'Bar', ?, ?)",
                (bar_id, f"{bar_id}-slug", NOW, NOW),
            )
        )
    assert _menu_version(db, "bar-1") == 0
    assert _menu_version(db, "bar-2") == 0

    asyncio.run(
        db.execute(
            "INSERT INTO categories (id, bar_id, name, sort_order, created_at, updated_at) "
            "VALUES ('cat-1', 'bar-1', 'Classics', 0, ?, ?)",
            (NOW, NOW),
        )
    )
    assert _menu_version(db, "bar-1") == 1

    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, category_id, name, price_cents, is_available, "
            "created_at, updated_at) VALUES ('drink-1', 'bar-1', 'cat-1', 'Negroni', 1200, 1, "
            "?, ?)",
            (NOW, NOW),
        )
    )
    assert _menu_version(db, "bar-1") == 2

    asyncio.run(db.execute("UPDATE drinks SET name = 'Negroni Updated' WHERE id = 'drink-1'"))
    assert _menu_version(db, "bar-1") == 3

    # Moving a drink across bars bumps both the old and new bar.
    asyncio.run(db.execute("UPDATE drinks SET bar_id = 'bar-2' WHERE id = 'drink-1'"))
    assert _menu_version(db, "bar-1") == 4
    assert _menu_version(db, "bar-2") == 1

    asyncio.run(db.execute("UPDATE drinks SET price_cents = 1300 WHERE id = 'drink-1'"))
    assert _menu_version(db, "bar-2") == 2

    asyncio.run(db.execute("UPDATE categories SET name = 'Classics 2' WHERE id = 'cat-1'"))
    assert _menu_version(db, "bar-1") == 5

    asyncio.run(db.execute("DELETE FROM drinks WHERE id = 'drink-1'"))
    assert _menu_version(db, "bar-2") == 3

    asyncio.run(db.execute("DELETE FROM categories WHERE id = 'cat-1'"))
    assert _menu_version(db, "bar-1") == 6


def test_create_guest_order_snapshots_currency_and_price_mode(
    client: TestClient, db: LocalDatabase
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, currency, payments_enabled, "
            "price_exponent_mode, created_at, updated_at) "
            "VALUES ('bar-1', 'my-bar', 'My Bar', 'EUR', 0, 'legacy_100', ?, ?)",
            (NOW, NOW),
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, name, price_cents, is_available, created_at, "
            "updated_at) VALUES ('drink-1', 'bar-1', 'Negroni', 1200, 1, ?, ?)",
            (NOW, NOW),
        )
    )

    first = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    )
    assert first.status_code == 201
    order_1 = asyncio.run(
        db.fetch_one(
            "SELECT currency, price_exponent_mode FROM orders WHERE id = ?",
            (first.json()["id"],),
        )
    )
    assert order_1 == {"currency": "EUR", "price_exponent_mode": "legacy_100"}

    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'minor_units' "
            "WHERE id = 'bar-1'"
        )
    )
    second = client.post(
        "/api/bars/my-bar/orders",
        json={
            "guest_token": "guest-2",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    )
    assert second.status_code == 201
    order_2 = asyncio.run(
        db.fetch_one(
            "SELECT currency, price_exponent_mode FROM orders WHERE id = ?",
            (second.json()["id"],),
        )
    )
    assert order_2 == {"currency": "JPY", "price_exponent_mode": "minor_units"}


def test_seed_demo_orders_have_currency_and_price_mode_snapshots() -> None:
    seed_demo = _load_seed_demo()
    db = LocalDatabase(":memory:", seed_demo.MIGRATIONS_DIR)
    try:
        asyncio.run(seed_demo.seed(db, with_e2e_fixtures=True))
        rows = asyncio.run(
            db.fetch_all(
                "SELECT o.id, o.currency, o.price_exponent_mode, b.currency AS bar_currency "
                "FROM orders o JOIN bars b ON b.id = o.bar_id"
            )
        )
    finally:
        db.close()

    ids = {row["id"] for row in rows}
    assert {
        "order-preparing",
        "order-served",
        "order-other-guest",
        "order-mixed",
        "history-order-pending",
    } <= ids
    assert all(row["currency"] == row["bar_currency"] == "USD" for row in rows)
    assert all(row["price_exponent_mode"] == "legacy_100" for row in rows)


def test_legacy_zero_total_fixup_migration_normalizes_orders_and_ledger(
    tmp_path: Path,
) -> None:
    fixup = "202612281300_issue-332_legacy_zero_total_fixup.sql"
    pre = tmp_path / "pre-fixup"
    pre.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name != fixup:
            (pre / path.name).write_bytes(path.read_bytes())
    db_path = str(tmp_path / "legacy.db")
    db = LocalDatabase(db_path, pre)
    try:
        asyncio.run(
            db.execute(
                "INSERT INTO bars (id, slug, name, currency, created_at, updated_at) "
                "VALUES ('bar-1', 'my-bar', 'My Bar', 'USD', ?, ?)",
                (NOW, NOW),
            )
        )
        for order_id, total in (
            ("order-free", 0),
            ("order-free-ledger", 0),
            ("order-positive", 900),
        ):
            asyncio.run(
                db.execute(
                    "INSERT INTO orders (id, bar_id, guest_token, payment_status, "
                    "total_cents, created_at, updated_at) "
                    "VALUES (?, 'bar-1', 'guest-1', 'unpaid', ?, ?, ?)",
                    (order_id, total, NOW, NOW),
                )
            )
        asyncio.run(
            db.execute(
                "INSERT INTO payments (id, bar_id, order_id, amount_cents, currency, status, "
                "idempotency_key, created_at, updated_at) VALUES ('pay-1', 'bar-1', "
                "'order-free-ledger', 0, 'USD', 'unpaid', 'key-1', ?, ?)",
                (NOW, NOW),
            )
        )
        asyncio.run(
            db.execute(
                "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
                "created_at) VALUES ('pe-1', 'bar-1', 'pay-1', 'unpaid', 'system', ?)",
                (NOW,),
            )
        )
    finally:
        db.close()

    migrated = LocalDatabase(db_path, MIGRATIONS_DIR)
    try:
        orders = asyncio.run(
            migrated.fetch_all(
                "SELECT id, payment_status FROM orders ORDER BY id"
            )
        )
        assert orders == [
            {"id": "order-free", "payment_status": "paid"},
            {"id": "order-free-ledger", "payment_status": "paid"},
            {"id": "order-positive", "payment_status": "unpaid"},
        ]
        payment = asyncio.run(
            migrated.fetch_one("SELECT status FROM payments WHERE id = 'pay-1'")
        )
        assert payment == {"status": "paid"}
        events = asyncio.run(
            migrated.fetch_all(
                "SELECT status FROM payment_events WHERE payment_id = 'pay-1' "
                "ORDER BY rowid"
            )
        )
        assert [event["status"] for event in events] == ["unpaid", "paid"]
    finally:
        migrated.close()


def _insert_mixed_version_bar(
    db: LocalDatabase,
    bar_id: str,
    slug: str,
    *,
    currency: str,
    price_exponent_mode: str = "minor_units",
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, currency, payments_enabled, "
            "price_exponent_mode, created_at, updated_at) "
            "VALUES (?, ?, 'Bar', ?, 0, ?, ?, ?)",
            (bar_id, slug, currency, price_exponent_mode, NOW, NOW),
        )
    )


def _insert_null_snapshot_order(
    db: LocalDatabase,
    order_id: str,
    bar_id: str,
    *,
    guest_token: str = "guest-1",
    total_cents: int = 1200,
) -> None:
    # Old-Worker insert shape during the migration-before-Worker-deploy window:
    # currency and price_exponent_mode are left NULL.
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, status, payment_status, "
            "total_cents, created_at, updated_at) "
            "VALUES (?, ?, ?, 'pending', 'unpaid', ?, ?, ?)",
            (order_id, bar_id, guest_token, total_cents, NOW, NOW),
        )
    )


def test_mixed_version_backfill_fills_null_order_snapshots_bar_scoped_and_idempotent(
    db: LocalDatabase,
) -> None:
    _insert_mixed_version_bar(db, "bar-1", "bar-eur", currency="EUR")
    _insert_mixed_version_bar(db, "bar-2", "bar-usd", currency="USD")
    _insert_null_snapshot_order(db, "order-1", "bar-1")
    _insert_null_snapshot_order(db, "order-2", "bar-2")
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, total_cents, currency, "
            "price_exponent_mode, created_at, updated_at) "
            "VALUES ('order-fixed', 'bar-1', 'guest-1', 500, 'JPY', 'minor_units', ?, ?)",
            (NOW, NOW),
        )
    )

    updated = asyncio.run(payments.backfill_order_snapshots(db, bar_id="bar-1"))
    assert updated == 1
    rows = asyncio.run(
        db.fetch_all(
            "SELECT id, currency, price_exponent_mode FROM orders ORDER BY id"
        )
    )
    assert rows == [
        {"id": "order-1", "currency": "EUR", "price_exponent_mode": "legacy_100"},
        {"id": "order-2", "currency": None, "price_exponent_mode": None},
        {"id": "order-fixed", "currency": "JPY", "price_exponent_mode": "minor_units"},
    ]

    assert asyncio.run(payments.backfill_order_snapshots(db, bar_id="bar-1")) == 0

    assert asyncio.run(payments.backfill_order_snapshots(db)) == 1
    row = asyncio.run(
        db.fetch_one(
            "SELECT currency, price_exponent_mode FROM orders WHERE id = 'order-2'"
        )
    )
    assert row == {"currency": "USD", "price_exponent_mode": "legacy_100"}


def test_mixed_version_backfill_runs_in_scheduled_maintenance_without_provider(
    db: LocalDatabase,
) -> None:
    _insert_mixed_version_bar(db, "bar-1", "bar-eur", currency="EUR")
    _insert_null_snapshot_order(db, "order-1", "bar-1")

    result = asyncio.run(
        run_scheduled_payments(
            SimpleNamespace(PAYMENT_PROVIDER="disabled"), db=db, now=NOW
        )
    )
    assert result == {"skipped": "provider_unavailable"}
    row = asyncio.run(
        db.fetch_one(
            "SELECT currency, price_exponent_mode FROM orders WHERE id = 'order-1'"
        )
    )
    assert row == {"currency": "EUR", "price_exponent_mode": "legacy_100"}

    _insert_null_snapshot_order(db, "order-2", "bar-1")
    stub_env = SimpleNamespace(
        PAYMENT_PROVIDER="stub",
        PAYMENT_PROVIDER_SECRET="stub-secret",
        HOMEBAR_LOCAL_DB=":memory:",
        PAYMENTS_RECONCILE_MINUTES="15",
    )
    result = asyncio.run(run_scheduled_payments(stub_env, db=db, now=NOW))
    assert result["backfill"] == {"orders_updated": 1}
    assert result["reconcile"]["checked"] == 0
    assert result["expire"]["checked"] == 0


def test_mixed_version_null_order_renders_legacy_100_and_snapshot_is_immutable(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_mixed_version_bar(db, "bar-1", "my-bar", currency="USD")
    _insert_null_snapshot_order(db, "order-1", "bar-1")

    response = client.get(
        "/api/bars/my-bar/orders/order-1", params={"guest_token": "guest-1"}
    )
    assert response.status_code == 200
    assert response.json()["currency"] == "USD"
    assert response.json()["price_exponent_mode"] == "legacy_100"
    # Reads use COALESCE fallbacks and never write the snapshot.
    row = asyncio.run(
        db.fetch_one(
            "SELECT currency, price_exponent_mode FROM orders WHERE id = 'order-1'"
        )
    )
    assert row == {"currency": None, "price_exponent_mode": None}

    assert asyncio.run(
        payments.backfill_order_snapshots(db, bar_id="bar-1", order_id="order-1")
    ) == 1
    asyncio.run(
        db.execute(
            "UPDATE bars SET currency = 'JPY', price_exponent_mode = 'legacy_100' "
            "WHERE id = 'bar-1'"
        )
    )

    response = client.get(
        "/api/bars/my-bar/orders/order-1", params={"guest_token": "guest-1"}
    )
    assert response.status_code == 200
    assert response.json()["currency"] == "USD"
    assert response.json()["price_exponent_mode"] == "legacy_100"
