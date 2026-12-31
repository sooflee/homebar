"""Admin routes: `/api/admin/*` — bar settings, shift-code management, order history
(issues #5, #9, #10).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from auth import (
    RESERVED_SLUGS,
    STAFF_ROLES,
    bar_json,
    generate_shift_code,
    hash_shift_code,
    is_utf8_encodable,
    is_valid_slug,
    load_admin_session,
    normalize_slug,
    session_secret,
    utc_now,
)
from db import Database
from deps import DbSession
from payments import (
    PAYMENT_REVIEW_DETAIL_MAX,
    currency_exponent,
    fetch_latest_payment_actions,
    fetch_order_payment_states,
    fetch_payment_reviews,
    is_supported_currency,
    is_zero_decimal_currency,
    menu_price_digest,
    payments_configured,
    resolve_payment_review,
)
from routes_public import reject_non_utf8_json
from table_qr import (
    QrEncodeError,
    qr_png,
    qr_svg,
    resolve_public_base_url,
    table_qr_url,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])

_EXPIRES_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
TABLE_LABEL_MAX = 80
TABLE_QR_TOKEN_BYTES = 24
TABLE_COLUMNS = "id, label, qr_token, is_active, created_at, updated_at"
TABLE_AUDIT_LOGGER = logging.getLogger("homebar.table_audit")
ACTIVE_TABLE_ORDER_STATUSES = ("pending", "accepted", "preparing", "ready")
ACTIVE_TABLE_ORDER_PREDICATE = (
    "NOT EXISTS (SELECT 1 FROM orders o WHERE o.bar_id = tables.bar_id "
    "AND o.table_id = tables.id AND o.status IN (?, ?, ?, ?))"
)
ACTIVE_TABLE_ORDER_GUARD = " AND " + ACTIVE_TABLE_ORDER_PREDICATE
OrderStatus = Literal[
    "pending", "accepted", "preparing", "ready", "served", "cancelled"
]
ReviewStatus = Literal["open", "resolved", "ignored"]


class BarUpdateRequest(BaseModel):
    name: Any = None
    tagline: Any = None
    slug: Any = None
    currency: Any = None
    payments_enabled: Any = None


class PaymentReviewUpdateRequest(BaseModel):
    resolution_status: Any = None


class PriceReentryRequest(BaseModel):
    currency: Any = None
    base_menu_version: Any = None
    base_menu_digest: Any = None
    prices: Any = None


class TableCreateRequest(BaseModel):
    label: Any = None
    is_active: Any = None


class TableUpdateRequest(BaseModel):
    label: Any = None
    is_active: Any = None


def _table_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "label": row["label"],
        "qr_token": row["qr_token"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _clean_table_label(value: Any) -> tuple[str | None, JSONResponse | None]:
    message = f"Table label must be 1-{TABLE_LABEL_MAX} characters"
    if not isinstance(value, str):
        return None, JSONResponse({"detail": message}, status_code=422)
    label = value.strip()
    if not 1 <= len(label) <= TABLE_LABEL_MAX or not is_utf8_encodable(label):
        return None, JSONResponse({"detail": message}, status_code=422)
    return label, None


def _clean_is_active(value: Any) -> tuple[bool | None, JSONResponse | None]:
    if not isinstance(value, bool):
        return None, JSONResponse(
            {"detail": "is_active must be a boolean"}, status_code=422
        )
    return value, None


def _generate_table_qr_token() -> str:
    """Return a fresh high-entropy opaque table QR token (192 bits, URL-safe)."""
    return secrets.token_urlsafe(TABLE_QR_TOKEN_BYTES)


def _audit_table_event(
    action: str, *, bar_id: str, table_id: str, actor_admin_id: str
) -> None:
    """Emit a structured table lifecycle audit record without token/secrets/PII."""
    record = {
        "action": action,
        "bar_id": bar_id,
        "table_id": table_id,
        "actor_admin_id": actor_admin_id,
        "created_at": utc_now(),
    }
    # Use WARNING so audit records are emitted under Python's default logging config
    # (matching the existing client/server error loggers).
    TABLE_AUDIT_LOGGER.warning(
        "table_audit %s", json.dumps(record, sort_keys=True, separators=(",", ":"))
    )


async def _fetch_admin_table(
    db: Database, bar_id: str, table_id: str
) -> dict[str, Any] | None:
    return await db.fetch_one(
        f"SELECT {TABLE_COLUMNS} FROM tables WHERE id = ? AND bar_id = ?",
        (table_id, bar_id),
    )


async def _table_has_active_orders(
    db: Database, bar_id: str, table_id: str
) -> bool:
    placeholders = ", ".join("?" for _ in ACTIVE_TABLE_ORDER_STATUSES)
    row = await db.fetch_one(
        f"SELECT 1 AS active FROM orders WHERE bar_id = ? AND table_id = ? "
        f"AND status IN ({placeholders}) LIMIT 1",
        (bar_id, table_id, *ACTIVE_TABLE_ORDER_STATUSES),
    )
    return row is not None


async def _table_is_active(
    db: Database, bar_id: str, table_id: str
) -> bool:
    row = await db.fetch_one(
        "SELECT is_active FROM tables WHERE id = ? AND bar_id = ?",
        (table_id, bar_id),
    )
    return row is not None and bool(row["is_active"])


async def _table_label_exists(
    db: Database, bar_id: str, label: str, *, exclude_id: str | None = None
) -> bool:
    if exclude_id is None:
        row = await db.fetch_one(
            "SELECT id FROM tables WHERE bar_id = ? AND label = ?", (bar_id, label)
        )
    else:
        row = await db.fetch_one(
            "SELECT id FROM tables WHERE bar_id = ? AND label = ? AND id != ?",
            (bar_id, label, exclude_id),
        )
    return row is not None


def _payment_review_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "order_id": row["order_id"],
        "payment_session_id": row["payment_session_id"],
        "source": row["source"],
        "reason": row["reason"],
        "detail": (row["detail"] or "")[:PAYMENT_REVIEW_DETAIL_MAX],
        "provider_event_id": row["provider_event_id"],
        "resolution_status": row["resolution_status"],
        "created_at": row["created_at"],
        "resolved_at": row["resolved_at"],
    }


def _admin_bar_json(
    bar: dict[str, Any], request: Request, *, menu_digest: str, table_count: int
) -> dict[str, Any]:
    """Admin bar shape: public fields, re-entry state, tables, and payments readiness."""
    return {
        **bar_json(bar),
        "price_reentry_pending": bool(bar["price_reentry_pending"]),
        "price_reentry_at": bar["price_reentry_at"],
        "menu_version": bar["menu_version"],
        "menu_digest": menu_digest,
        "table_count": table_count,
        "payments_configured": payments_configured(request),
    }


async def _bar_table_count(db: Database, bar_id: str) -> int:
    row = await db.fetch_one(
        "SELECT COUNT(*) AS count FROM tables WHERE bar_id = ?", (bar_id,)
    )
    assert row is not None
    return int(row["count"])


def _drinks_digest(drinks: list[dict[str, Any]]) -> str:
    return menu_price_digest(
        [{"drink_id": drink["id"], "price_cents": drink["price_cents"]} for drink in drinks]
    )


async def _bar_menu_digest(db: Database, bar_id: str) -> str:
    drinks = await db.fetch_all(
        "SELECT id, price_cents FROM drinks WHERE bar_id = ? ORDER BY id ASC",
        (bar_id,),
    )
    return _drinks_digest(drinks)


class ShiftCodeCreateRequest(BaseModel):
    label: str = ""
    role: Any
    expires_at: Any = None


def _shift_code_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "label": row["label"],
        "role": row["role"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "revoked_at": row["revoked_at"],
    }


def _is_valid_future_timestamp(value: str) -> bool:
    if _EXPIRES_RE.fullmatch(value) is None:
        return False
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return value > utc_now()


async def _admin_user(
    request: Request, db: DbSession
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    if session_secret(request) is None:
        return None, JSONResponse(
            {"detail": "SESSION_SECRET is not configured"}, status_code=500
        )
    session = await load_admin_session(request, db)
    if session is None:
        return None, JSONResponse({"detail": "Not authenticated"}, status_code=401)
    return session[0], None


async def _require_admin(request: Request, db: DbSession) -> dict[str, Any]:
    """Auth dependency: runs before FastAPI validates query parameters."""
    user, error = await _admin_user(request, db)
    if error is not None:
        raise HTTPException(
            status_code=error.status_code or 500,
            detail=json.loads(error.body)["detail"],
        )
    assert user is not None
    return user


@router.get("/bar")
async def get_admin_bar(request: Request, db: DbSession) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    bar = await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled, price_exponent_mode, "
        "price_reentry_pending, price_reentry_at, menu_version "
        "FROM bars WHERE id = ?",
        (user["bar_id"],),
    )
    if bar is None:
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)
    menu_digest = await _bar_menu_digest(db, user["bar_id"])
    table_count = await _bar_table_count(db, user["bar_id"])
    return JSONResponse(
        _admin_bar_json(
            bar, request, menu_digest=menu_digest, table_count=table_count
        )
    )


@router.patch("/bar", dependencies=[Depends(reject_non_utf8_json)])
async def update_admin_bar(
    payload: BarUpdateRequest, request: Request, db: DbSession
) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error

    supplied = payload.model_dump(exclude_unset=True)
    changes: dict[str, Any] = {}
    if "name" in supplied:
        value = supplied["name"]
        name = value.strip() if isinstance(value, str) else ""
        if not isinstance(value, str) or not 1 <= len(name) <= 80 or not is_utf8_encodable(name):
            return JSONResponse({"detail": "Bar name must be 1-80 characters"}, status_code=422)
        changes["name"] = name
    if "tagline" in supplied:
        value = supplied["tagline"]
        tagline = value.strip() if isinstance(value, str) else ""
        if (
            not isinstance(value, str)
            or len(tagline) > 120
            or not is_utf8_encodable(tagline)
        ):
            return JSONResponse(
                {"detail": "Tagline must be at most 120 characters"}, status_code=422
            )
        changes["tagline"] = tagline
    if "slug" in supplied:
        value = supplied["slug"]
        if not isinstance(value, str):
            return JSONResponse({"detail": "Invalid slug"}, status_code=422)
        value = normalize_slug(value)
        if value in RESERVED_SLUGS:
            return JSONResponse({"detail": "Slug is reserved"}, status_code=422)
        if not is_valid_slug(value):
            return JSONResponse({"detail": "Invalid slug"}, status_code=422)
        changes["slug"] = value
    if "currency" in supplied:
        value = supplied["currency"]
        currency = value.strip().upper() if isinstance(value, str) else ""
        if (
            not isinstance(value, str)
            or not is_utf8_encodable(currency)
            or _CURRENCY_RE.fullmatch(currency) is None
        ):
            return JSONResponse({"detail": "Currency must be a 3-letter code"}, status_code=422)
        if not is_supported_currency(currency):
            return JSONResponse({"detail": "Unsupported currency"}, status_code=422)
        changes["currency"] = currency
    if "payments_enabled" in supplied:
        value = supplied["payments_enabled"]
        if not isinstance(value, bool):
            return JSONResponse(
                {"detail": "Payments enabled must be a boolean"}, status_code=422
            )
        changes["payments_enabled"] = int(value)

    bar = await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled, price_exponent_mode, "
        "price_reentry_pending, price_reentry_at, menu_version FROM bars WHERE id = ?",
        (user["bar_id"],),
    )
    if bar is None:
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)
    if not changes:
        menu_digest = await _bar_menu_digest(db, user["bar_id"])
        table_count = await _bar_table_count(db, user["bar_id"])
        return JSONResponse(
            _admin_bar_json(
                bar, request, menu_digest=menu_digest, table_count=table_count
            )
        )

    current_currency = bar["currency"]
    target_currency = changes.get("currency", current_currency)
    if (
        "currency" in changes
        and target_currency != current_currency
        and currency_exponent(target_currency) != currency_exponent(current_currency)
    ):
        if bar["payments_enabled"]:
            return JSONResponse(
                {
                    "detail": (
                        "Cross-exponent currency change is not allowed while payments "
                        "are enabled"
                    )
                },
                status_code=409,
            )
        changes["price_exponent_mode"] = "legacy_100"
        changes["price_reentry_pending"] = 1

    current_mode = bar["price_exponent_mode"] or "legacy_100"
    target_mode = changes.get("price_exponent_mode", current_mode)
    target_pending = changes.get("price_reentry_pending", bar["price_reentry_pending"])
    if changes.get("payments_enabled") == 1:
        if not is_supported_currency(target_currency):
            return JSONResponse({"detail": "Unsupported currency"}, status_code=422)
        if not payments_configured(request):
            return JSONResponse(
                {"detail": "Payments provider is not configured"}, status_code=409
            )
        if target_pending or (
            is_zero_decimal_currency(target_currency) and target_mode != "minor_units"
        ):
            return JSONResponse(
                {"detail": "Price re-entry is required before enabling payments"},
                status_code=409,
            )

    if "slug" in changes:
        conflict = await db.fetch_one(
            "SELECT id FROM bars WHERE slug = ? AND id != ?",
            (changes["slug"], user["bar_id"]),
        )
        if conflict is not None:
            return JSONResponse({"detail": "Slug is already taken"}, status_code=409)

    assignments = [f"{column} = ?" for column in changes]
    params: list[Any] = list(changes.values())
    assignments.append("updated_at = ?")
    params.append(utc_now())
    where_guards = ["id = ?"]
    params.append(user["bar_id"])
    # Guard state-dependent writes against concurrent reentry/currency/enable changes.
    if "currency" in changes or "payments_enabled" in changes:
        where_guards.append("currency = ?")
        params.append(bar["currency"])
        where_guards.append("payments_enabled = ?")
        params.append(bar["payments_enabled"])
    if changes.get("payments_enabled") == 1:
        where_guards.append("price_exponent_mode = ?")
        params.append(bar["price_exponent_mode"])
        where_guards.append("price_reentry_pending = ?")
        params.append(bar["price_reentry_pending"])
    try:
        updated_count = await db.execute(
            f"UPDATE bars SET {', '.join(assignments)} WHERE {' AND '.join(where_guards)}",
            tuple(params),
        )
    except Exception:
        if "slug" in changes and (
            await db.fetch_one(
                "SELECT id FROM bars WHERE slug = ? AND id != ?",
                (changes["slug"], user["bar_id"]),
            )
            is not None
        ):
            return JSONResponse({"detail": "Slug is already taken"}, status_code=409)
        raise
    if updated_count == 0:
        if "slug" in changes and (
            await db.fetch_one(
                "SELECT id FROM bars WHERE slug = ? AND id != ?",
                (changes["slug"], user["bar_id"]),
            )
            is not None
        ):
            return JSONResponse({"detail": "Slug is already taken"}, status_code=409)
        return JSONResponse(
            {"detail": "Bar was modified concurrently; refresh and retry"},
            status_code=409,
        )
    fresh = await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled, price_exponent_mode, "
        "price_reentry_pending, price_reentry_at, menu_version FROM bars WHERE id = ?",
        (user["bar_id"],),
    )
    if fresh is None:
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)
    menu_digest = await _bar_menu_digest(db, user["bar_id"])
    table_count = await _bar_table_count(db, user["bar_id"])
    return JSONResponse(
        _admin_bar_json(
            fresh, request, menu_digest=menu_digest, table_count=table_count
        )
    )


@router.post("/bar/price-reentry", dependencies=[Depends(reject_non_utf8_json)])
async def price_reentry(
    payload: PriceReentryRequest, request: Request, db: DbSession
) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error

    raw_currency = payload.currency
    currency = raw_currency.strip().upper() if isinstance(raw_currency, str) else ""
    if (
        not isinstance(raw_currency, str)
        or not is_utf8_encodable(currency)
        or _CURRENCY_RE.fullmatch(currency) is None
    ):
        return JSONResponse({"detail": "Currency must be a 3-letter code"}, status_code=422)
    if not is_supported_currency(currency):
        return JSONResponse({"detail": "Unsupported currency"}, status_code=422)

    base_version = payload.base_menu_version
    if (
        not isinstance(base_version, int)
        or isinstance(base_version, bool)
        or base_version < 0
    ):
        return JSONResponse(
            {"detail": "base_menu_version must be a non-negative integer"}, status_code=422
        )
    base_digest = payload.base_menu_digest
    if not isinstance(base_digest, str) or not base_digest:
        return JSONResponse(
            {"detail": "base_menu_digest must be a non-empty string"}, status_code=422
        )

    raw_prices = payload.prices
    if not isinstance(raw_prices, list):
        return JSONResponse({"detail": "prices must be a list"}, status_code=422)
    prices: list[tuple[str, int]] = []
    seen_ids: set[str] = set()
    for entry in raw_prices:
        if not isinstance(entry, dict):
            return JSONResponse({"detail": "Invalid price manifest"}, status_code=422)
        drink_id = entry.get("drink_id")
        price_cents = entry.get("price_cents")
        if (
            not isinstance(drink_id, str)
            or not drink_id
            or not is_utf8_encodable(drink_id)
            or not isinstance(price_cents, int)
            or isinstance(price_cents, bool)
            or price_cents < 0
        ):
            return JSONResponse({"detail": "Invalid price manifest"}, status_code=422)
        if drink_id in seen_ids:
            return JSONResponse(
                {"detail": "Duplicate drink_id in price manifest"}, status_code=422
            )
        seen_ids.add(drink_id)
        prices.append((drink_id, price_cents))

    bar_id = user["bar_id"]
    bar = await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled, price_exponent_mode, "
        "price_reentry_pending, menu_version FROM bars WHERE id = ?",
        (bar_id,),
    )
    if bar is None:
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)

    if (
        bar["payments_enabled"]
        and currency != bar["currency"]
        and currency_exponent(currency) != currency_exponent(bar["currency"])
    ):
        return JSONResponse(
            {
                "detail": (
                    "Cross-exponent currency change is not allowed while payments are enabled"
                )
            },
            status_code=409,
        )

    drinks = await db.fetch_all(
        "SELECT id, price_cents FROM drinks WHERE bar_id = ? ORDER BY id ASC",
        (bar_id,),
    )
    current_digest = _drinks_digest(drinks)
    if bar["menu_version"] != base_version:
        return JSONResponse({"detail": "Menu version is stale"}, status_code=409)
    if base_digest.strip().lower() != current_digest:
        return JSONResponse({"detail": "Menu digest is stale"}, status_code=409)

    current_ids = {drink["id"] for drink in drinks}
    for drink_id, _price_cents in prices:
        if drink_id not in current_ids:
            return JSONResponse(
                {"detail": "Unknown drink_id in price manifest"}, status_code=422
            )
    if len(seen_ids) != len(current_ids):
        return JSONResponse({"detail": "Price manifest is incomplete"}, status_code=422)

    manifest_digest = menu_price_digest(
        [{"drink_id": drink_id, "price_cents": price_cents} for drink_id, price_cents in prices]
    )
    now = utc_now()
    claim = f"reentry-claim-{uuid4().hex}"
    event_id = uuid4().hex
    current_mode = bar["price_exponent_mode"] or "legacy_100"
    statements: list[tuple[str, tuple[Any, ...]]] = [
        (
            "UPDATE bars SET price_reentry_at = ? WHERE id = ? AND menu_version = ? "
            "AND currency = ? AND payments_enabled = ? AND price_exponent_mode = ? "
            "AND price_reentry_pending = ?",
            (
                claim,
                bar_id,
                base_version,
                bar["currency"],
                bar["payments_enabled"],
                current_mode,
                bar["price_reentry_pending"],
            ),
        )
    ]
    for drink_id, price_cents in prices:
        statements.append(
            (
                "UPDATE drinks SET price_cents = ?, updated_at = ? "
                "WHERE id = ? AND bar_id = ? "
                "AND EXISTS (SELECT 1 FROM bars WHERE id = ? AND price_reentry_at = ?)",
                (price_cents, now, drink_id, bar_id, bar_id, claim),
            )
        )
    statements.extend(
        [
            (
                "INSERT INTO price_reentry_events (id, bar_id, actor_admin_id, from_currency, "
                "to_currency, base_menu_version, new_menu_version, price_count, price_digest, "
                "created_at) "
                "SELECT ?, ?, ?, ?, ?, ?, menu_version, ?, ?, ? FROM bars "
                "WHERE id = ? AND price_reentry_at = ?",
                (
                    event_id,
                    bar_id,
                    user["id"],
                    bar["currency"],
                    currency,
                    base_version,
                    len(prices),
                    manifest_digest,
                    now,
                    bar_id,
                    claim,
                ),
            ),
            (
                "UPDATE bars SET currency = ?, price_exponent_mode = 'minor_units', "
                "price_reentry_pending = 0, price_reentry_at = ?, updated_at = ? "
                "WHERE id = ? AND price_reentry_at = ?",
                (currency, now, now, bar_id, claim),
            ),
        ]
    )
    await db.batch(statements)

    event = await db.fetch_one(
        "SELECT id, new_menu_version FROM price_reentry_events WHERE id = ? AND bar_id = ?",
        (event_id, bar_id),
    )
    if event is None:
        return JSONResponse(
            {"detail": "Menu changed during price re-entry; refresh and retry"},
            status_code=409,
        )
    updated_bar = await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled, price_exponent_mode, "
        "price_reentry_pending, price_reentry_at, menu_version FROM bars WHERE id = ?",
        (bar_id,),
    )
    assert updated_bar is not None
    return JSONResponse(
        _admin_bar_json(
            {**updated_bar, "menu_version": event["new_menu_version"]},
            request,
            menu_digest=manifest_digest,
            table_count=await _bar_table_count(db, bar_id),
        )
    )


@router.get("/tables")
async def list_admin_tables(request: Request, db: DbSession) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    rows = await db.fetch_all(
        f"SELECT {TABLE_COLUMNS} FROM tables WHERE bar_id = ? "
        "ORDER BY label COLLATE NOCASE ASC, id ASC",
        (user["bar_id"],),
    )
    return JSONResponse({"tables": [_table_json(row) for row in rows]})


@router.post("/tables", dependencies=[Depends(reject_non_utf8_json)])
async def create_admin_table(
    payload: TableCreateRequest, request: Request, db: DbSession
) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    supplied = payload.model_dump(exclude_unset=True)
    if "label" not in supplied:
        return JSONResponse(
            {"detail": f"Table label must be 1-{TABLE_LABEL_MAX} characters"},
            status_code=422,
        )
    label, error = _clean_table_label(supplied["label"])
    if error is not None:
        return error
    assert label is not None
    is_active = True
    if "is_active" in supplied:
        cleaned, error = _clean_is_active(supplied["is_active"])
        if error is not None:
            return error
        assert cleaned is not None
        is_active = cleaned

    bar_id = user["bar_id"]
    if await _table_label_exists(db, bar_id, label):
        return JSONResponse({"detail": "Table label already exists"}, status_code=409)

    table_id = uuid4().hex
    now = utc_now()
    for attempt in range(3):
        qr_token = _generate_table_qr_token()
        try:
            await db.execute(
                "INSERT INTO tables (id, bar_id, label, qr_token, is_active, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (table_id, bar_id, label, qr_token, int(is_active), now, now),
            )
            break
        except Exception:
            if await _table_label_exists(db, bar_id, label):
                return JSONResponse(
                    {"detail": "Table label already exists"}, status_code=409
                )
            if attempt == 2:
                raise
    row = await _fetch_admin_table(db, bar_id, table_id)
    assert row is not None
    return JSONResponse({"table": _table_json(row)}, status_code=201)


@router.patch("/tables/{table_id}", dependencies=[Depends(reject_non_utf8_json)])
async def update_admin_table(
    table_id: str,
    payload: TableUpdateRequest,
    request: Request,
    db: DbSession,
) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    bar_id = user["bar_id"]
    row = await _fetch_admin_table(db, bar_id, table_id)
    if row is None:
        return JSONResponse({"detail": "Table not found"}, status_code=404)
    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return JSONResponse({"detail": "No fields to update"}, status_code=422)
    changes: dict[str, Any] = {}
    if "label" in updates:
        label, error = _clean_table_label(updates["label"])
        if error is not None:
            return error
        assert label is not None
        if label != row["label"] and await _table_label_exists(
            db, bar_id, label, exclude_id=table_id
        ):
            return JSONResponse(
                {"detail": "Table label already exists"}, status_code=409
            )
        changes["label"] = label
    if "is_active" in updates:
        is_active, error = _clean_is_active(updates["is_active"])
        if error is not None:
            return error
        assert is_active is not None
        changes["is_active"] = int(is_active)

    deactivating = changes.get("is_active") == 0
    if deactivating and row["is_active"] and await _table_has_active_orders(
        db, bar_id, table_id
    ):
        return JSONResponse({"detail": "Table has active orders"}, status_code=409)

    now = utc_now()
    guard_params: tuple[Any, ...] = (
        ACTIVE_TABLE_ORDER_STATUSES if deactivating else ()
    )
    guard_sql = ACTIVE_TABLE_ORDER_GUARD if deactivating else ""
    label_guard_sql = (
        f" AND (is_active = 0 OR {ACTIVE_TABLE_ORDER_PREDICATE})"
        if deactivating
        else ""
    )
    statements: list[tuple[str, tuple[Any, ...]]] = []
    if "label" in changes:
        statements.append(
            (
                "UPDATE tables SET label = ?, updated_at = ? WHERE id = ? AND bar_id = ?"
                + label_guard_sql,
                (changes["label"], now, table_id, bar_id, *guard_params),
            )
        )
    active_index: int | None = None
    if "is_active" in changes:
        active_index = len(statements)
        statements.append(
            (
                "UPDATE tables SET is_active = ?, updated_at = ? "
                "WHERE id = ? AND bar_id = ? AND is_active != ?" + guard_sql,
                (
                    changes["is_active"],
                    now,
                    table_id,
                    bar_id,
                    changes["is_active"],
                    *guard_params,
                ),
            )
        )
    try:
        counts = await db.batch_changes(statements)
    except Exception:
        if "label" in changes and await _table_label_exists(
            db, bar_id, changes["label"], exclude_id=table_id
        ):
            return JSONResponse(
                {"detail": "Table label already exists"}, status_code=409
            )
        raise
    if active_index is not None:
        if counts[active_index] == 1:
            _audit_table_event(
                "table_activated" if changes["is_active"] else "table_deactivated",
                bar_id=bar_id,
                table_id=table_id,
                actor_admin_id=user["id"],
            )
        elif deactivating and await _table_is_active(db, bar_id, table_id):
            return JSONResponse({"detail": "Table has active orders"}, status_code=409)
    updated = await _fetch_admin_table(db, bar_id, table_id)
    assert updated is not None
    return JSONResponse({"table": _table_json(updated)})


@router.delete("/tables/{table_id}")
async def deactivate_admin_table(
    table_id: str, request: Request, db: DbSession
) -> Response:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    bar_id = user["bar_id"]
    row = await _fetch_admin_table(db, bar_id, table_id)
    if row is None:
        return JSONResponse({"detail": "Table not found"}, status_code=404)
    if row["is_active"] and await _table_has_active_orders(db, bar_id, table_id):
        return JSONResponse({"detail": "Table has active orders"}, status_code=409)
    changed = await db.execute(
        "UPDATE tables SET is_active = 0, updated_at = ? "
        "WHERE id = ? AND bar_id = ? AND is_active = 1" + ACTIVE_TABLE_ORDER_GUARD,
        (utc_now(), table_id, bar_id, *ACTIVE_TABLE_ORDER_STATUSES),
    )
    if changed == 1:
        _audit_table_event(
            "table_deactivated",
            bar_id=bar_id,
            table_id=table_id,
            actor_admin_id=user["id"],
        )
    elif await _table_is_active(db, bar_id, table_id):
        return JSONResponse({"detail": "Table has active orders"}, status_code=409)
    return Response(status_code=204)


def _qr_filename(label: str, extension: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip("._-") or "table"
    return f"table-{slug}-qr.{extension}"


@router.get("/tables/{table_id}/qr")
async def admin_table_qr(
    table_id: str,
    request: Request,
    db: DbSession,
    qr_format: Literal["json", "svg", "png"] = Query("json", alias="format"),
    download: bool = False,
) -> Response:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    row = await _fetch_admin_table(db, user["bar_id"], table_id)
    if row is None:
        return JSONResponse({"detail": "Table not found"}, status_code=404)
    if not row["is_active"]:
        return JSONResponse({"detail": "Table is inactive"}, status_code=409)
    try:
        url = table_qr_url(resolve_public_base_url(request), row["qr_token"])
        svg = "" if qr_format == "png" else qr_svg(url, label=row["label"])
        png = qr_png(url) if qr_format == "png" else b""
    except QrEncodeError:
        return JSONResponse({"detail": "Table QR URL is too long"}, status_code=422)
    except ValueError:
        return JSONResponse(
            {"detail": "Public base URL is not configured"}, status_code=500
        )
    if qr_format == "json":
        return JSONResponse(
            {
                "table": {
                    "id": row["id"],
                    "label": row["label"],
                    "is_active": True,
                },
                "url": url,
                "svg": svg,
            },
            headers={"Cache-Control": "no-store"},
        )
    disposition = "attachment" if download else "inline"
    filename = _qr_filename(row["label"], qr_format)
    headers = {
        "Content-Disposition": f'{disposition}; filename="{filename}"',
        "Cache-Control": "no-store",
    }
    if qr_format == "svg":
        return Response(
            content=svg, media_type="image/svg+xml", headers=headers
        )
    return Response(content=png, media_type="image/png", headers=headers)


@router.post("/tables/{table_id}/qr/rotate")
async def rotate_admin_table_qr(
    table_id: str, request: Request, db: DbSession
) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    bar_id = user["bar_id"]
    row = await _fetch_admin_table(db, bar_id, table_id)
    if row is None:
        return JSONResponse({"detail": "Table not found"}, status_code=404)
    if not row["is_active"]:
        return JSONResponse({"detail": "Table is inactive"}, status_code=409)
    if await _table_has_active_orders(db, bar_id, table_id):
        return JSONResponse({"detail": "Table has active orders"}, status_code=409)
    updated: dict[str, Any] | None = None
    for attempt in range(3):
        qr_token = _generate_table_qr_token()
        try:
            changed = await db.execute(
                "UPDATE tables SET qr_token = ?, updated_at = ? "
                "WHERE id = ? AND bar_id = ? AND is_active = 1"
                + ACTIVE_TABLE_ORDER_GUARD,
                (qr_token, utc_now(), table_id, bar_id, *ACTIVE_TABLE_ORDER_STATUSES),
            )
            if changed == 0:
                if await _table_is_active(db, bar_id, table_id):
                    return JSONResponse(
                        {"detail": "Table has active orders"}, status_code=409
                    )
                return JSONResponse({"detail": "Table is inactive"}, status_code=409)
            updated = await _fetch_admin_table(db, bar_id, table_id)
            break
        except Exception:
            if attempt == 2:
                raise
    assert updated is not None
    _audit_table_event(
        "table_qr_rotated",
        bar_id=bar_id,
        table_id=table_id,
        actor_admin_id=user["id"],
    )
    return JSONResponse({"table": _table_json(updated)})


@router.post("/shift-codes", dependencies=[Depends(reject_non_utf8_json)])
async def create_shift_code(
    payload: ShiftCodeCreateRequest, request: Request, db: DbSession
) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error

    if not isinstance(payload.role, str) or payload.role not in STAFF_ROLES:
        return JSONResponse({"detail": "Role must be bartender or server"}, status_code=422)
    label = payload.label.strip()
    if len(label) > 80 or not is_utf8_encodable(label):
        return JSONResponse({"detail": "Label must be 0-80 characters"}, status_code=422)
    if payload.expires_at is not None and (
        not isinstance(payload.expires_at, str)
        or not _is_valid_future_timestamp(payload.expires_at)
    ):
        return JSONResponse(
            {"detail": "Expires at must be a future UTC timestamp"}, status_code=422
        )

    code = generate_shift_code()
    shift_code_id = uuid4().hex
    now = utc_now()
    await db.execute(
        "INSERT INTO shift_codes (id, bar_id, code_hash, label, role, created_by, created_at, "
        "expires_at, revoked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",
        (
            shift_code_id,
            user["bar_id"],
            hash_shift_code(code),
            label,
            payload.role,
            user["id"],
            now,
            payload.expires_at,
        ),
    )
    shift_code = {
        "id": shift_code_id,
        "label": label,
        "role": payload.role,
        "created_at": now,
        "expires_at": payload.expires_at,
        "revoked_at": None,
    }
    return JSONResponse({"shift_code": shift_code, "code": code}, status_code=201)


@router.get("/shift-codes")
async def list_shift_codes(request: Request, db: DbSession) -> JSONResponse:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    rows = await db.fetch_all(
        "SELECT id, label, role, created_at, expires_at, revoked_at FROM shift_codes "
        "WHERE bar_id = ? ORDER BY created_at DESC, id DESC",
        (user["bar_id"],),
    )
    return JSONResponse({"shift_codes": [_shift_code_json(row) for row in rows]})


def _parse_date_bound(value: str, *, end_of_day: bool) -> str | None:
    """Normalize a date (YYYY-MM-DD) or UTC timestamp bound; None if malformed."""
    if _DATE_RE.fullmatch(value):
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            return None
        return value + ("T23:59:59Z" if end_of_day else "T00:00:00Z")
    if _EXPIRES_RE.fullmatch(value):
        try:
            datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            return None
        return value
    return None


@router.get("/payment-reviews")
async def list_admin_payment_reviews(
    user: Annotated[dict[str, Any], Depends(_require_admin)],
    db: DbSession,
    status: ReviewStatus | None = None,
) -> JSONResponse:
    reviews = await fetch_payment_reviews(db, user["bar_id"], status=status)
    return JSONResponse(
        {"payment_reviews": [_payment_review_json(review) for review in reviews]}
    )


@router.patch("/payment-reviews/{review_id}", dependencies=[Depends(reject_non_utf8_json)])
async def update_admin_payment_review(
    review_id: str,
    payload: PaymentReviewUpdateRequest,
    user: Annotated[dict[str, Any], Depends(_require_admin)],
    db: DbSession,
) -> JSONResponse:
    resolution_status = payload.resolution_status
    if not isinstance(resolution_status, str) or resolution_status not in (
        "resolved",
        "ignored",
    ):
        return JSONResponse(
            {"detail": "resolution_status must be resolved or ignored"},
            status_code=422,
        )
    review = await resolve_payment_review(db, user["bar_id"], review_id, resolution_status)
    if review is None:
        return JSONResponse({"detail": "Payment review not found"}, status_code=404)
    return JSONResponse(_payment_review_json(review))


@router.get("/orders")
async def list_admin_orders(
    user: Annotated[dict[str, Any], Depends(_require_admin)],
    db: DbSession,
    status: OrderStatus | None = None,
    table_id: str | None = Query(default=None, max_length=100),
    guest_name: str | None = Query(default=None, max_length=100),
    start: str | None = None,
    end: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=2**63 - 1),
) -> JSONResponse:
    start_bound = _parse_date_bound(start, end_of_day=False) if start is not None else None
    if start is not None and start_bound is None:
        return JSONResponse({"detail": "Invalid start date"}, status_code=422)
    end_bound = _parse_date_bound(end, end_of_day=True) if end is not None else None
    if end is not None and end_bound is None:
        return JSONResponse({"detail": "Invalid end date"}, status_code=422)
    if start_bound is not None and end_bound is not None and start_bound > end_bound:
        return JSONResponse({"detail": "start must be before end"}, status_code=422)

    where = ["o.bar_id = ?"]
    params: list[Any] = [user["bar_id"]]
    if status is not None:
        where.append("o.status = ?")
        params.append(status)
    if table_id is not None:
        if table_id in ("walkup", "unassigned"):
            where.append("o.table_id IS NULL")
        else:
            where.append("o.table_id = ?")
            params.append(table_id)
    guest_term = guest_name.strip() if guest_name is not None else ""
    if guest_term:
        where.append("instr(LOWER(o.guest_name), LOWER(?)) > 0")
        params.append(guest_term)
    if start_bound is not None:
        where.append("o.created_at >= ?")
        params.append(start_bound)
    if end_bound is not None:
        where.append("o.created_at <= ?")
        params.append(end_bound)
    where_sql = " AND ".join(where)

    count_row = await db.fetch_one(
        f"SELECT COUNT(*) AS total FROM orders o WHERE {where_sql}", tuple(params)
    )
    total = count_row["total"] if count_row is not None else 0
    # Fetch the page and its items in a single statement so the page cannot drift
    # between queries, and the bound-parameter count stays well under D1's 100 cap.
    rows = await db.fetch_all(
        "SELECT p.id, p.guest_name, p.status, p.payment_status, p.total_cents, "
        "p.currency, p.price_exponent_mode, p.note, "
        "p.table_id, p.table_label, "
        "p.created_at, p.updated_at, oi.id AS item_id, oi.drink_id, oi.drink_name, "
        "oi.unit_price_cents, oi.quantity, oi.note AS item_note "
        f"FROM (SELECT o.id, o.guest_name, o.status, o.payment_status, o.total_cents, "
        "COALESCE(o.currency, (SELECT b.currency FROM bars b WHERE b.id = o.bar_id)) "
        "AS currency, "
        "COALESCE(o.price_exponent_mode, 'legacy_100') AS price_exponent_mode, "
        "o.table_id, "
        "(SELECT t.label FROM tables t WHERE t.id = o.table_id) AS table_label, "
        f"o.note, o.created_at, o.updated_at, o.rowid AS order_seq "
        f"FROM orders o WHERE {where_sql} "
        "ORDER BY o.created_at DESC, o.rowid DESC LIMIT ? OFFSET ?) p "
        "JOIN orders o ON o.id = p.id AND o.bar_id = ? "
        "LEFT JOIN order_items oi ON oi.order_id = p.id "
        "ORDER BY p.created_at DESC, p.order_seq DESC, oi.rowid ASC",
        (*params, limit, offset, user["bar_id"]),
    )

    orders_by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        order = orders_by_id.get(row["id"])
        if order is None:
            order = {
                "id": row["id"],
                "guest_name": row["guest_name"],
                "status": row["status"],
                "payment_status": row["payment_status"],
                "total_cents": row["total_cents"],
                "currency": row["currency"],
                "price_exponent_mode": row["price_exponent_mode"] or "legacy_100",
                "table_id": row["table_id"],
                "table_label": row["table_label"],
                "payment_state": None,
                "checkout_url": None,
                "expires_at": None,
                "payment_action": None,
                "note": row["note"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "items": [],
            }
            orders_by_id[row["id"]] = order
        if row["item_id"] is not None:
            order["items"].append(
                {
                    "id": row["item_id"],
                    "drink_id": row["drink_id"],
                    "drink_name": row["drink_name"],
                    "unit_price_cents": row["unit_price_cents"],
                    "quantity": row["quantity"],
                    "note": row["item_note"],
                }
            )

    payment_states = await fetch_order_payment_states(
        db, user["bar_id"], list(orders_by_id)
    )
    for order_id, state in payment_states.items():
        order = orders_by_id.get(order_id)
        if order is not None:
            order.update(state)

    payment_actions = await fetch_latest_payment_actions(
        db, user["bar_id"], list(orders_by_id)
    )
    for order_id, action in payment_actions.items():
        order = orders_by_id.get(order_id)
        if order is not None:
            order["payment_action"] = action

    return JSONResponse(
        {
            "orders": list(orders_by_id.values()),
            "total": total,
            "limit": limit,
            "offset": offset,
        }
    )


@router.delete("/shift-codes/{shift_code_id}")
async def revoke_shift_code(shift_code_id: str, request: Request, db: DbSession) -> Response:
    user, error = await _admin_user(request, db)
    if error is not None:
        return error
    row = await db.fetch_one(
        "SELECT id, revoked_at FROM shift_codes WHERE id = ? AND bar_id = ?",
        (shift_code_id, user["bar_id"]),
    )
    if row is None:
        return JSONResponse({"detail": "Shift code not found"}, status_code=404)
    if row["revoked_at"] is None:
        await db.execute(
            "UPDATE shift_codes SET revoked_at = ? WHERE id = ? AND bar_id = ?",
            (utc_now(), shift_code_id, user["bar_id"]),
        )
    return Response(status_code=204)
