"""Dry-run restore checker for Cloudflare D1 SQL backups.

Usage: python3 scripts/verify_d1_backup.py <backup.sql>

Executes the dump into a fresh in-memory SQLite database, checks
``PRAGMA integrity_check`` and confirms the core Homebar tables exist.
Stdlib-only; never touches the network or production D1.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

CORE_TABLES = (
    "bars",
    "users",
    "shift_codes",
    "categories",
    "drinks",
    "orders",
    "order_items",
    "order_events",
)


def verify_backup(sql_text: str) -> dict[str, int]:
    """Restore ``sql_text`` into in-memory SQLite and return core-table row counts.

    Raises ``ValueError`` with a clear message when the dump is empty, malformed,
    fails integrity checks, or is missing a core table.
    """
    if not isinstance(sql_text, str) or not sql_text.strip():
        raise ValueError("backup is empty")

    conn = sqlite3.connect(":memory:")
    try:
        try:
            conn.executescript(sql_text)
        except sqlite3.Error as exc:
            raise ValueError(f"backup is not valid SQLite SQL: {exc}") from exc

        integrity = [row[0] for row in conn.execute("PRAGMA integrity_check").fetchall()]
        if integrity != ["ok"]:
            raise ValueError(f"integrity_check failed: {'; '.join(map(str, integrity))}")

        existing = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        missing = [table for table in CORE_TABLES if table not in existing]
        if missing:
            raise ValueError(f"backup is missing core table(s): {', '.join(missing)}")

        return {
            table: int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            for table in CORE_TABLES
        }
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify that a D1 SQL backup restores into SQLite cleanly."
    )
    parser.add_argument("backup", help="path to the .sql backup file")
    args = parser.parse_args(argv)

    path = Path(args.backup)
    try:
        sql_text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"ERROR: cannot read backup {path}: {exc}", file=sys.stderr)
        return 1

    try:
        counts = verify_backup(sql_text)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(
        f"OK: restored {len(CORE_TABLES)} core tables from {path} "
        f"(bars={counts['bars']}, orders={counts['orders']})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
