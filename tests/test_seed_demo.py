"""Demo seed tests: local-only admin fixture must never leak into production D1 SQL."""

from __future__ import annotations

import asyncio
import importlib.util
import shutil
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


def test_table_seed_is_staged_until_tables_schema_exists(tmp_path: Path) -> None:
    seed_demo = _load_seed_demo()
    empty_migrations = tmp_path / "empty"
    empty_migrations.mkdir()
    seed_demo.MIGRATIONS_DIR = empty_migrations
    assert seed_demo.has_tables_schema() is False
    baseline_sql = seed_demo.emit_sql()
    assert "INSERT INTO tables" not in baseline_sql
    assert "INSERT INTO bars" in baseline_sql

    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for path in (SEED_SCRIPT.parents[1] / "migrations").glob("*.sql"):
        shutil.copy(path, migrations / path.name)
    (migrations / "209912312359_issue-348_tables.sql").write_text(
        "CREATE TABLE IF NOT EXISTS tables (id TEXT PRIMARY KEY, bar_id TEXT NOT NULL, "
        "label TEXT NOT NULL, qr_token TEXT NOT NULL UNIQUE, is_active INTEGER NOT NULL "
        "DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);\n"
        "ALTER TABLE orders ADD COLUMN table_id TEXT;\n",
        encoding="utf-8",
    )
    seed_demo.MIGRATIONS_DIR = migrations
    assert seed_demo.has_tables_schema() is True
    sql = seed_demo.emit_sql()
    assert "INSERT INTO tables" in sql
    assert "demo-table-1-token" in sql
    assert "UPDATE orders SET table_id = 'table-demo-1' WHERE id = 'order-preparing'" in sql

    db = LocalDatabase(":memory:", migrations)
    try:
        asyncio.run(seed_demo.seed(db))
        rows = asyncio.run(
            db.fetch_all(
                "SELECT id, label, qr_token, is_active FROM tables "
                "WHERE bar_id = ? ORDER BY id",
                (seed_demo.DEMO_BAR_ID,),
            )
        )
        order = asyncio.run(
            db.fetch_one("SELECT table_id FROM orders WHERE id = 'order-preparing'")
        )
    finally:
        db.close()
    assert [
        (row["id"], row["label"], row["qr_token"], row["is_active"]) for row in rows
    ] == [
        ("table-demo-1", "Table 1", "demo-table-1-token", 1),
        ("table-demo-2", "Table 2", "demo-table-2-token", 1),
        ("table-demo-3", "Table 3", "demo-table-3-token", 0),
    ]
    assert order == {"table_id": "table-demo-1"}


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
