"""SQLite adapter for local development and tests.

Never import this module from ``worker.py`` or code reachable on Cloudflare Workers:
the Pyodide runtime has no ``sqlite3`` module.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from db import Params


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


class LocalDatabase:
    """``Database`` implementation backed by a local SQLite file or ``:memory:``."""

    def __init__(self, path: str = ":memory:", migrations_dir: str | Path | None = None) -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if migrations_dir is not None:
            self.apply_migrations(migrations_dir)

    def apply_migrations(self, migrations_dir: str | Path) -> None:
        """Apply unapplied ``*.sql`` files in order, tracking them locally.

        Applied filenames live in the local-SQLite-only ``schema_migrations`` table (D1
        tracks migrations via Wrangler). Each file and its tracker row are applied in one
        explicit transaction so a failed file leaves neither partial DDL nor a row.
        """
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        self._conn.commit()
        applied = {
            row["name"]
            for row in self._conn.execute("SELECT name FROM schema_migrations").fetchall()
        }
        for path in sorted(Path(migrations_dir).glob("*.sql")):
            if path.name in applied:
                continue
            applied_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            script = (
                "BEGIN;\n"
                + path.read_text(encoding="utf-8")
                + "\nINSERT INTO schema_migrations (name, applied_at) VALUES ("
                + _sql_literal(path.name)
                + ", "
                + _sql_literal(applied_at)
                + ");\nCOMMIT;\n"
            )
            try:
                self._conn.executescript(script)
            except Exception:
                if self._conn.in_transaction:
                    self._conn.rollback()
                raise
            applied.add(path.name)

    async def fetch_all(self, sql: str, params: Params = ()) -> list[dict[str, Any]]:
        cur = self._conn.execute(sql, tuple(params))
        return [dict(row) for row in cur.fetchall()]

    async def fetch_one(self, sql: str, params: Params = ()) -> dict[str, Any] | None:
        cur = self._conn.execute(sql, tuple(params))
        row = cur.fetchone()
        return dict(row) if row is not None else None

    async def execute(self, sql: str, params: Params = ()) -> int:
        cur = self._conn.execute(sql, tuple(params))
        self._conn.commit()
        return int(cur.rowcount)

    async def execute_many(self, statements: Iterable[tuple[str, Params]]) -> None:
        """Run several write statements in one transaction (local equivalent of D1 batch)."""
        try:
            for sql, params in statements:
                self._conn.execute(sql, tuple(params))
        except Exception:
            self._conn.rollback()
            raise
        self._conn.commit()

    async def batch(self, statements: Sequence[tuple[str, Params]]) -> None:
        """Run several write statements atomically (D1 ``batch`` equivalent)."""
        await self.execute_many(statements)

    async def batch_changes(self, statements: Sequence[tuple[str, Params]]) -> list[int]:
        """Run write statements atomically and return each statement's row count."""
        changes: list[int] = []
        try:
            for sql, params in statements:
                cur = self._conn.execute(sql, tuple(params))
                changes.append(int(cur.rowcount))
        except Exception:
            self._conn.rollback()
            raise
        self._conn.commit()
        return changes

    def close(self) -> None:
        self._conn.close()
