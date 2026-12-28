"""Bounded retention helpers for append-only event/error tables (issues #54, #68, #80).

``client_errors``, ``server_errors``, ``funnel_events`` and ``feedback`` are append-only
sinks; this helper prunes rows older than the table's retention window and caps the newest
rows per table. It is best-effort: pruning failures must never break reporting or the
response path.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Request

# table -> (retention days, max newest rows)
RETENTION_POLICIES: dict[str, tuple[int, int]] = {
    "client_errors": (30, 1000),
    "server_errors": (30, 1000),
    "funnel_events": (90, 20_000),
    "feedback": (90, 2000),
}
ALLOWED_ERROR_TABLES = frozenset(RETENTION_POLICIES)

# Per-bar retention cap for tables written by public guests (issue #243): one bar's
# traffic must never evict another bar's rows.
BAR_RETENTION_POLICIES: dict[str, tuple[int, int]] = {
    "funnel_events": (90, 5000),
    "feedback": (90, 500),
}
PUBLIC_EVENT_RATE_LIMIT_MAX_ROWS = 10_000

# Public client-error reports: fixed 60-second window per hashed client IP.
CLIENT_ERROR_RATE_LIMIT = 30
CLIENT_ERROR_RATE_WINDOW_SECONDS = 60

# Unauthenticated guest orders: fixed 60-second window per hashed guest token and client IP.
ORDER_RATE_WINDOW_SECONDS = 60
ORDER_RATE_MAX_PER_GUEST_TOKEN = 10
ORDER_RATE_MAX_PER_IP = 120
ORDER_RATE_LIMIT_MAX_ROWS = 10_000

# Checkout sessions (ADR 0025): per-identity (guest token/staff session) and shared per-IP caps.
CHECKOUT_RATE_MAX_PER_IDENTITY = 10
CHECKOUT_RATE_MAX_PER_IP = 120

# Auth attempt throttles: scope -> (limit, window_seconds) per hashed client IP.
AUTH_RATE_LIMITS: dict[str, tuple[int, int]] = {
    "login": (30, 60),
    "signup": (30, 600),
    "staff_session": (30, 60),
}


def local_e2e_rate_limits_disabled() -> bool:
    """Disable abuse throttles only for the local Playwright e2e server.

    Requires both the explicit opt-in and ``HOMEBAR_LOCAL_DB`` (never set on a deployed
    Worker), so production/default behavior is unchanged even if the flag leaks.
    """
    return (
        os.environ.get("HOMEBAR_E2E_DISABLE_RATE_LIMITS") == "1"
        and bool(os.environ.get("HOMEBAR_LOCAL_DB"))
    )


def _utcnow() -> datetime:
    return datetime.now(UTC)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("cf-connecting-ip", "").strip()
    if forwarded:
        return forwarded[:64]
    client = request.client
    return (client.host if client is not None and client.host else None) or "unknown"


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


async def prune_bar_scoped_table(
    db: Any,
    table: str,
    *,
    bar_id: str | None,
    days: int | None = None,
    max_rows_per_bar: int | None = None,
    now: datetime | None = None,
) -> None:
    """Delete old rows and cap newest rows for a single ``bar_id`` only.

    ``bar_id`` ``None`` (unattributed funnel events) is its own bucket. Only the
    allowlisted public tables are accepted; failures are swallowed so writes succeed.
    """
    if table not in BAR_RETENTION_POLICIES:
        raise ValueError(f"unsupported bar-scoped table: {table}")
    policy_days, policy_max = BAR_RETENTION_POLICIES[table]
    resolved_days = policy_days if days is None else days
    resolved_max = policy_max if max_rows_per_bar is None else max_rows_per_bar
    current = now or datetime.now(UTC)
    cutoff = (current - timedelta(days=resolved_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with contextlib.suppress(Exception):
        await db.execute(
            f"DELETE FROM {table} WHERE bar_id IS ? AND created_at < ?",
            (bar_id, cutoff),
        )
    with contextlib.suppress(Exception):
        await db.execute(
            f"DELETE FROM {table} WHERE bar_id IS ? AND id IN ("
            f"SELECT id FROM {table} WHERE bar_id IS ? "
            "ORDER BY created_at DESC, id DESC LIMIT -1 OFFSET ?"
            ")",
            (bar_id, bar_id, resolved_max),
        )


async def allow_public_event_write(
    db: Any,
    *,
    scope: str,
    bar_id: str | None,
    event: str,
    client_ip: str,
    limit: int,
    window_seconds: int,
    now: datetime | None = None,
) -> bool:
    """Count one public funnel/feedback write for a hashed client in a fixed UTC window.

    Only a SHA-256 hash of the scope, bar, event, client IP and window start is stored,
    never raw IPs or bar ids. Expired buckets are pruned best-effort. Returns ``False``
    once the window's count exceeds ``limit``.
    """
    if local_e2e_rate_limits_disabled():
        return True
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
    key = hashlib.sha256(
        f"public|{scope}|{bar_id}|{event}|{client_ip}|{window_key}".encode()
    ).hexdigest()

    with contextlib.suppress(Exception):
        await db.execute(
            "DELETE FROM public_event_rate_limits WHERE expires_at <= ?", (now_iso,)
        )
    await db.execute(
        "INSERT INTO public_event_rate_limits (key, count, expires_at) VALUES (?, 1, ?) "
        "ON CONFLICT(key) DO UPDATE SET count = count + 1",
        (key, expires_at),
    )
    row = await db.fetch_one(
        "SELECT count FROM public_event_rate_limits WHERE key = ?", (key,)
    )
    count = int(row["count"]) if row is not None else 0
    with contextlib.suppress(Exception):
        await db.execute(
            "DELETE FROM public_event_rate_limits WHERE rowid NOT IN ("
            "SELECT rowid FROM public_event_rate_limits ORDER BY rowid DESC LIMIT ?)",
            (PUBLIC_EVENT_RATE_LIMIT_MAX_ROWS,),
        )
    return count <= limit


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
    if local_e2e_rate_limits_disabled():
        return True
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


async def allow_auth_attempt(
    db: Any,
    scope: str,
    client_ip: str,
    *,
    now: datetime | None = None,
) -> tuple[bool, int]:
    """Count one auth attempt for ``scope`` and ``client_ip`` in a fixed UTC window.

    Only a SHA-256 hash of the scope, IP and window start is stored, never the raw IP
    or scope. Expired buckets are deleted best-effort. Returns ``(allowed, retry_after)``
    where ``retry_after`` is the remaining seconds in the current window (at least 1).
    """
    if scope not in AUTH_RATE_LIMITS:
        raise ValueError(f"unsupported auth rate limit scope: {scope}")
    if local_e2e_rate_limits_disabled():
        return True, 1
    limit, window_seconds = AUTH_RATE_LIMITS[scope]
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
    key = hashlib.sha256(
        f"auth|{scope}|{client_ip}|{window_key}".encode()
    ).hexdigest()

    with contextlib.suppress(Exception):
        await db.execute(
            "DELETE FROM auth_rate_limits WHERE expires_at <= ?", (now_iso,)
        )
    await db.execute(
        "INSERT INTO auth_rate_limits (key, count, expires_at) VALUES (?, 1, ?) "
        "ON CONFLICT(key) DO UPDATE SET count = count + 1",
        (key, expires_at),
    )
    row = await db.fetch_one(
        "SELECT count FROM auth_rate_limits WHERE key = ?", (key,)
    )
    count = int(row["count"]) if row is not None else 0
    retry_after = max(
        1,
        int(
            (
                window_start
                + timedelta(seconds=window_seconds)
                - current
            ).total_seconds()
        ),
    )
    return count <= limit, retry_after


async def _prune_order_rate_limits(db: Any, now_iso: str, max_rows: int) -> None:
    with contextlib.suppress(Exception):
        await db.execute(
            "DELETE FROM order_rate_limits WHERE expires_at <= ?", (now_iso,)
        )
    with contextlib.suppress(Exception):
        await db.execute(
            "DELETE FROM order_rate_limits WHERE rowid NOT IN ("
            "SELECT rowid FROM order_rate_limits ORDER BY rowid DESC LIMIT ?)",
            (max_rows,),
        )


async def _increment_order_bucket(db: Any, key: str, expires_at: str) -> int:
    await db.execute(
        "INSERT INTO order_rate_limits (key, count, expires_at) VALUES (?, 1, ?) "
        "ON CONFLICT(key) DO UPDATE SET count = count + 1",
        (key, expires_at),
    )
    row = await db.fetch_one(
        "SELECT count FROM order_rate_limits WHERE key = ?", (key,)
    )
    return int(row["count"]) if row is not None else 0


async def allow_guest_order(
    db: Any,
    bar_id: str,
    client_ip: str,
    guest_token: str,
    *,
    now: datetime | None = None,
    limit_per_guest_token: int | None = None,
    limit_per_ip: int | None = None,
    max_rows: int | None = None,
    window_seconds: int | None = None,
) -> bool:
    """Count one guest order for a bar in a fixed UTC window.

    Tracks two hashed scopes: ``(bar, guest_token)`` and ``(bar, client_ip)``. Only
    SHA-256 hashes of the scope, bar id, identity and window start are stored, never raw
    IPs, tokens or bar ids. The guest-token budget is checked first; blocked retries do
    not consume the shared-IP budget. Returns ``False`` once either scope is over budget.
    """
    if local_e2e_rate_limits_disabled():
        return True
    resolved_window = (
        ORDER_RATE_WINDOW_SECONDS if window_seconds is None else window_seconds
    )
    resolved_guest_limit = (
        ORDER_RATE_MAX_PER_GUEST_TOKEN
        if limit_per_guest_token is None
        else limit_per_guest_token
    )
    resolved_ip_limit = (
        ORDER_RATE_MAX_PER_IP if limit_per_ip is None else limit_per_ip
    )
    resolved_max_rows = (
        ORDER_RATE_LIMIT_MAX_ROWS if max_rows is None else max_rows
    )
    current = now or _utcnow()
    current = (
        current.replace(tzinfo=UTC) if current.tzinfo is None else current.astimezone(UTC)
    )
    window_start_ts = int(current.timestamp()) // resolved_window * resolved_window
    window_start = datetime.fromtimestamp(window_start_ts, UTC)
    window_key = window_start.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_at = (window_start + timedelta(seconds=resolved_window)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    now_iso = current.strftime("%Y-%m-%dT%H:%M:%SZ")
    guest_key = hashlib.sha256(
        f"order-guest|{bar_id}|{guest_token}|{window_key}".encode()
    ).hexdigest()
    ip_key = hashlib.sha256(
        f"order-ip|{bar_id}|{client_ip}|{window_key}".encode()
    ).hexdigest()

    guest_count = await _increment_order_bucket(db, guest_key, expires_at)
    if guest_count > resolved_guest_limit:
        await _prune_order_rate_limits(db, now_iso, resolved_max_rows)
        return False

    ip_count = await _increment_order_bucket(db, ip_key, expires_at)
    await _prune_order_rate_limits(db, now_iso, resolved_max_rows)
    return ip_count <= resolved_ip_limit


async def allow_checkout_write(
    db: Any,
    *,
    bar_id: str,
    identity: str,
    client_ip: str,
    now: datetime | None = None,
) -> tuple[bool, int]:
    """Count one checkout attempt per identity and per client IP in a fixed UTC window.

    Reuses the order rate-limit buckets; only SHA-256 hashes of the scope, bar id,
    identity/IP and window start are stored. The identity cap is checked first so blocked
    retries do not consume the shared per-IP budget. Returns ``(allowed, retry_after)``.
    """
    if local_e2e_rate_limits_disabled():
        return True, 1
    current = now or _utcnow()
    current = (
        current.replace(tzinfo=UTC) if current.tzinfo is None else current.astimezone(UTC)
    )
    window_seconds = ORDER_RATE_WINDOW_SECONDS
    window_start_ts = int(current.timestamp()) // window_seconds * window_seconds
    window_start = datetime.fromtimestamp(window_start_ts, UTC)
    window_key = window_start.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_at = (window_start + timedelta(seconds=window_seconds)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    now_iso = current.strftime("%Y-%m-%dT%H:%M:%SZ")
    retry_after = max(
        1,
        int((window_start + timedelta(seconds=window_seconds) - current).total_seconds()),
    )
    identity_key = hashlib.sha256(
        f"checkout-identity|{bar_id}|{identity}|{window_key}".encode()
    ).hexdigest()
    ip_key = hashlib.sha256(
        f"checkout-ip|{bar_id}|{client_ip}|{window_key}".encode()
    ).hexdigest()

    identity_count = await _increment_order_bucket(db, identity_key, expires_at)
    if identity_count > CHECKOUT_RATE_MAX_PER_IDENTITY:
        await _prune_order_rate_limits(db, now_iso, ORDER_RATE_LIMIT_MAX_ROWS)
        return False, retry_after
    ip_count = await _increment_order_bucket(db, ip_key, expires_at)
    await _prune_order_rate_limits(db, now_iso, ORDER_RATE_LIMIT_MAX_ROWS)
    return ip_count <= CHECKOUT_RATE_MAX_PER_IP, retry_after
