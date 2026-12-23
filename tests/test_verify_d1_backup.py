"""Tests for scripts/verify_d1_backup.py (dry-run D1 backup restore checker)."""

from __future__ import annotations

import importlib.util
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify_d1_backup.py"
MIGRATIONS = ROOT / "migrations"


def _load_verifier() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_d1_backup", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _dump_core_tables(with_orders: bool = True) -> str:
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(
            """
            CREATE TABLE bars (id TEXT PRIMARY KEY, slug TEXT NOT NULL);
            CREATE TABLE users (id TEXT PRIMARY KEY, bar_id TEXT NOT NULL);
            CREATE TABLE shift_codes (id TEXT PRIMARY KEY, bar_id TEXT NOT NULL);
            CREATE TABLE categories (id TEXT PRIMARY KEY, bar_id TEXT NOT NULL);
            CREATE TABLE drinks (id TEXT PRIMARY KEY, bar_id TEXT NOT NULL);
            CREATE TABLE order_items (id TEXT PRIMARY KEY, order_id TEXT NOT NULL);
            CREATE TABLE order_events (id TEXT PRIMARY KEY, order_id TEXT NOT NULL);
            INSERT INTO bars (id, slug) VALUES ('bar1', 'demo-bar');
            """
        )
        if with_orders:
            conn.executescript(
                """
                CREATE TABLE orders (id TEXT PRIMARY KEY, bar_id TEXT NOT NULL);
                INSERT INTO orders (id, bar_id) VALUES ('ord1', 'bar1');
                """
            )
        conn.commit()
        return "\n".join(conn.iterdump())
    finally:
        conn.close()


def test_verify_accepts_dump_with_core_tables() -> None:
    mod = _load_verifier()
    counts = mod.verify_backup(_dump_core_tables())
    assert counts["bars"] == 1
    assert counts["orders"] == 1
    assert set(counts) == set(mod.CORE_TABLES)


def test_verify_real_migrations_roundtrip(tmp_path: Path) -> None:
    mod = _load_verifier()
    db_path = tmp_path / "homebar.db"
    conn = sqlite3.connect(db_path)
    try:
        for migration in sorted(MIGRATIONS.glob("*.sql")):
            conn.executescript(migration.read_text(encoding="utf-8"))
        conn.commit()
        dump = "\n".join(conn.iterdump())
    finally:
        conn.close()

    counts = mod.verify_backup(dump)
    assert counts["bars"] == 0
    assert counts["orders"] == 0
    assert len(counts) == 8


def test_verify_reports_missing_core_table() -> None:
    mod = _load_verifier()
    try:
        mod.verify_backup(_dump_core_tables(with_orders=False))
    except ValueError as exc:
        assert "orders" in str(exc)
    else:
        raise AssertionError("expected missing core table to fail")


def test_verify_rejects_empty_and_malformed_sql() -> None:
    mod = _load_verifier()
    dumps = (
        "",
        "   \n",
        "CREATE TABLE bars (id TEXT",
        "CREATE TABLE bars (id TEXT) ENGINE=InnoDB;",
    )
    for bad in dumps:
        try:
            mod.verify_backup(bad)
        except ValueError as exc:
            assert str(exc)
        else:
            raise AssertionError(f"expected failure for {bad!r}")


def test_cli_exit_codes(tmp_path: Path) -> None:
    good = tmp_path / "good.sql"
    good.write_text(_dump_core_tables(), encoding="utf-8")
    bad = tmp_path / "bad.sql"
    bad.write_text("CREATE TABLE bars (id TEXT", encoding="utf-8")

    ok = subprocess.run(
        [sys.executable, str(SCRIPT), str(good)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr
    assert "OK: restored 8 core tables" in ok.stdout
    assert "bars=1, orders=1" in ok.stdout

    failed = subprocess.run(
        [sys.executable, str(SCRIPT), str(bad)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert failed.returncode != 0
    assert failed.stderr.strip()
