"""Database access layer.

Two adapters implement the same tiny async interface:

- ``local_db.LocalDatabase``: stdlib ``sqlite3`` for local dev and tests. Imported lazily
  and never imported on Cloudflare Workers (Pyodide has no ``sqlite3`` module).
- ``D1Database`` (this module): thin wrapper around the Cloudflare D1 binding.

No ORM: plain SQL + ``?`` parameter binding keeps local SQLite and D1 behaviour
identical, and keeps the dependency footprint Pyodide-friendly.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Protocol

Params = Sequence[Any]


class Database(Protocol):
    """Minimal async interface implemented by ``LocalDatabase`` and ``D1Database``."""

    async def fetch_all(self, sql: str, params: Params = ()) -> list[dict[str, Any]]: ...

    async def fetch_one(self, sql: str, params: Params = ()) -> dict[str, Any] | None: ...

    async def execute(self, sql: str, params: Params = ()) -> int:
        """Run a write statement and return the number of affected rows."""
        ...

    async def execute_many(self, statements: Iterable[tuple[str, Params]]) -> None:
        """Run several write statements atomically (one transaction/batch)."""
        ...

    async def batch(self, statements: Sequence[tuple[str, Params]]) -> None:
        """Run several write statements atomically (alias of ``execute_many``)."""
        ...


def _to_py(value: Any) -> Any:
    """Convert a Workers JsProxy into plain Python, if needed."""
    if value is None:
        return None
    to_py = getattr(value, "to_py", None)
    return to_py() if callable(to_py) else value


class D1Database:
    """Cloudflare D1 implementation of :class:`Database`.

    D1 rows come back as Workers JsProxy objects; every result is converted with
    ``to_py()``. This adapter is intentionally tiny and is exercised end-to-end by the
    deployed ``/api/health`` smoke check, not by pytest.
    """

    def __init__(self, binding: Any) -> None:
        self._binding = binding

    async def fetch_all(self, sql: str, params: Params = ()) -> list[dict[str, Any]]:
        stmt = self._binding.prepare(sql)
        if params:
            stmt = stmt.bind(*params)
        result = await stmt.all()
        rows = _to_py(result.results)
        return [dict(row) for row in (rows or [])]

    async def fetch_one(self, sql: str, params: Params = ()) -> dict[str, Any] | None:
        stmt = self._binding.prepare(sql)
        if params:
            stmt = stmt.bind(*params)
        row = await stmt.first()
        row = _to_py(row)
        return dict(row) if row is not None else None

    async def execute(self, sql: str, params: Params = ()) -> int:
        stmt = self._binding.prepare(sql)
        if params:
            stmt = stmt.bind(*params)
        result = await stmt.run()
        meta = _to_py(getattr(result, "meta", None))
        if isinstance(meta, dict):
            return int(meta.get("changes", 0) or 0)
        changes = getattr(meta, "changes", 0)
        return int(changes or 0)

    async def execute_many(self, statements: Iterable[tuple[str, Params]]) -> None:
        await self.batch(list(statements))

    async def batch(self, statements: Sequence[tuple[str, Params]]) -> None:
        stmts = []
        for sql, params in statements:
            stmt = self._binding.prepare(sql)
            if params:
                stmt = stmt.bind(*params)
            stmts.append(stmt)
        await self._binding.batch(stmts)
