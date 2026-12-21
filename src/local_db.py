"""SQLite adapter for local development and tests.

Never import this module from ``worker.py`` or code reachable on Cloudflare Workers:
the Pyodide runtime has no ``sqlite3`` module.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from db import Params


class LocalDatabase:
    """``Database`` implementation backed by a local SQLite file or ``:memory:``."""

    def __init__(self, path: str = ":memory:", migrations_dir: str | Path | None = None) -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if migrations_dir is not None:
            self.apply_migrations(migrations_dir)

    def apply_migrations(self, migrations_dir: str | Path) -> None:
        """Run every ``*.sql`` file in order. Migrations are idempotent by convention."""
        for path in sorted(Path(migrations_dir).glob("*.sql")):
            self._conn.executescript(path.read_text(encoding="utf-8"))
        self._conn.commit()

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

    def close(self) -> None:
        self._conn.close()
