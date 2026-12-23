"""Bounded retention helpers for append-only event/error tables (issues #54, #68, #80).

``client_errors``, ``server_errors``, ``funnel_events`` and ``feedback`` are append-only
sinks; this helper prunes rows older than the table's retention window and caps the newest
rows per table. It is best-effort: pruning failures must never break reporting or the
response path.
"""

from __future__ import annotations

import contextlib
import hashlib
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

# Public client-error reports: fixed 60-second window per hashed client IP.
CLIENT_ERROR_RATE_LIMIT = 30
CLIENT_ERROR_RATE_WINDOW_SECONDS = 60


def _utcnow() -> datetime:
    return datetime.now(UTC)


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


async def allow_client_error_report(
    db: Any,
    client_ip: str,
    *,
    now: datetime | None = None,
    limit: int = CLIENT_ERROR_RATE_LIMIT,
    window_seconds: int = CLIENT_ERROR_RATE_WINDOW_SECONDS,
) -> bool:
    """Count one client-error report for ``client_ip`` in a fixed UTC window.

    Only a SHA-256 hash of ``client_ip`` plus the window start is stored, never the raw
    IP. Expired buckets are deleted best-effort. Returns ``False`` once the window's
    count exceeds ``limit``.
    """
    current = now or _utcnow()
    current = (
        current.replace(tzinfo=UTC) if current.tzinfo is None else current.astimezone(UTC)
    )
    window_start_ts = int(current.timestamp()) // window_seconds * window_seconds
    window_start = datetime.fromtimestamp(window_start_ts, UTC)
    window_key = window_start.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_at = (window_start + timedelta(seconds=window_seconds)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    now_iso = current.strftime("%Y-%m-%dT%H:%M:%SZ")
    key = hashlib.sha256(f"{client_ip}|{window_key}".encode()).hexdigest()

    with contextlib.suppress(Exception):
        await db.execute(
            "DELETE FROM client_error_rate_limits WHERE expires_at <= ?", (now_iso,)
        )
    await db.execute(
        "INSERT INTO client_error_rate_limits (key, count, expires_at) VALUES (?, 1, ?) "
        "ON CONFLICT(key) DO UPDATE SET count = count + 1",
        (key, expires_at),
    )
    row = await db.fetch_one(
        "SELECT count FROM client_error_rate_limits WHERE key = ?", (key,)
    )
    return row is not None and int(row["count"]) <= limit
