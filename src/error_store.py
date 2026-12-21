"""Bounded retention helpers for append-only event/error tables (issues #54, #68, #80).

``client_errors``, ``server_errors``, ``funnel_events`` and ``feedback`` are append-only
sinks; this helper prunes rows older than the table's retention window and caps the newest
rows per table. It is best-effort: pruning failures must never break reporting or the
response path.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta
from typing import Any

# table -> (retention days, max newest rows)
RETENTION_POLICIES: dict[str, tuple[int, int]] = {
    "client_errors": (30, 1000),
    "server_errors": (30, 1000),
    "funnel_events": (90, 20_000),
    "feedback": (90, 2000),
}
ALLOWED_ERROR_TABLES = frozenset(RETENTION_POLICIES)


async def prune_error_table(
    db: Any,
    table: str,
    *,
    days: int | None = None,
    max_rows: int | None = None,
    now: datetime | None = None,
) -> None:
    """Delete rows older than ``days`` and keep at most the newest ``max_rows``.

    ``table`` must be one of the allowlisted tables (never arbitrary SQL). Omitted
    ``days``/``max_rows`` resolve from that table's retention policy. Both statements are
    best-effort; failures are swallowed so writes still succeed.
    """
    if table not in RETENTION_POLICIES:
        raise ValueError(f"unsupported error table: {table}")
    policy_days, policy_max_rows = RETENTION_POLICIES[table]
    resolved_days = policy_days if days is None else days
    resolved_max_rows = policy_max_rows if max_rows is None else max_rows
    current = now or datetime.now(UTC)
    cutoff = (current - timedelta(days=resolved_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with contextlib.suppress(Exception):
        await db.execute(f"DELETE FROM {table} WHERE created_at < ?", (cutoff,))
    with contextlib.suppress(Exception):
        await db.execute(
            f"DELETE FROM {table} WHERE id IN ("
            f"SELECT id FROM {table} ORDER BY created_at DESC, id DESC LIMIT -1 OFFSET ?"
            ")",
            (resolved_max_rows,),
        )
