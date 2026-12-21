"""Bounded retention helpers for the error-report tables (issues #54, #68).

``client_errors`` and ``server_errors`` are append-only error sinks; this helper prunes
rows older than the retention window and caps the newest rows per table. It is best-effort:
pruning failures must never break error reporting or the response path.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta
from typing import Any

ERROR_RETENTION_DAYS = 30
ERROR_RETENTION_MAX_ROWS = 1000
ALLOWED_ERROR_TABLES = frozenset({"client_errors", "server_errors"})


async def prune_error_table(
    db: Any,
    table: str,
    *,
    days: int = ERROR_RETENTION_DAYS,
    max_rows: int = ERROR_RETENTION_MAX_ROWS,
    now: datetime | None = None,
) -> None:
    """Delete rows older than ``days`` and keep at most the newest ``max_rows``.

    ``table`` must be one of the allowlisted error tables (never arbitrary SQL). Both
    statements are best-effort; failures are swallowed so error capture still succeeds.
    """
    if table not in ALLOWED_ERROR_TABLES:
        raise ValueError(f"unsupported error table: {table}")
    current = now or datetime.now(UTC)
    cutoff = (current - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with contextlib.suppress(Exception):
        await db.execute(f"DELETE FROM {table} WHERE created_at < ?", (cutoff,))
    with contextlib.suppress(Exception):
        await db.execute(
            f"DELETE FROM {table} WHERE id IN ("
            f"SELECT id FROM {table} ORDER BY created_at DESC, id DESC LIMIT -1 OFFSET ?"
            ")",
            (max_rows,),
        )
