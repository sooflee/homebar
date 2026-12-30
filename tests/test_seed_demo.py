"""Demo seed tests: local-only admin fixture must never leak into production D1 SQL."""

from __future__ import annotations

import asyncio
import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

from local_db import LocalDatabase

SEED_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "seed_demo.py"


def _load_seed_demo() -> ModuleType:
    spec = importlib.util.spec_from_file_location("seed_demo", SEED_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_emit_sql_excludes_local_demo_admin() -> None:
    seed_demo = _load_seed_demo()
    sql = seed_demo.emit_sql()
    assert "INSERT INTO users" not in sql
    assert seed_demo.DEMO_ADMIN_ID not in sql
    assert seed_demo.DEMO_ADMIN_EMAIL not in sql
    assert "The Home Bar" in sql


def test_local_seed_includes_demo_admin() -> None:
    seed_demo = _load_seed_demo()
    db = LocalDatabase(":memory:", seed_demo.MIGRATIONS_DIR)
    try:
        asyncio.run(seed_demo.seed(db))
        rows = asyncio.run(
            db.fetch_all(
                "SELECT id, email, role FROM users WHERE bar_id = ?",
                (seed_demo.DEMO_BAR_ID,),
            )
        )
    finally:
        db.close()
    assert rows == [
        {"id": seed_demo.DEMO_ADMIN_ID, "email": seed_demo.DEMO_ADMIN_EMAIL, "role": "admin"}
    ]


def test_emit_sql_includes_demo_tables_and_qr_tokens() -> None:
    seed_demo = _load_seed_demo()
    sql = seed_demo.emit_sql()
    assert "INSERT INTO tables" in sql
    assert seed_demo.DEMO_TABLE_TOKEN in sql
    assert seed_demo.DEMO_INACTIVE_TABLE_TOKEN in sql
    assert seed_demo.DEMO_TABLE_LABEL in sql
    assert seed_demo.DEMO_INACTIVE_TABLE_LABEL in sql


def test_local_seed_tables_are_idempotent_and_keep_inactive_table() -> None:
    seed_demo = _load_seed_demo()
    db = LocalDatabase(":memory:", seed_demo.MIGRATIONS_DIR)
    try:
        asyncio.run(seed_demo.seed(db))
        asyncio.run(seed_demo.seed(db))
        rows = asyncio.run(
            db.fetch_all(
                "SELECT id, label, qr_token, is_active FROM tables "
                "WHERE bar_id = ? ORDER BY label",
                (seed_demo.DEMO_BAR_ID,),
            )
        )
    finally:
        db.close()
    assert rows == [
        {
            "id": seed_demo.DEMO_INACTIVE_TABLE_ID,
            "label": seed_demo.DEMO_INACTIVE_TABLE_LABEL,
            "qr_token": seed_demo.DEMO_INACTIVE_TABLE_TOKEN,
            "is_active": 0,
        },
        {
            "id": seed_demo.DEMO_TABLE_ID,
            "label": seed_demo.DEMO_TABLE_LABEL,
            "qr_token": seed_demo.DEMO_TABLE_TOKEN,
            "is_active": 1,
        },
    ]


def _parse_utc(value: str) -> datetime:
    assert value.endswith("Z"), value
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_demo_active_orders_use_seed_time() -> None:
    seed_demo = _load_seed_demo()
    pinned = datetime(2026, 12, 29, 20, 30, 45, 123456, tzinfo=UTC)
    expected_seed_time = pinned.replace(microsecond=0)
    db = LocalDatabase(":memory:", seed_demo.MIGRATIONS_DIR)
    try:
        asyncio.run(seed_demo.seed(db, now=pinned))
        order_rows = asyncio.run(
            db.fetch_all(
                "SELECT id, created_at, updated_at FROM orders WHERE bar_id = ?",
                (seed_demo.DEMO_BAR_ID,),
            )
        )
        event_rows = asyncio.run(
            db.fetch_all(
                "SELECT oe.id, oe.created_at FROM order_events oe "
                "JOIN orders o ON o.id = oe.order_id WHERE o.bar_id = ?",
                (seed_demo.DEMO_BAR_ID,),
            )
        )
    finally:
        db.close()

    orders = {row["id"]: row for row in order_rows}
    assert len(orders) == 4
    for row in order_rows:
        for column in ("created_at", "updated_at"):
            assert _parse_utc(row[column]) <= expected_seed_time
    for row in event_rows:
        assert _parse_utc(row["created_at"]) <= expected_seed_time

    for active_id in ("order-preparing", "order-other-guest"):
        age = expected_seed_time - _parse_utc(orders[active_id]["created_at"])
        assert timedelta(0) <= age <= timedelta(minutes=15), (active_id, age)

    assert orders["order-preparing"]["created_at"] == "2026-12-29T20:23:45Z"
    assert orders["order-preparing"]["updated_at"] == "2026-12-29T20:26:45Z"
    assert orders["order-other-guest"]["created_at"] == "2026-12-29T20:28:45Z"
    assert orders["order-other-guest"]["updated_at"] == "2026-12-29T20:28:45Z"
    assert orders["order-served"]["created_at"] == "2026-12-29T19:53:45Z"
    assert orders["order-served"]["updated_at"] == "2026-12-29T20:18:45Z"
    assert orders["order-mixed"]["created_at"] == "2026-12-29T19:03:45Z"
    assert orders["order-mixed"]["updated_at"] == "2026-12-29T19:18:45Z"

    created_order = [
        order_id
        for order_id, _ in sorted(
            ((row["id"], row["created_at"]) for row in order_rows),
            key=lambda item: item[1],
        )
    ]
    assert created_order == [
        "order-mixed",
        "order-served",
        "order-preparing",
        "order-other-guest",
    ]

    events = {row["id"]: row["created_at"] for row in event_rows}
    assert events == {
        "event-preparing-pending": "2026-12-29T20:23:45Z",
        "event-preparing-accepted": "2026-12-29T20:25:45Z",
        "event-preparing-preparing": "2026-12-29T20:26:45Z",
        "event-served-pending": "2026-12-29T19:53:45Z",
        "event-served-accepted": "2026-12-29T19:58:45Z",
        "event-served-preparing": "2026-12-29T20:03:45Z",
        "event-served-ready": "2026-12-29T20:08:45Z",
        "event-served-served": "2026-12-29T20:18:45Z",
        "event-other-pending": "2026-12-29T20:28:45Z",
        "event-mixed-pending": "2026-12-29T19:03:45Z",
        "event-mixed-served": "2026-12-29T19:18:45Z",
    }


def test_emit_sql_uses_seed_time_for_order_timestamps() -> None:
    seed_demo = _load_seed_demo()
    pinned = datetime(2026, 12, 29, 21, 0, 0, tzinfo=UTC)
    sql = seed_demo.emit_sql(now=pinned)
    assert "'2026-12-29T20:53:00Z'" in sql
    assert "'2026-12-29T20:58:00Z'" in sql
    assert "'2026-12-29T19:48:00Z'" in sql
    assert "'2026-12-29T20:48:00Z'" in sql
    assert "2026-12-21T00:10:00Z" not in sql
    assert "2026-12-21T00:15:00Z" not in sql
