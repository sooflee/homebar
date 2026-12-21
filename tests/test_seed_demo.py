"""Demo seed tests: local-only admin fixture must never leak into production D1 SQL."""

from __future__ import annotations

import asyncio
import importlib.util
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
