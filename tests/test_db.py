from __future__ import annotations

import asyncio
import sqlite3

import pytest

from local_db import LocalDatabase

EXPECTED_TABLES = {
    "bars",
    "users",
    "shift_codes",
    "categories",
    "drinks",
    "orders",
    "order_items",
    "order_events",
}


def test_migrations_create_expected_tables(db: LocalDatabase) -> None:
    rows = asyncio.run(
        db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
    )
    assert {row["name"] for row in rows} >= EXPECTED_TABLES


def test_fetch_one_returns_none_when_missing(db: LocalDatabase) -> None:
    assert asyncio.run(db.fetch_one("SELECT * FROM bars WHERE id = ?", ("nope",))) is None


def test_execute_and_fetch_roundtrip(db: LocalDatabase) -> None:
    inserted = asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("bar_1", "test-bar", "Test Bar", "2026-12-21T00:00:00Z", "2026-12-21T00:00:00Z"),
        )
    )
    assert inserted == 1

    row = asyncio.run(db.fetch_one("SELECT slug, name FROM bars WHERE id = ?", ("bar_1",)))
    assert row == {"slug": "test-bar", "name": "Test Bar"}


def test_foreign_keys_are_enforced(db: LocalDatabase) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        asyncio.run(
            db.execute(
                "INSERT INTO drinks (id, bar_id, name, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                ("d1", "missing-bar", "Negroni", "2026-12-21T00:00:00Z", "2026-12-21T00:00:00Z"),
            )
        )


def test_batch_commits_and_rolls_back_atomically(db: LocalDatabase) -> None:
    now = "2026-12-21T00:00:00Z"
    insert_bar = (
        "INSERT INTO bars (id, slug, name, created_at, updated_at) VALUES (?, ?, ?, ?, ?)"
    )
    asyncio.run(
        db.batch(
            [
                (insert_bar, ("bar-b1", "batch-one", "One", now, now)),
                (insert_bar, ("bar-b2", "batch-two", "Two", now, now)),
            ]
        )
    )
    rows = asyncio.run(db.fetch_all("SELECT id FROM bars ORDER BY id"))
    assert [row["id"] for row in rows] == ["bar-b1", "bar-b2"]

    with pytest.raises(sqlite3.IntegrityError):
        asyncio.run(
            db.batch(
                [
                    (insert_bar, ("bar-b3", "batch-three", "Three", now, now)),
                    (insert_bar, ("bar-b4", "batch-one", "Duplicate", now, now)),
                ]
            )
        )

    rows = asyncio.run(db.fetch_all("SELECT id FROM bars ORDER BY id"))
    assert [row["id"] for row in rows] == ["bar-b1", "bar-b2"]
