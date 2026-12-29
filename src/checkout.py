"""Shared Checkout Session helper for guest and staff walk-up orders (ADR 0025).

Worker-safe: uses only the ``Database`` protocol, stdlib and FastAPI, never ``sqlite3`` or
``local_db``. The order's snapshotted amount/currency are authoritative; client-supplied
amounts/currencies are never read. The helper owns the per-attempt ``payment_sessions``
lifecycle, provider idempotency, stale-open/creating leases, and calls the shared
``payments`` ledger helper plus ``error_store`` checkout rate-limit buckets.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse

import payments
from db import Database
from error_store import allow_checkout_write, client_ip

SUPPORTED_CURRENCIES = frozenset(payments.CURRENCY_EXPONENTS)
CHECKOUT_LEASE_SECONDS = 60
CHECKOUT_SESSION_TTL_SECONDS = 30 * 60
ACTIVE_SESSION_STATUSES = ("creating", "open", "processing")
TableBinding = payments.TableBinding

SESSION_COLUMNS = (
    "id, bar_id, order_id, provider, provider_session_id, amount_cents, currency, "
    "status, create_claim_token, idempotency_key, checkout_url, expires_at, updated_at"
)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now() -> datetime:
    return datetime.now(UTC)


def _kill_switch_active(request: Request) -> bool:
    return payments.payments_kill_switch_active(request)


async def _fetch_order(
    db: Database,
    bar_id: str,
    order_id: str,
    guest_token: str | None,
    *,
    table_binding: TableBinding | None = None,
    allow_table_orders: bool = False,
) -> dict[str, Any] | None:
    sql = (
        "SELECT o.id, o.bar_id, o.status, o.payment_status, o.total_cents, "
        "COALESCE(o.currency, b.currency) AS currency, b.payments_enabled, b.slug, "
        "o.table_id, t.qr_token AS table_qr_token "
        "FROM orders o JOIN bars b ON b.id = o.bar_id "
        "LEFT JOIN tables t ON t.id = o.table_id AND t.bar_id = o.bar_id "
        "WHERE o.id = ? AND o.bar_id = ?"
    )
    params: list[Any] = [order_id, bar_id]
    if guest_token is not None:
        sql += " AND o.guest_token = ?"
        params.append(guest_token)
    guard_sql, guard_params = payments.table_binding_guard(
        "o", table_binding, allow_table_orders=allow_table_orders
    )
    sql += guard_sql
    params.extend(guard_params)
    return await db.fetch_one(sql, tuple(params))


async def _fetch_session(
    db: Database, bar_id: str, session_id: str
) -> dict[str, Any] | None:
    return await db.fetch_one(
        f"SELECT {SESSION_COLUMNS} FROM payment_sessions WHERE id = ? AND bar_id = ?",
        (session_id, bar_id),
    )


async def _active_session(
    db: Database, bar_id: str, order_id: str
) -> dict[str, Any] | None:
    placeholders = ", ".join("?" for _ in ACTIVE_SESSION_STATUSES)
    return await db.fetch_one(
        f"SELECT {SESSION_COLUMNS} FROM payment_sessions "
        f"WHERE bar_id = ? AND order_id = ? AND status IN ({placeholders}) "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (bar_id, order_id, *ACTIVE_SESSION_STATUSES),
    )


def _session_json(row: dict[str, Any]) -> JSONResponse:
    return JSONResponse(
        {
            "payment_session_id": row["id"],
            "provider": row["provider"],
            "checkout_url": row["checkout_url"],
            "expires_at": row["expires_at"],
            "amount_cents": row["amount_cents"],
            "currency": row["currency"],
        }
    )


def _lease_retry_after(row: dict[str, Any], now_dt: datetime) -> int:
    try:
        updated = datetime.strptime(
            row["updated_at"], "%Y-%m-%dT%H:%M:%SZ"
        ).replace(tzinfo=UTC)
        remaining = int(
            (updated + timedelta(seconds=CHECKOUT_LEASE_SECONDS) - now_dt).total_seconds()
        )
        return max(1, min(CHECKOUT_LEASE_SECONDS, remaining))
    except (TypeError, ValueError):
        return 1


def _retry_creating(row: dict[str, Any], now_dt: datetime) -> JSONResponse:
    return JSONResponse(
        {"detail": "Checkout session is being created"},
        status_code=202,
        headers={"Retry-After": str(_lease_retry_after(row, now_dt))},
    )


async def _ensure_ledger(
    db: Database,
    *,
    bar_id: str,
    order_id: str,
    provider_name: str,
    now: str,
    require_no_active: bool,
    table_binding: TableBinding | None = None,
    allow_table_orders: bool = False,
) -> None:
    await db.batch(
        payments.ensure_order_payment_ledger_statements(
            bar_id=bar_id,
            order_id=order_id,
            provider=provider_name,
            now=now,
            require_no_active_session=require_no_active,
            table_binding=table_binding,
            allow_table_orders=allow_table_orders,
        )
    )


def _claim_contention(exc: Exception) -> bool:
    message = f"{type(exc).__name__} {exc}".lower()
    if "locked" in message or "busy" in message:
        return True
    if "unique" not in message or "payment_sessions" not in message:
        return False
    return "order_id" in message or "idx_payment_sessions_one_active" in message


async def _claim_new_session(
    db: Database,
    *,
    order: dict[str, Any],
    bar_id: str,
    order_id: str,
    currency: str,
    provider_name: str,
    now: str,
    stale_open_id: str | None,
    table_binding: TableBinding | None = None,
    allow_table_orders: bool = False,
) -> dict[str, Any] | None:
    session_id = uuid4().hex
    token = uuid4().hex
    statements: list[tuple[str, tuple[Any, ...]]] = []
    if stale_open_id is not None:
        statements.append(
            (
                "UPDATE payment_sessions SET status = 'expired', updated_at = ? "
                "WHERE id = ? AND bar_id = ? AND order_id = ? AND status = 'open' "
                "AND expires_at <= ?",
                (now, stale_open_id, bar_id, order_id, now),
            )
        )
    statements.extend(
        payments.ensure_order_payment_ledger_statements(
            bar_id=bar_id,
            order_id=order_id,
            provider=provider_name,
            now=now,
            require_no_active_session=True,
            table_binding=table_binding,
            allow_table_orders=allow_table_orders,
        )
    )
    table_sql, table_params = payments.table_binding_guard(
        "o", table_binding, allow_table_orders=allow_table_orders
    )
    statements.append(
        (
            "INSERT INTO payment_sessions (id, bar_id, order_id, provider, amount_cents, "
            "currency, status, create_claim_token, idempotency_key, created_at, updated_at) "
            "SELECT ?, ?, ?, ?, ?, ?, 'creating', ?, ?, ?, ? "
            "WHERE EXISTS (SELECT 1 FROM orders o WHERE o.id = ? AND o.bar_id = ? "
            "AND o.payment_status = 'unpaid' "
            "AND o.status NOT IN ('cancelled', 'served') AND o.total_cents > 0"
            + table_sql + ") "
            "AND EXISTS (SELECT 1 FROM bars b WHERE b.id = ? AND b.payments_enabled = 1) "
            "AND NOT EXISTS (SELECT 1 FROM payment_sessions ps "
            "WHERE ps.order_id = ? AND ps.bar_id = ? "
            "AND ps.status IN ('creating', 'open', 'processing'))",
            (
                session_id,
                bar_id,
                order_id,
                provider_name,
                int(order["total_cents"]),
                currency,
                token,
                f"checkout:{order_id}:{session_id}",
                now,
                now,
                order_id,
                bar_id,
                *table_params,
                bar_id,
                order_id,
                bar_id,
            ),
        )
    )
    try:
        await db.batch(statements)
    except Exception as exc:
        if _claim_contention(exc):
            return None
        raise
    row = await _fetch_session(db, bar_id, session_id)
    if (
        row is not None
        and row["status"] == "creating"
        and row["create_claim_token"] == token
    ):
        return row
    return None


def _invoke_provider(
    provider: Any,
    *,
    order_id: str,
    payment_session_id: str,
    amount_cents: int,
    currency: str,
    idempotency_key: str,
    success_url: str,
    cancel_url: str,
    metadata: dict[str, str],
) -> Any:
    return provider.create_checkout(
        order_id=order_id,
        payment_session_id=payment_session_id,
        amount_cents=amount_cents,
        currency=currency,
        idempotency_key=idempotency_key,
        success_url=success_url,
        cancel_url=cancel_url,
        metadata=metadata,
    )

def _definitive_provider_error(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError)):
        return False
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return 400 <= status < 500 and status not in (408, 409, 425, 429)
    return getattr(exc, "retryable", None) is False


async def _mark_failed(
    db: Database, bar_id: str, session_id: str, token: str, now: str
) -> None:
    await db.execute(
        "UPDATE payment_sessions SET status = 'failed', updated_at = ? "
        "WHERE id = ? AND bar_id = ? AND status = 'creating' "
        "AND create_claim_token = ?",
        (now, session_id, bar_id, token),
    )


async def _write_provider_response(
    db: Database, sql: str, params: tuple[Any, ...]
) -> bool:
    for attempt in range(2):
        try:
            await db.execute(sql, params)
            return True
        except Exception:
            if attempt == 0:
                await asyncio.sleep(0)
    return False


async def _drive_provider(
    db: Database,
    request: Request,
    *,
    provider: Any,
    session: dict[str, Any],
    order_id: str,
    bar_id: str,
    guest_token: str | None,
    now_dt: datetime,
    slug: str,
    table_binding: TableBinding | None = None,
    allow_table_orders: bool = False,
    redirect_qr_token: str | None = None,
) -> JSONResponse:
    session_id = session["id"]
    token = session["create_claim_token"]
    amount_cents = int(session["amount_cents"])
    currency = session["currency"]
    idempotency_key = session["idempotency_key"] or (
        f"checkout:{order_id}:{session_id}"
    )
    now = _iso(now_dt)
    base_url = payments.validate_public_base_url(
        payments._env_setting(request, "PUBLIC_BASE_URL")
    ) or ""
    if base_url and redirect_qr_token:
        encoded_token = quote(str(redirect_qr_token), safe="")
        success_url = f"{base_url}/t/{encoded_token}/orders"
    elif base_url and slug:
        success_url = f"{base_url}/b/{slug}/orders"
    else:
        success_url = ""
    cancel_url = success_url
    default_expires_at = _iso(
        now_dt + timedelta(seconds=CHECKOUT_SESSION_TTL_SECONDS)
    )
    try:
        result = _invoke_provider(
            provider,
            order_id=order_id,
            payment_session_id=session_id,
            amount_cents=amount_cents,
            currency=currency,
            idempotency_key=idempotency_key,
            success_url=success_url,
            cancel_url=cancel_url,
            metadata={"order_id": order_id, "payment_session_id": session_id},
        )
        if not isinstance(result, dict):
            raise ValueError("Invalid provider checkout response")
        provider_session_id = str(result.get("provider_session_id") or "")
        checkout_url = str(result.get("checkout_url") or "")
        expires_at = str(result.get("expires_at") or default_expires_at)
        if not provider_session_id or not checkout_url:
            raise ValueError("Invalid provider checkout response")
    except Exception as exc:
        if _definitive_provider_error(exc):
            await _mark_failed(db, bar_id, session_id, token, now)
            return JSONResponse(
                {"detail": "Payment provider error"}, status_code=503
            )
        # Transient/timeout/ambiguous failure: keep the creating lease so the 60s
        # re-drive reuses the same payment_session_id and idempotency key.
        return JSONResponse(
            {"detail": "Payment provider error"},
            status_code=503,
            headers={"Retry-After": str(_lease_retry_after(session, now_dt))},
        )

    table_sql, table_params = payments.table_binding_guard(
        "o", table_binding, allow_table_orders=allow_table_orders
    )
    valid_sql = (
        "(EXISTS (SELECT 1 FROM orders o WHERE o.id = ? AND o.bar_id = ? "
        "AND o.payment_status = 'unpaid' "
        "AND o.status NOT IN ('cancelled', 'served') AND o.total_cents > 0"
        + table_sql + ") "
        "AND EXISTS (SELECT 1 FROM bars b WHERE b.id = ? AND b.payments_enabled = 1))"
    )
    inactive_sql = (
        "status IN ('creating', 'cancelled') "
        f"AND NOT (status = 'creating' AND {valid_sql})"
    )
    update_sql = (
        "UPDATE payment_sessions SET provider_session_id = ?, checkout_url = ?, "
        "expires_at = ?, "
        f"status = CASE WHEN status = 'creating' AND {valid_sql} THEN 'open' "
        "WHEN status = 'creating' THEN 'cancelled' ELSE status END, "
        "provider_expire_pending = CASE WHEN "
        f"{inactive_sql} THEN 1 ELSE provider_expire_pending END, "
        f"expire_attempts = CASE WHEN {inactive_sql} THEN 0 ELSE expire_attempts END, "
        "expire_next_attempt_at = CASE WHEN "
        f"{inactive_sql} THEN ? ELSE expire_next_attempt_at END, "
        "expire_first_failed_at = CASE WHEN "
        f"{inactive_sql} THEN NULL ELSE expire_first_failed_at END, "
        "expire_last_error_code = CASE WHEN "
        f"{inactive_sql} THEN NULL ELSE expire_last_error_code END, "
        "updated_at = ? WHERE id = ? AND bar_id = ? "
        "AND (create_claim_token = ? OR status = 'cancelled') "
        "AND status IN ('creating', 'cancelled')"
    )
    valid_params = (order_id, bar_id, *table_params, bar_id)
    update_params: list[Any] = [provider_session_id, checkout_url, expires_at]
    update_params.extend(valid_params)  # status
    update_params.extend(valid_params)  # provider_expire_pending
    update_params.extend(valid_params)  # expire_attempts
    update_params.extend(valid_params)  # expire_next_attempt_at
    update_params.append(now)
    update_params.extend(valid_params)  # expire_first_failed_at
    update_params.extend(valid_params)  # expire_last_error_code
    update_params.extend([now, session_id, bar_id, token])
    if not await _write_provider_response(db, update_sql, tuple(update_params)):
        # Transient bookkeeping failure: keep creating (never fail/discard the provider
        # response) so the next retry re-drives the same idempotency key.
        return _retry_creating(session, now_dt)

    order_now = await _fetch_order(
        db,
        bar_id,
        order_id,
        guest_token,
        table_binding=table_binding,
        allow_table_orders=allow_table_orders,
    )
    if order_now is None:
        return JSONResponse({"detail": "Order not found"}, status_code=404)
    if order_now["status"] in ("cancelled", "served"):
        return JSONResponse({"detail": "Order is not payable"}, status_code=409)
    if order_now["payment_status"] != "unpaid":
        return JSONResponse({"detail": "Order is not unpaid"}, status_code=409)
    if not order_now["payments_enabled"]:
        return JSONResponse({"detail": "Payments are disabled"}, status_code=409)
    session_now = await _fetch_session(db, bar_id, session_id)
    active = await _active_session(db, bar_id, order_id)
    candidate = active if active is not None else session_now
    if candidate is None:
        return JSONResponse({"detail": "Order is not payable"}, status_code=409)
    if candidate["status"] == "processing":
        return JSONResponse({"detail": "Payment is processing"}, status_code=409)
    if candidate["status"] == "open":
        if candidate["expires_at"] is None or candidate["expires_at"] > now:
            return _session_json(candidate)
        return JSONResponse({"detail": "Checkout session expired"}, status_code=409)
    if candidate["status"] == "creating":
        return _retry_creating(candidate, now_dt)
    return JSONResponse({"detail": "Order is not payable"}, status_code=409)


async def create_or_reuse_checkout_session(
    db: Database,
    request: Request,
    *,
    bar_id: str,
    order_id: str,
    rate_identity: str,
    guest_token: str | None = None,
    table_binding: TableBinding | None = None,
    allow_table_orders: bool = False,
) -> JSONResponse:
    """Create or reuse the order's single active provider Checkout Session."""
    order = await _fetch_order(
        db,
        bar_id,
        order_id,
        guest_token,
        table_binding=table_binding,
        allow_table_orders=allow_table_orders,
    )
    if order is None:
        return JSONResponse({"detail": "Order not found"}, status_code=404)
    await payments.backfill_order_snapshots(db, bar_id=bar_id, order_id=order_id)
    if not order["payments_enabled"]:
        return JSONResponse({"detail": "Payments are disabled"}, status_code=409)
    if order["status"] in ("cancelled", "served"):
        return JSONResponse({"detail": "Order is not payable"}, status_code=409)
    if order["payment_status"] == "unpaid" and int(order["total_cents"]) == 0:
        await payments.normalize_legacy_zero_total_order(db, bar_id, order_id)
        return JSONResponse({"detail": "Order is not unpaid"}, status_code=409)
    if order["payment_status"] != "unpaid":
        return JSONResponse({"detail": "Order is not unpaid"}, status_code=409)
    currency = str(order["currency"] or "").strip().upper()
    if currency not in SUPPORTED_CURRENCIES:
        return JSONResponse({"detail": "Unsupported currency"}, status_code=422)
    if _kill_switch_active(request):
        return JSONResponse(
            {"detail": "Payments are unavailable"}, status_code=503
        )
    provider = payments.resolve_payment_provider(request)
    provider_name = str(getattr(provider, "name", "")).strip().lower()
    if (
        provider is None
        or not provider.is_configured()
        or provider_name not in ("stripe", "stub")
    ):
        return JSONResponse(
            {"detail": "Payments provider is not configured"}, status_code=503
        )
    now_dt = _now()
    now = _iso(now_dt)
    allowed, retry_after = await allow_checkout_write(
        db,
        bar_id=bar_id,
        identity=rate_identity,
        client_ip=client_ip(request),
        now=now_dt,
    )
    if not allowed:
        return JSONResponse(
            {"detail": "Too many requests"},
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )

    cutoff = _iso(now_dt - timedelta(seconds=CHECKOUT_LEASE_SECONDS))
    slug = str(order.get("slug") or "")
    redirect_qr_token = (
        table_binding[2]
        if table_binding is not None
        else order.get("table_qr_token")
    )
    for attempt in range(2):
        active = await _active_session(db, bar_id, order_id)
        if active is not None:
            if active["status"] == "processing":
                return JSONResponse(
                    {"detail": "Payment is processing"}, status_code=409
                )
            if active["status"] == "open":
                if active["expires_at"] is None or active["expires_at"] > now:
                    return _session_json(active)
                created = await _claim_new_session(
                    db,
                    order=order,
                    bar_id=bar_id,
                    order_id=order_id,
                    currency=currency,
                    provider_name=provider_name,
                    now=now,
                    stale_open_id=active["id"],
                    table_binding=table_binding,
                    allow_table_orders=allow_table_orders,
                )
                if created is not None:
                    return await _drive_provider(
                        db,
                        request,
                        provider=provider,
                        session=created,
                        order_id=order_id,
                        bar_id=bar_id,
                        guest_token=guest_token,
                        now_dt=now_dt,
                        slug=slug,
                        table_binding=table_binding,
                        allow_table_orders=allow_table_orders,
                        redirect_qr_token=redirect_qr_token,
                    )
                await asyncio.sleep(0.01 * (attempt + 1))
                continue
            if active["updated_at"] > cutoff:
                return _retry_creating(active, now_dt)
            token = uuid4().hex
            claimed = await db.execute(
                "UPDATE payment_sessions SET updated_at = ?, create_claim_token = ?, "
                "idempotency_key = COALESCE(idempotency_key, ?) "
                "WHERE id = ? AND bar_id = ? AND order_id = ? AND status = 'creating' "
                "AND updated_at <= ?",
                (
                    now,
                    token,
                    f"checkout:{order_id}:{active['id']}",
                    active["id"],
                    bar_id,
                    order_id,
                    cutoff,
                ),
            )
            if claimed == 1:
                await _ensure_ledger(
                    db,
                    bar_id=bar_id,
                    order_id=order_id,
                    provider_name=provider_name,
                    now=now,
                    require_no_active=False,
                    table_binding=table_binding,
                    allow_table_orders=allow_table_orders,
                )
                row = await _fetch_session(db, bar_id, active["id"])
                if row is not None:
                    return await _drive_provider(
                        db,
                        request,
                        provider=provider,
                        session=row,
                        order_id=order_id,
                        bar_id=bar_id,
                        guest_token=guest_token,
                        now_dt=now_dt,
                        slug=slug,
                        table_binding=table_binding,
                        allow_table_orders=allow_table_orders,
                        redirect_qr_token=redirect_qr_token,
                    )
            await asyncio.sleep(0.01 * (attempt + 1))
            continue
        created = await _claim_new_session(
            db,
            order=order,
            bar_id=bar_id,
            order_id=order_id,
            currency=currency,
            provider_name=provider_name,
            now=now,
            stale_open_id=None,
            table_binding=table_binding,
            allow_table_orders=allow_table_orders,
        )
        if created is not None:
            return await _drive_provider(
                db,
                request,
                provider=provider,
                session=created,
                order_id=order_id,
                bar_id=bar_id,
                guest_token=guest_token,
                now_dt=now_dt,
                slug=slug,
                table_binding=table_binding,
                allow_table_orders=allow_table_orders,
                redirect_qr_token=redirect_qr_token,
            )
        await asyncio.sleep(0.01 * (attempt + 1))

    active = await _active_session(db, bar_id, order_id)
    if active is not None:
        if active["status"] == "processing":
            return JSONResponse({"detail": "Payment is processing"}, status_code=409)
        if active["status"] == "open" and (
            active["expires_at"] is None or active["expires_at"] > now
        ):
            return _session_json(active)
        if active["status"] == "creating":
            return _retry_creating(active, now_dt)
    latest = await _fetch_order(
        db,
        bar_id,
        order_id,
        guest_token,
        table_binding=table_binding,
        allow_table_orders=allow_table_orders,
    )
    if latest is None:
        return JSONResponse({"detail": "Order not found"}, status_code=404)
    if latest["status"] in ("cancelled", "served"):
        return JSONResponse({"detail": "Order is not payable"}, status_code=409)
    if latest["payment_status"] != "unpaid":
        return JSONResponse({"detail": "Order is not unpaid"}, status_code=409)
    if not latest["payments_enabled"]:
        return JSONResponse({"detail": "Payments are disabled"}, status_code=409)
    return JSONResponse(
        {"detail": "Checkout session is being created"},
        status_code=202,
        headers={"Retry-After": "1"},
    )
