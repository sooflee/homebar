"""Public / guest routes: `/api/bars/*` — public menu, guest orders, guest order status
(issues #2, #3, #4, #8).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

import payments
from auth import is_utf8_encodable
from checkout import create_or_reuse_checkout_session
from deps import DbSession
from error_store import (
    allow_client_error_report,
    allow_guest_order,
    allow_public_event_write,
    client_ip,
    local_e2e_rate_limits_disabled,
    prune_bar_scoped_table,
    prune_error_table,
)
from menu import (
    fetch_bar_by_id,
    fetch_bar_by_slug,
    fetch_public_menu,
    fetch_public_menu_for_bar,
    fetch_table_by_qr_token,
)
from payments import fetch_order_payment_states
from release import normalize_release, release_id

router = APIRouter(prefix="/api/bars", tags=["public"])

RECENT_ORDERS_LIMIT = 20
FUNNEL_RATE_WINDOW_SECONDS = 60
FUNNEL_RATE_MAX_PER_SCOPE_EVENT = 60
FUNNEL_RATE_MAX_PER_CLIENT_PER_EVENT = 10
FEEDBACK_RATE_WINDOW_SECONDS = 600
FEEDBACK_RATE_MAX_PER_BAR = 5
FEEDBACK_RATE_MAX_PER_CLIENT_PER_BAR = 2
TABLE_ACCESS_RATE_WINDOW_SECONDS = 60
# The guest orders page polls every 3 s (~20 requests/min per active device), and many
# tables/devices behind restaurant Wi-Fi share one NAT IP. Keep the caps high enough for
# ~30 devices at one table and ~180 devices per shared IP while still bounding probing.
TABLE_ACCESS_RATE_MAX_PER_IP = 3600
TABLE_TOKEN_RATE_MAX_PER_IP = 600

TrimmedToken = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
TrimmedShort = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
TrimmedNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
TrimmedItemNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
OptionalBarSlug = Annotated[
    str | None, StringConstraints(strip_whitespace=True, max_length=100)
]

GUEST_TOKEN_RE = re.compile(r"guest_token=[^&\s\"']*", re.IGNORECASE)
TABLE_ROUTE_TOKEN_RE = re.compile(r"(/t/)([^/?#\s\"']+)")
TABLE_API_TOKEN_RE = re.compile(r"(/api/bars/_tables/)([^/?#\s\"']+)")
CLIENT_ERROR_LOGGER = logging.getLogger("homebar.client_errors")
ROUTE_RE = re.compile(r"/[A-Za-z0-9._~%/-]*")
ERROR_NAME_RE = re.compile(r"[A-Za-z0-9_.$: -]+")
RELEASE_RE = re.compile(r"dev|[0-9a-fA-F]{7,40}")
ERROR_MESSAGE_MAX_LEN = 500


def _contains_non_utf8(value: Any) -> bool:
    if isinstance(value, str):
        return not is_utf8_encodable(value)
    if isinstance(value, dict):
        return any(
            _contains_non_utf8(key) or _contains_non_utf8(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_non_utf8(item) for item in value)
    return False


MAX_JSON_BODY_BYTES = 64 * 1024
MAX_JSON_NESTING_DEPTH = 32


def _json_too_deep(value: Any) -> bool:
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        if depth > MAX_JSON_NESTING_DEPTH:
            return True
        if isinstance(item, dict):
            stack.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, depth + 1) for child in item)
    return False


async def _check_json_body(request: Request, *, reject_non_utf8: bool) -> None:
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > MAX_JSON_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Request body too large")
    try:
        body = await request.body()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid request body") from exc
    if len(body) > MAX_JSON_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Request body too large")
    if not body:
        return None
    try:
        payload = json.loads(body)
        if _json_too_deep(payload):
            raise HTTPException(status_code=400, detail="JSON nesting too deep")
        if reject_non_utf8 and _contains_non_utf8(payload):
            raise HTTPException(status_code=422, detail="Invalid UTF-8 string")
    except HTTPException:
        raise
    except RecursionError as exc:
        raise HTTPException(status_code=400, detail="JSON nesting too deep") from exc
    except ValueError:
        return None


async def reject_non_utf8_json(request: Request) -> None:
    await _check_json_body(request, reject_non_utf8=True)


async def reject_unsafe_json(request: Request) -> None:
    await _check_json_body(request, reject_non_utf8=False)


def _clean_error_message(value: str) -> str:
    text = "".join(ch if ch.isprintable() else " " for ch in value.strip())
    return text.strip()


class ClientErrorReport(BaseModel):
    route: str
    error_name: str
    error_message: str = ""
    bar_slug: OptionalBarSlug = None
    release: str = ""

    @field_validator("route", mode="before")
    @classmethod
    def _validate_route(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("route must be a string")
        raw = value.strip()
        if not raw.startswith("/"):
            raise ValueError("invalid route")
        path = _sanitize_route(raw)
        if not 1 <= len(path) <= 200 or not ROUTE_RE.fullmatch(path):
            raise ValueError("invalid route")
        return path

    @field_validator("error_name", mode="before")
    @classmethod
    def _validate_error_name(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("error_name must be a string")
        name = value.strip()
        if not 1 <= len(name) <= 100 or not ERROR_NAME_RE.fullmatch(name):
            raise ValueError("invalid error_name")
        return name

    @field_validator("error_message", mode="before")
    @classmethod
    def _validate_error_message(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("error_message must be a string")
        message = _clean_error_message(value)
        if len(message) > ERROR_MESSAGE_MAX_LEN:
            raise ValueError("error_message is too long")
        return message

    @field_validator("release", mode="before")
    @classmethod
    def _validate_release(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("release must be a string")
        text = value.strip()
        if text and not RELEASE_RE.fullmatch(text):
            raise ValueError("invalid release")
        return normalize_release(text)


class FunnelEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: Literal["menu_viewed", "cart_opened", "order_placed", "orders_viewed"]
    bar_slug: OptionalBarSlug = None


class OrderItemIn(BaseModel):
    drink_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    quantity: int = Field(ge=1, le=99)
    note: TrimmedItemNote = ""


class FeedbackCreate(BaseModel):
    kind: Literal["bug", "idea"] = "bug"
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]


class OrderCreate(BaseModel):
    guest_token: TrimmedToken
    guest_name: TrimmedShort = ""
    note: TrimmedNote = ""
    items: list[OrderItemIn] = Field(min_length=1, max_length=100)


class OrderCheckoutIn(BaseModel):
    guest_token: TrimmedToken


def _sanitize_route(route: str) -> str:
    path = route.split("?", 1)[0].split("#", 1)[0].strip()
    return path or "/"


def _redact_guest_token(message: str) -> str:
    return GUEST_TOKEN_RE.sub("guest_token=[redacted]", message)


def _redact_table_tokens(text: str) -> str:
    text = TABLE_ROUTE_TOKEN_RE.sub(r"\1[redacted]", text)
    return TABLE_API_TOKEN_RE.sub(r"\1[redacted]", text)


@router.post("/client-errors", status_code=202, dependencies=[Depends(reject_non_utf8_json)])
async def report_client_error(
    payload: ClientErrorReport, request: Request, db: DbSession
) -> JSONResponse:
    if not await allow_client_error_report(db, client_ip(request)):
        return JSONResponse(
            {"detail": "Too many error reports"},
            status_code=429,
            headers={"Retry-After": "60"},
        )

    bar_id: str | None = None
    if payload.bar_slug:
        bar = await fetch_bar_by_slug(db, payload.bar_slug)
        if bar is not None:
            bar_id = bar["id"]

    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    error_id = uuid4().hex
    route = _redact_table_tokens(_sanitize_route(payload.route))
    error_message = _redact_table_tokens(_redact_guest_token(payload.error_message))
    release = payload.release or release_id(request)
    await db.execute(
        "INSERT INTO client_errors (id, bar_id, route, error_name, error_message, "
        "release, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (error_id, bar_id, route, payload.error_name, error_message, release, now),
    )
    await prune_error_table(db, "client_errors")

    record = {
        "id": error_id,
        "bar_id": bar_id,
        "route": route,
        "error_name": payload.error_name,
        "error_message": error_message,
        "release": release,
        "created_at": now,
    }
    CLIENT_ERROR_LOGGER.warning(
        "client_error %s", json.dumps(record, sort_keys=True, separators=(",", ":"))
    )
    return JSONResponse({"id": error_id}, status_code=202)


@router.post("/funnel-events", status_code=202, dependencies=[Depends(reject_non_utf8_json)])
async def record_funnel_event(
    payload: FunnelEventIn, request: Request, db: DbSession
) -> JSONResponse:
    bar_id: str | None = None
    if payload.bar_slug:
        bar = await fetch_bar_by_slug(db, payload.bar_slug)
        if bar is not None:
            bar_id = bar["id"]

    current = datetime.now(UTC)
    now = current.strftime("%Y-%m-%dT%H:%M:%SZ")
    if not local_e2e_rate_limits_disabled():
        allowed = await allow_public_event_write(
            db,
            scope="funnel",
            bar_id=bar_id,
            event=payload.event,
            client_ip=client_ip(request),
            limit=FUNNEL_RATE_MAX_PER_CLIENT_PER_EVENT,
            window_seconds=FUNNEL_RATE_WINDOW_SECONDS,
            now=current,
        )
        if not allowed:
            return JSONResponse({"detail": "Too many requests"}, status_code=429)
        cutoff = (current - timedelta(seconds=FUNNEL_RATE_WINDOW_SECONDS)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        if bar_id is None:
            row = await db.fetch_one(
                "SELECT COUNT(*) AS count FROM funnel_events "
                "WHERE bar_id IS NULL AND event = ? AND created_at >= ?",
                (payload.event, cutoff),
            )
        else:
            row = await db.fetch_one(
                "SELECT COUNT(*) AS count FROM funnel_events "
                "WHERE bar_id = ? AND event = ? AND created_at >= ?",
                (bar_id, payload.event, cutoff),
            )
        if row is not None and row["count"] >= FUNNEL_RATE_MAX_PER_SCOPE_EVENT:
            return JSONResponse({"detail": "Too many requests"}, status_code=429)

    event_id = uuid4().hex
    await db.execute(
        "INSERT INTO funnel_events (id, bar_id, event, created_at) VALUES (?, ?, ?, ?)",
        (event_id, bar_id, payload.event, now),
    )
    await prune_bar_scoped_table(db, "funnel_events", bar_id=bar_id, now=current)
    return JSONResponse({"id": event_id}, status_code=202)


QR_TOKEN_MAX_LEN = 100


def _normalize_qr_token(value: str) -> str | None:
    token = value.strip()
    if not token or len(token) > QR_TOKEN_MAX_LEN:
        return None
    return token


def _table_rate_limited() -> JSONResponse:
    return JSONResponse(
        {"detail": "Too many requests"},
        status_code=429,
        headers={"Retry-After": str(TABLE_ACCESS_RATE_WINDOW_SECONDS)},
    )


async def _allow_table_ip(db: DbSession, request: Request) -> JSONResponse | None:
    """Shared per-IP cap, checked and counted before any per-token bucket row exists."""
    allowed = await allow_public_event_write(
        db,
        scope="table_access",
        bar_id=None,
        event="ip",
        client_ip=client_ip(request),
        limit=TABLE_ACCESS_RATE_MAX_PER_IP,
        window_seconds=TABLE_ACCESS_RATE_WINDOW_SECONDS,
    )
    return None if allowed else _table_rate_limited()


async def _allow_table_token(
    db: DbSession, request: Request, qr_token: str
) -> JSONResponse | None:
    """Per-IP+token cap keyed on the normalized token of a real table.

    Only existing table tokens are counted, so attacker-chosen token strings cannot grow
    the shared rate-limit table or evict other active buckets via its global row cap.
    """
    token_hash = hashlib.sha256(qr_token.encode("utf-8")).hexdigest()
    allowed = await allow_public_event_write(
        db,
        scope="table_access",
        bar_id=None,
        event=f"token:{token_hash}",
        client_ip=client_ip(request),
        limit=TABLE_TOKEN_RATE_MAX_PER_IP,
        window_seconds=TABLE_ACCESS_RATE_WINDOW_SECONDS,
    )
    return None if allowed else _table_rate_limited()


async def _resolve_table(
    db: DbSession, request: Request, qr_token: str
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    limited = await _allow_table_ip(db, request)
    if limited is not None:
        return None, limited
    token = _normalize_qr_token(qr_token)
    if token is None:
        return None, JSONResponse({"detail": "Table not found"}, status_code=404)
    table = await fetch_table_by_qr_token(db, token)
    if table is None or not hmac.compare_digest(str(table.get("qr_token") or ""), token):
        return None, JSONResponse({"detail": "Table not found"}, status_code=404)
    token_limited = await _allow_table_token(db, request, token)
    if token_limited is not None:
        return None, token_limited
    if not table["is_active"]:
        return None, JSONResponse({"detail": "Table is unavailable"}, status_code=410)
    return table, None


# Table routes live under `/_tables` because bar slugs cannot contain `_`, so a bar whose
# slug is `tables` still reaches `/{slug}/orders` instead of being shadowed here.
@router.get("/_tables/{qr_token}")
async def public_table_menu(qr_token: str, request: Request, db: DbSession) -> JSONResponse:
    table, error = await _resolve_table(db, request, qr_token)
    if error is not None:
        return error
    assert table is not None
    bar = await fetch_bar_by_id(db, table["bar_id"])
    if bar is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    menu = await fetch_public_menu_for_bar(db, bar)
    menu["table"] = {"id": table["id"], "label": table["label"]}
    return JSONResponse(menu)


@router.post(
    "/_tables/{qr_token}/orders",
    status_code=201,
    dependencies=[Depends(reject_non_utf8_json)],
)
async def create_table_order(
    qr_token: str, payload: OrderCreate, request: Request, db: DbSession
) -> JSONResponse:
    table, error = await _resolve_table(db, request, qr_token)
    if error is not None:
        return error
    assert table is not None
    bar = await fetch_bar_by_id(db, table["bar_id"])
    if bar is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    if not await allow_guest_order(db, bar["id"], client_ip(request), payload.guest_token):
        return JSONResponse(
            {"detail": "Too many requests"},
            status_code=429,
            headers={"Retry-After": "60"},
        )
    return await create_guest_order(db, bar["slug"], payload, bar=bar, table=table)


@router.get("/_tables/{qr_token}/orders")
async def list_table_guest_orders(
    qr_token: str, guest_token: str, request: Request, db: DbSession
) -> JSONResponse:
    invalid = _invalid_guest_token(guest_token)
    if invalid is not None:
        return invalid
    table, error = await _resolve_table(db, request, qr_token)
    if error is not None:
        return error
    assert table is not None
    orders = await fetch_guest_orders(
        db,
        table["bar_id"],
        guest_token.strip(),
        table_id=table["id"],
        table_session_epoch=table["session_epoch"],
    )
    return JSONResponse(
        {
            "orders": [
                await order_json(db, order, table["bar_id"]) for order in orders
            ]
        }
    )


@router.get("/_tables/{qr_token}/orders/{order_id}")
async def get_table_guest_order(
    qr_token: str, order_id: str, guest_token: str, request: Request, db: DbSession
) -> JSONResponse:
    invalid = _invalid_guest_token(guest_token)
    if invalid is not None:
        return invalid
    table, error = await _resolve_table(db, request, qr_token)
    if error is not None:
        return error
    assert table is not None
    order = await fetch_guest_order(
        db,
        table["bar_id"],
        order_id,
        guest_token.strip(),
        table_id=table["id"],
        table_session_epoch=table["session_epoch"],
    )
    if order is None:
        return JSONResponse({"detail": "Order not found"}, status_code=404)
    return JSONResponse(await order_json(db, order, table["bar_id"]))


@router.post(
    "/_tables/{qr_token}/orders/{order_id}/checkout-session",
    dependencies=[Depends(reject_non_utf8_json)],
)
async def create_table_guest_checkout_session(
    qr_token: str,
    order_id: str,
    payload: OrderCheckoutIn,
    request: Request,
    db: DbSession,
) -> JSONResponse:
    invalid = _invalid_guest_token(payload.guest_token)
    if invalid is not None:
        return invalid
    table, error = await _resolve_table(db, request, qr_token)
    if error is not None:
        return error
    assert table is not None
    guest_token = payload.guest_token.strip()
    order = await fetch_guest_order(
        db,
        table["bar_id"],
        order_id,
        guest_token,
        table_id=table["id"],
        table_session_epoch=table["session_epoch"],
    )
    if order is None:
        return JSONResponse({"detail": "Order not found"}, status_code=404)
    return await create_or_reuse_checkout_session(
        db,
        request,
        bar_id=table["bar_id"],
        order_id=order_id,
        rate_identity=f"guest:{guest_token}",
        guest_token=guest_token,
        table_binding=(str(table["id"]), int(table["session_epoch"]), str(table["qr_token"])),
    )


@router.get("/{slug}")
async def public_menu(slug: str, db: DbSession) -> JSONResponse:
    menu = await fetch_public_menu(db, slug)
    if menu is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    return JSONResponse(menu)


async def create_feedback_record(
    db: DbSession,
    bar_id: str,
    payload: FeedbackCreate,
    *,
    source: str,
    current: datetime | None = None,
) -> JSONResponse:
    feedback_id = uuid4().hex
    current = current or datetime.now(UTC)
    now = current.strftime("%Y-%m-%dT%H:%M:%SZ")
    await db.execute(
        "INSERT INTO feedback (id, bar_id, source, kind, message, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (feedback_id, bar_id, source, payload.kind, payload.message, now),
    )
    await prune_bar_scoped_table(db, "feedback", bar_id=bar_id, now=current)
    return JSONResponse(
        {
            "id": feedback_id,
            "bar_id": bar_id,
            "source": source,
            "kind": payload.kind,
            "message": payload.message,
            "created_at": now,
        },
        status_code=201,
    )


@router.post("/{slug}/feedback", status_code=201, dependencies=[Depends(reject_non_utf8_json)])
async def create_guest_feedback(
    slug: str, payload: FeedbackCreate, request: Request, db: DbSession
) -> JSONResponse:
    bar = await fetch_bar_by_slug(db, slug)
    if bar is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    current = datetime.now(UTC)
    if not local_e2e_rate_limits_disabled():
        allowed = await allow_public_event_write(
            db,
            scope="feedback",
            bar_id=bar["id"],
            event="feedback",
            client_ip=client_ip(request),
            limit=FEEDBACK_RATE_MAX_PER_CLIENT_PER_BAR,
            window_seconds=FEEDBACK_RATE_WINDOW_SECONDS,
            now=current,
        )
        if not allowed:
            return JSONResponse({"detail": "Too many requests"}, status_code=429)
        cutoff = (current - timedelta(seconds=FEEDBACK_RATE_WINDOW_SECONDS)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        row = await db.fetch_one(
            "SELECT COUNT(*) AS count FROM feedback "
            "WHERE bar_id = ? AND source = 'guest' AND created_at >= ?",
            (bar["id"], cutoff),
        )
        if row is not None and row["count"] >= FEEDBACK_RATE_MAX_PER_BAR:
            return JSONResponse({"detail": "Too many requests"}, status_code=429)
    return await create_feedback_record(
        db, bar["id"], payload, source="guest", current=current
    )


def _unavailable_drinks_detail(drinks: list[dict[str, Any]]) -> str:
    names = [drink["name"] for drink in drinks]
    if len(names) == 1:
        subject, verb = names[0], "is"
    elif len(names) == 2:
        subject, verb = f"{names[0]} and {names[1]}", "are"
    else:
        subject, verb = f"{', '.join(names[:-1])} and {names[-1]}", "are"
    return f"{subject} {verb} not available"


async def create_guest_order(
    db: DbSession,
    slug: str,
    payload: OrderCreate,
    *,
    actor_role: str = "guest",
    bar: dict[str, Any] | None = None,
    table: dict[str, Any] | None = None,
) -> JSONResponse:
    if bar is None:
        bar = await fetch_bar_by_slug(db, slug)
    if bar is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    table_id = (
        table["id"]
        if table is not None and table["bar_id"] == bar["id"]
        else None
    )
    table_label = table["label"] if table_id is not None else None

    resolved: list[tuple[OrderItemIn, dict[str, Any]]] = []
    unavailable: list[dict[str, Any]] = []
    unavailable_ids: set[str] = set()
    for item in payload.items:
        drink = await db.fetch_one(
            "SELECT id, name, price_cents, is_available FROM drinks "
            "WHERE id = ? AND bar_id = ?",
            (item.drink_id, bar["id"]),
        )
        if drink is None:
            return JSONResponse({"detail": "Drink not found"}, status_code=404)
        resolved.append((item, drink))
        if not drink["is_available"] and drink["id"] not in unavailable_ids:
            unavailable_ids.add(drink["id"])
            unavailable.append(drink)
    if unavailable:
        return JSONResponse(
            {
                "detail": _unavailable_drinks_detail(unavailable),
                "unavailable_drink_ids": [drink["id"] for drink in unavailable],
            },
            status_code=409,
        )

    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    order_id = uuid4().hex
    total_cents = sum(drink["price_cents"] * item.quantity for item, drink in resolved)
    if bar["payments_enabled"]:
        payment_status = "paid" if total_cents == 0 else "unpaid"
    else:
        payment_status = "not_required"

    if table_id is not None and table is not None and table.get("qr_token"):
        table_qr_token = str(table["qr_token"])
        order_statement: tuple[str, tuple[Any, ...]] = (
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, payment_status, "
            "total_cents, note, currency, price_exponent_mode, table_id, "
            "table_session_epoch, created_at, updated_at) "
            "SELECT ?, ?, ?, ?, 'pending', ?, ?, ?, b.currency, "
            "COALESCE(b.price_exponent_mode, 'legacy_100'), t.id, t.session_epoch, ?, ? "
            "FROM bars b JOIN tables t ON t.id = ? AND t.bar_id = b.id "
            "WHERE b.id = ? AND t.is_active = 1 AND t.qr_token = ?",
            (
                order_id,
                bar["id"],
                payload.guest_token,
                payload.guest_name,
                payment_status,
                total_cents,
                payload.note,
                now,
                now,
                table_id,
                bar["id"],
                table_qr_token,
            ),
        )
    else:
        order_statement = (
            "INSERT INTO orders (id, bar_id, guest_token, guest_name, status, payment_status, "
            "total_cents, note, currency, price_exponent_mode, table_id, "
            "table_session_epoch, created_at, updated_at) "
            "SELECT ?, ?, ?, ?, 'pending', ?, ?, ?, b.currency, "
            "COALESCE(b.price_exponent_mode, 'legacy_100'), ?, 0, ?, ? "
            "FROM bars b WHERE b.id = ?",
            (
                order_id,
                bar["id"],
                payload.guest_token,
                payload.guest_name,
                payment_status,
                total_cents,
                payload.note,
                table_id,
                now,
                now,
                bar["id"],
            ),
        )
    statements: list[tuple[str, tuple[Any, ...]]] = [order_statement]
    response_items = []
    for item, drink in resolved:
        item_id = uuid4().hex
        statements.append(
            (
                "INSERT INTO order_items (id, order_id, drink_id, drink_name, "
                "unit_price_cents, quantity, note) SELECT ?, ?, ?, ?, ?, ?, ? "
                "WHERE EXISTS (SELECT 1 FROM orders WHERE id = ? AND bar_id = ?)",
                (
                    item_id,
                    order_id,
                    drink["id"],
                    drink["name"],
                    drink["price_cents"],
                    item.quantity,
                    item.note,
                    order_id,
                    bar["id"],
                ),
            )
        )
        response_items.append(
            {
                "id": item_id,
                "drink_id": drink["id"],
                "drink_name": drink["name"],
                "unit_price_cents": drink["price_cents"],
                "quantity": item.quantity,
                "note": item.note,
            }
        )
    statements.append(
        (
            "INSERT INTO order_events (id, order_id, status, actor_role, created_at) "
            "SELECT ?, ?, 'pending', ?, ? "
            "WHERE EXISTS (SELECT 1 FROM orders WHERE id = ? AND bar_id = ?)",
            (uuid4().hex, order_id, actor_role, now, order_id, bar["id"]),
        )
    )
    await db.batch(statements)

    snapshot = await db.fetch_one(
        "SELECT currency, price_exponent_mode FROM orders WHERE id = ? AND bar_id = ?",
        (order_id, bar["id"]),
    )
    if table_id is not None and snapshot is None:
        return JSONResponse({"detail": "Table is unavailable"}, status_code=410)
    currency = (snapshot or {}).get("currency") or bar.get("currency") or "USD"
    price_exponent_mode = (
        (snapshot or {}).get("price_exponent_mode") or "legacy_100"
    )
    return JSONResponse(
        {
            "id": order_id,
            "guest_name": payload.guest_name,
            "status": "pending",
            "payment_status": payment_status,
            "total_cents": total_cents,
            "currency": currency,
            "price_exponent_mode": price_exponent_mode,
            "table_id": table_id,
            "table_label": table_label,
            "payment_state": None,
            "checkout_url": None,
            "expires_at": None,
            "note": payload.note,
            "created_at": now,
            "updated_at": now,
            "items": response_items,
        },
        status_code=201,
    )


@router.post("/payments/webhook")
async def payment_webhook(request: Request, db: DbSession) -> JSONResponse:
    return await payments.handle_webhook_request(db, request)


@router.post("/{slug}/orders", status_code=201, dependencies=[Depends(reject_non_utf8_json)])
async def create_order(
    slug: str, payload: OrderCreate, request: Request, db: DbSession
) -> JSONResponse:
    bar = await fetch_bar_by_slug(db, slug)
    if bar is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    if not await allow_guest_order(db, bar["id"], client_ip(request), payload.guest_token):
        return JSONResponse(
            {"detail": "Too many requests"},
            status_code=429,
            headers={"Retry-After": "60"},
        )
    return await create_guest_order(db, slug, payload, bar=bar)


@router.post(
    "/{slug}/orders/{order_id}/checkout-session",
    dependencies=[Depends(reject_non_utf8_json)],
)
async def create_guest_checkout_session(
    slug: str,
    order_id: str,
    payload: OrderCheckoutIn,
    request: Request,
    db: DbSession,
) -> JSONResponse:
    bar = await fetch_bar_by_slug(db, slug)
    if bar is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    return await create_or_reuse_checkout_session(
        db,
        request,
        bar_id=bar["id"],
        order_id=order_id,
        rate_identity=f"guest:{payload.guest_token}",
        guest_token=payload.guest_token,
    )


def _invalid_guest_token(guest_token: str) -> JSONResponse | None:
    token = guest_token.strip()
    if not token or len(token) > 100:
        return JSONResponse({"detail": "Invalid guest_token"}, status_code=422)
    return None


GUEST_ORDER_COLUMNS = (
    "o.id, o.guest_name, o.status, o.payment_status, o.total_cents, o.note, "
    "COALESCE(o.currency, (SELECT b.currency FROM bars b WHERE b.id = o.bar_id)) "
    "AS currency, "
    "COALESCE(o.price_exponent_mode, 'legacy_100') AS price_exponent_mode, "
    "o.table_id, t.label AS table_label, "
    "o.created_at, o.updated_at "
)


async def fetch_guest_order(
    db: DbSession,
    bar_id: str,
    order_id: str,
    guest_token: str,
    *,
    table_id: str | None = None,
    table_session_epoch: int | None = None,
) -> dict[str, Any] | None:
    sql = (
        f"SELECT {GUEST_ORDER_COLUMNS} FROM orders o "
        "LEFT JOIN tables t ON t.id = o.table_id "
        "WHERE o.id = ? AND o.bar_id = ? AND o.guest_token = ?"
    )
    params: list[Any] = [order_id, bar_id, guest_token]
    if table_id is not None:
        sql += " AND o.table_id = ?"
        params.append(table_id)
        if table_session_epoch is not None:
            sql += " AND o.table_session_epoch = ?"
            params.append(table_session_epoch)
    else:
        sql += " AND o.table_id IS NULL"
    return await db.fetch_one(sql, tuple(params))


async def fetch_guest_orders(
    db: DbSession,
    bar_id: str,
    guest_token: str,
    *,
    table_id: str | None = None,
    table_session_epoch: int | None = None,
) -> list[dict[str, Any]]:
    sql = (
        f"SELECT {GUEST_ORDER_COLUMNS} FROM orders o "
        "LEFT JOIN tables t ON t.id = o.table_id "
        "WHERE o.bar_id = ? AND o.guest_token = ?"
    )
    params: list[Any] = [bar_id, guest_token]
    if table_id is not None:
        sql += " AND o.table_id = ?"
        params.append(table_id)
        if table_session_epoch is not None:
            sql += " AND o.table_session_epoch = ?"
            params.append(table_session_epoch)
    else:
        sql += " AND o.table_id IS NULL"
    sql += " ORDER BY o.created_at DESC, o.rowid DESC LIMIT ?"
    params.append(RECENT_ORDERS_LIMIT)
    return await db.fetch_all(sql, tuple(params))


async def order_json(
    db: DbSession, order: dict[str, Any], bar_id: str
) -> dict[str, Any]:
    items = await db.fetch_all(
        "SELECT id, drink_id, drink_name, unit_price_cents, quantity, note "
        "FROM order_items WHERE order_id = ? ORDER BY rowid ASC",
        (order["id"],),
    )
    events = await db.fetch_all(
        "SELECT id, status, actor_role, created_at FROM order_events "
        "WHERE order_id = ? ORDER BY created_at ASC, rowid ASC",
        (order["id"],),
    )
    payment_state = (
        await fetch_order_payment_states(db, bar_id, [order["id"]])
    ).get(
        order["id"],
        {"payment_state": None, "checkout_url": None, "expires_at": None},
    )
    return {
        "id": order["id"],
        "guest_name": order["guest_name"],
        "status": order["status"],
        "payment_status": order["payment_status"],
        "total_cents": order["total_cents"],
        "currency": order["currency"],
        "price_exponent_mode": order["price_exponent_mode"] or "legacy_100",
        "table_id": order.get("table_id"),
        "table_label": order.get("table_label"),
        "payment_state": payment_state["payment_state"],
        "checkout_url": payment_state["checkout_url"],
        "expires_at": payment_state["expires_at"],
        "note": order["note"],
        "created_at": order["created_at"],
        "updated_at": order["updated_at"],
        "items": [
            {
                "id": item["id"],
                "drink_id": item["drink_id"],
                "drink_name": item["drink_name"],
                "unit_price_cents": item["unit_price_cents"],
                "quantity": item["quantity"],
                "note": item["note"],
            }
            for item in items
        ],
        "status_history": [
            {
                "id": event["id"],
                "status": event["status"],
                "actor_role": event["actor_role"],
                "created_at": event["created_at"],
            }
            for event in events
        ],
    }


@router.get("/{slug}/orders/{order_id}")
async def get_guest_order(
    slug: str, order_id: str, guest_token: str, db: DbSession
) -> JSONResponse:
    invalid = _invalid_guest_token(guest_token)
    if invalid is not None:
        return invalid
    bar = await fetch_bar_by_slug(db, slug)
    if bar is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    order = await fetch_guest_order(db, bar["id"], order_id, guest_token.strip())
    if order is None:
        return JSONResponse({"detail": "Order not found"}, status_code=404)
    return JSONResponse(await order_json(db, order, bar["id"]))


@router.get("/{slug}/orders")
async def list_guest_orders(slug: str, guest_token: str, db: DbSession) -> JSONResponse:
    invalid = _invalid_guest_token(guest_token)
    if invalid is not None:
        return invalid
    bar = await fetch_bar_by_slug(db, slug)
    if bar is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    orders = await fetch_guest_orders(db, bar["id"], guest_token.strip())
    return JSONResponse(
        {"orders": [await order_json(db, order, bar["id"]) for order in orders]}
    )
