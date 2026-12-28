"""Server-side payment state machine, provider configuration seam, and persistence helpers.

Worker-safe: uses only the ``Database`` protocol and stdlib/FastAPI (never ``sqlite3`` or
``local_db``) and raises FastAPI ``HTTPException`` so future routes can propagate them
directly. Provider configuration is resolved fail-closed from Worker bindings/process env;
secrets are never logged, returned, or exposed in provider ``repr``. Only the local/test
stub provider exists in this slice: no live charges, SDKs, or outbound provider calls.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import uuid4

from fastapi import HTTPException, Request

from auth import utc_now
from db import Database

PAYMENT_PROVIDER_ENV = "PAYMENT_PROVIDER"
PAYMENT_PROVIDER_SECRET_ENV = "PAYMENT_PROVIDER_SECRET"

MAX_WEBHOOK_BODY_BYTES = 64 * 1024
STRIPE_SIGNATURE_TOLERANCE_SECONDS = 300

_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_MAX_TIMESTAMP_DIGITS = 20


class ProviderError(RuntimeError):
    """Provider checkout failure.

    ``retryable=False`` (or a non-retryable HTTP 4xx ``status_code``) marks a definitive
    rejection; timeouts, connection errors, 5xx/429 and idempotency-in-progress 409s stay
    retryable/ambiguous so the checkout lease can re-drive with the same idempotency key.
    """

    def __init__(
        self,
        message: str = "Payment provider error",
        *,
        retryable: bool = True,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


class StripeWebhookError(ValueError):
    """Untrusted or malformed Stripe webhook input."""


class StripeWebhookConfigError(RuntimeError):
    """Missing or blank Stripe webhook signing secret."""


def _is_ascii_digits(value: str) -> bool:
    return bool(value) and value.isascii() and value.isdigit()


def _is_hex_digest(value: str) -> bool:
    return bool(value) and all(char in _HEX_DIGITS for char in value)


def _parse_signature_header(signature_header: object) -> tuple[int, list[str]]:
    """Parse a ``Stripe-Signature`` header into its timestamp and ``v1`` digests."""
    if not isinstance(signature_header, str) or not signature_header.strip():
        raise StripeWebhookError("Invalid Stripe signature header")
    timestamp: int | None = None
    signatures: list[str] = []
    for raw_entry in signature_header.split(","):
        entry = raw_entry.strip()
        if not entry or "=" not in entry:
            raise StripeWebhookError("Invalid Stripe signature header")
        key, _, value = entry.partition("=")
        key = key.strip()
        value = value.strip()
        if not key or not value:
            raise StripeWebhookError("Invalid Stripe signature header")
        if key == "t":
            if (
                timestamp is not None
                or not _is_ascii_digits(value)
                or len(value) > _MAX_TIMESTAMP_DIGITS
            ):
                raise StripeWebhookError("Invalid Stripe signature header")
            timestamp = int(value)
        elif key == "v1":
            if not _is_hex_digest(value):
                raise StripeWebhookError("Invalid Stripe signature header")
            signatures.append(value)
    if timestamp is None or not signatures:
        raise StripeWebhookError("Invalid Stripe signature header")
    return timestamp, signatures


def verify_stripe_signature(
    payload: bytes,
    signature_header: str | None,
    secret: str | None,
    *,
    tolerance_seconds: int = STRIPE_SIGNATURE_TOLERANCE_SECONDS,
    now: int | None = None,
) -> None:
    """Verify a Stripe ``Stripe-Signature`` header against raw request bytes.

    Fails closed with ``StripeWebhookConfigError`` for a missing/blank secret and
    ``StripeWebhookError`` for malformed headers, out-of-tolerance timestamps, or a
    signature mismatch. Error messages never include the secret, header, or payload.
    """
    if not isinstance(secret, str) or not secret.strip():
        raise StripeWebhookConfigError("Stripe webhook secret is not configured")
    if not isinstance(payload, (bytes, bytearray)):
        raise StripeWebhookError("Invalid Stripe webhook payload")
    if tolerance_seconds < 0:
        raise StripeWebhookError("Invalid Stripe signature tolerance")
    timestamp, signatures = _parse_signature_header(signature_header)
    current = int(time.time()) if now is None else now
    if timestamp < current - tolerance_seconds or timestamp > current + tolerance_seconds:
        raise StripeWebhookError("Stripe signature timestamp outside tolerance")
    expected = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode("ascii") + bytes(payload),
        hashlib.sha256,
    ).hexdigest()
    matched = False
    for candidate in signatures:
        matched |= hmac.compare_digest(expected, candidate.lower())
    if not matched:
        raise StripeWebhookError("Invalid Stripe signature")


def parse_stripe_event(
    payload: bytes,
    allowed_types: frozenset[str] | set[str],
    *,
    max_bytes: int = MAX_WEBHOOK_BODY_BYTES,
) -> dict[str, Any]:
    """Decode and validate an authenticated Stripe event payload.

    Callers must verify the signature on the raw bytes first (or use
    ``verify_and_parse_stripe_event``). Returns the parsed object unchanged.
    """
    if not isinstance(payload, (bytes, bytearray)):
        raise StripeWebhookError("Malformed Stripe webhook payload")
    raw = bytes(payload)
    if len(raw) > max_bytes:
        raise StripeWebhookError("Stripe webhook payload too large")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise StripeWebhookError("Malformed Stripe webhook payload") from None
    if not isinstance(parsed, dict):
        raise StripeWebhookError("Malformed Stripe webhook payload")
    event_id = parsed.get("id")
    event_type = parsed.get("type")
    if not isinstance(event_id, str) or not event_id.strip():
        raise StripeWebhookError("Invalid Stripe webhook event")
    if not isinstance(event_type, str) or not event_type.strip():
        raise StripeWebhookError("Invalid Stripe webhook event")
    if event_type not in allowed_types:
        raise StripeWebhookError("Unsupported Stripe webhook event")
    return parsed


def verify_and_parse_stripe_event(
    payload: bytes,
    signature_header: str | None,
    secret: str | None,
    allowed_types: frozenset[str] | set[str],
    *,
    tolerance_seconds: int = STRIPE_SIGNATURE_TOLERANCE_SECONDS,
    now: int | None = None,
    max_bytes: int = MAX_WEBHOOK_BODY_BYTES,
) -> dict[str, Any]:
    """Verify the raw signature before parsing or trusting the event payload."""
    verify_stripe_signature(
        payload,
        signature_header,
        secret,
        tolerance_seconds=tolerance_seconds,
        now=now,
    )
    return parse_stripe_event(payload, allowed_types, max_bytes=max_bytes)

CURRENCY_EXPONENTS: dict[str, int] = {
    "JPY": 0,
    "KRW": 0,
    "USD": 2,
    "EUR": 2,
    "GBP": 2,
    "CAD": 2,
    "AUD": 2,
    "NZD": 2,
}


def currency_exponent(currency: str) -> int | None:
    """Return the supported minor-unit exponent for a currency code, else ``None``."""
    return CURRENCY_EXPONENTS.get(currency)


def is_supported_currency(currency: str) -> bool:
    """Whether ``currency`` is in the explicit ADR 0025 allowlist."""
    return currency in CURRENCY_EXPONENTS


def is_zero_decimal_currency(currency: str) -> bool:
    """Whether ``currency`` is a supported zero-decimal currency."""
    return CURRENCY_EXPONENTS.get(currency) == 0


def menu_price_digest(prices: list[dict[str, Any]]) -> str:
    """SHA-256 digest of a drink price list, canonicalized by drink id.

    Accepts rows shaped as ``{"id", "price_cents"}`` (menu rows) or
    ``{"drink_id", "price_cents"}`` (submitted manifest entries).
    """
    canonical = [
        {
            "drink_id": item["drink_id"] if "drink_id" in item else item["id"],
            "price_cents": item["price_cents"],
        }
        for item in prices
    ]
    canonical.sort(key=lambda item: item["drink_id"])
    payload = json.dumps(canonical, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


PAYMENT_STATUSES = frozenset({"unpaid", "paid", "comped", "void"})
PAYMENT_TO_ORDER_STATUS = {
    "unpaid": "unpaid",
    "paid": "paid",
    "comped": "comped",
    "void": "void",
}
ALLOWED_PAYMENT_TRANSITIONS = {
    "unpaid": frozenset({"paid", "comped", "void"}),
    "paid": frozenset(),
    "comped": frozenset(),
    "void": frozenset(),
}

PAYMENT_ACTIONS = {"comp": "comped", "void": "void"}

_PAYMENT_COLUMNS = (
    "id, bar_id, order_id, amount_cents, currency, status, provider, "
    "provider_payment_id, provider_checkout_session_id, idempotency_key, "
    "created_at, updated_at"
)

PAYMENT_REVIEW_SOURCES = frozenset({"webhook", "reconcile", "comp_void", "expire"})
PAYMENT_REVIEW_REASONS = frozenset(
    {
        "metadata_mismatch",
        "amount_currency_mismatch",
        "settlement_race",
        "late_settlement",
        "expire_failure",
        "provider_ambiguity",
        "ledger_conflict",
    }
)
PAYMENT_REVIEW_RESOLUTION_STATUSES = frozenset({"open", "resolved", "ignored"})
PAYMENT_REVIEW_ACTIONS = frozenset({"resolved", "ignored"})
PAYMENT_REVIEW_DETAIL_MAX = 500
_PAYMENT_REVIEW_COLUMNS = (
    "id, order_id, payment_session_id, source, reason, provider_event_id, detail, "
    "resolution_status, created_at, resolved_at"
)


class PaymentProvider(Protocol):
    name: str

    def is_configured(self) -> bool: ...

    def create_checkout(
        self, *, order_id: str, total_cents: int, currency: str
    ) -> str: ...


@dataclass
class StubPaymentProvider:
    """Local/test-only provider; returns deterministic checkout URLs with no I/O."""

    secret: str = field(default="", repr=False)
    name: str = "stub"

    def is_configured(self) -> bool:
        return bool(self.secret)

    def create_checkout(self, *, order_id: str, total_cents: int, currency: str) -> str:
        return f"stub://checkout/{order_id}?total_cents={total_cents}&currency={currency}"


def _env_setting(request: Request, name: str) -> str | None:
    env = request.scope.get("env")
    value = getattr(env, name, None) if env is not None else None
    if not value:
        value = os.environ.get(name)
    if not value:
        return None
    text = str(value)
    return text if text.strip() else None


def resolve_payment_provider(request: Request) -> PaymentProvider | None:
    """Resolve the configured provider, failing closed to ``None`` when incomplete."""
    name = (_env_setting(request, PAYMENT_PROVIDER_ENV) or "").strip().lower()
    if name != "stub":
        return None
    if not _env_setting(request, "HOMEBAR_LOCAL_DB"):
        return None
    secret = _env_setting(request, PAYMENT_PROVIDER_SECRET_ENV)
    if not secret:
        return None
    provider = StubPaymentProvider(secret=secret)
    return provider if provider.is_configured() else None


def payments_configured(request: Request) -> bool:
    provider = resolve_payment_provider(request)
    return provider is not None and provider.is_configured()



async def fetch_payment(db: Database, bar_id: str, payment_id: str) -> dict[str, Any] | None:
    """Return the bar's payment row, or ``None`` for a missing/other-bar payment."""
    return await db.fetch_one(
        f"SELECT {_PAYMENT_COLUMNS} FROM payments WHERE id = ? AND bar_id = ?",
        (payment_id, bar_id),
    )


async def fetch_payment_for_order(
    db: Database, bar_id: str, order_id: str
) -> dict[str, Any] | None:
    """Return the bar's payment for ``order_id``, or ``None`` if missing/other-bar."""
    return await db.fetch_one(
        f"SELECT {_PAYMENT_COLUMNS} FROM payments WHERE order_id = ? AND bar_id = ?",
        (order_id, bar_id),
    )


async def fetch_payment_events(
    db: Database, bar_id: str, payment_id: str
) -> list[dict[str, Any]]:
    """Return a bar's payment events oldest-first (another bar's payment yields ``[]``)."""
    return await db.fetch_all(
        "SELECT id, bar_id, payment_id, status, actor_role, provider_event_id, created_at "
        "FROM payment_events WHERE bar_id = ? AND payment_id = ? "
        "ORDER BY created_at ASC, rowid ASC",
        (bar_id, payment_id),
    )


async def fetch_order_payment_states(
    db: Database,
    bar_id: str,
    order_ids: list[str],
    *,
    now: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Return each order's current payment-session state and active checkout link.

    The current session prefers an active attempt (``creating|open|processing``), then a
    succeeded one, then the latest terminal attempt. ``checkout_url``/``expires_at`` are
    exposed only while that session is ``open`` and unexpired. Bar-scoped.
    """
    if not order_ids:
        return {}
    timestamp = now or utc_now()
    states: dict[str, dict[str, Any]] = {}
    for start in range(0, len(order_ids), 90):
        chunk = order_ids[start : start + 90]
        placeholders = ", ".join("?" for _ in chunk)
        rows = await db.fetch_all(
            "SELECT order_id, status, checkout_url, expires_at FROM payment_sessions "
            f"WHERE bar_id = ? AND order_id IN ({placeholders}) "
            "ORDER BY order_id ASC, "
            "CASE WHEN status IN ('creating', 'open', 'processing') THEN 0 "
            "WHEN status = 'succeeded' THEN 1 ELSE 2 END, "
            "created_at DESC, rowid DESC",
            (bar_id, *chunk),
        )
        for row in rows:
            order_id = row["order_id"]
            if order_id in states:
                continue
            expires_at = row["expires_at"]
            active = (
                row["status"] == "open"
                and bool(row["checkout_url"])
                and (expires_at is None or expires_at > timestamp)
            )
            states[order_id] = {
                "payment_state": row["status"],
                "checkout_url": row["checkout_url"] if active else None,
                "expires_at": expires_at if active else None,
            }
    return states


async def fetch_payment_reviews(
    db: Database, bar_id: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Return a bar's review queue newest-first, optionally filtered by status."""
    if status is not None and status not in PAYMENT_REVIEW_RESOLUTION_STATUSES:
        raise ValueError("Invalid payment review status")
    where = "bar_id = ?"
    params: list[Any] = [bar_id]
    if status is not None:
        where += " AND resolution_status = ?"
        params.append(status)
    return await db.fetch_all(
        f"SELECT {_PAYMENT_REVIEW_COLUMNS} FROM payment_review_events "
        f"WHERE {where} ORDER BY created_at DESC, rowid DESC",
        tuple(params),
    )


async def fetch_payment_review(
    db: Database, bar_id: str, review_id: str
) -> dict[str, Any] | None:
    """Return a bar's review row, or ``None`` when missing/owned by another bar."""
    return await db.fetch_one(
        f"SELECT {_PAYMENT_REVIEW_COLUMNS} FROM payment_review_events "
        "WHERE id = ? AND bar_id = ?",
        (review_id, bar_id),
    )


async def resolve_payment_review(
    db: Database,
    bar_id: str,
    review_id: str,
    resolution_status: str,
    *,
    now: str | None = None,
) -> dict[str, Any] | None:
    """Mark a bar's review row resolved/ignored idempotently, preserving resolved_at.

    Returns ``None`` for a missing or other-bar review id. Repeating the same
    resolution is a no-op returning the unchanged row.
    """
    if resolution_status not in PAYMENT_REVIEW_ACTIONS:
        raise ValueError("Invalid payment review resolution")
    review = await fetch_payment_review(db, bar_id, review_id)
    if review is None:
        return None
    if review["resolution_status"] == resolution_status:
        return review
    timestamp = now or utc_now()
    await db.execute(
        "UPDATE payment_review_events SET resolution_status = ?, "
        "resolved_at = COALESCE(resolved_at, ?) "
        "WHERE id = ? AND bar_id = ? AND resolution_status != ?",
        (resolution_status, timestamp, review_id, bar_id, resolution_status),
    )
    return await fetch_payment_review(db, bar_id, review_id)


async def record_payment_review_event(
    db: Database,
    bar_id: str,
    *,
    source: str,
    reason: str,
    order_id: str | None = None,
    payment_session_id: str | None = None,
    provider_event_id: str | None = None,
    detail: str = "",
    now: str | None = None,
) -> bool:
    """Mirror a needs-review outcome idempotently; replay after resolution is a no-op.

    ``INSERT ... ON CONFLICT DO NOTHING`` relies on the schema's partial unique dedupe
    indexes (which ignore ``resolution_status``), so a duplicate event can never reopen a
    resolved alert or fail an atomic batch. Returns whether a new row was inserted.
    """
    if source not in PAYMENT_REVIEW_SOURCES:
        raise ValueError("Invalid payment review source")
    if reason not in PAYMENT_REVIEW_REASONS:
        raise ValueError("Invalid payment review reason")
    bounded_detail = (detail if isinstance(detail, str) else "")[:PAYMENT_REVIEW_DETAIL_MAX]
    inserted = await db.execute(
        "INSERT INTO payment_review_events (id, bar_id, order_id, payment_session_id, "
        "source, reason, provider_event_id, detail, resolution_status, created_at, "
        "resolved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, NULL) "
        "ON CONFLICT DO NOTHING",
        (
            uuid4().hex,
            bar_id,
            order_id,
            payment_session_id,
            source,
            reason,
            provider_event_id or None,
            bounded_detail,
            now or utc_now(),
        ),
    )
    return inserted > 0


async def normalize_legacy_zero_total_order(
    db: Database,
    bar_id: str,
    order_id: str,
    *,
    now: str | None = None,
) -> bool:
    """Settle a legacy zero-total ``unpaid`` order to ``paid`` (no provider call).

    Mirrors any existing #281 ``payments`` row and appends one ``paid`` ``payment_events``
    row, idempotently. Returns whether the order was eligible for normalization.
    """
    order = await db.fetch_one(
        "SELECT id, total_cents, payment_status FROM orders WHERE id = ? AND bar_id = ?",
        (order_id, bar_id),
    )
    if order is None or order["payment_status"] != "unpaid" or order["total_cents"] != 0:
        return False
    timestamp = now or utc_now()
    payment = await db.fetch_one(
        "SELECT id FROM payments WHERE order_id = ? AND bar_id = ?", (order_id, bar_id)
    )
    statements: list[tuple[str, tuple[Any, ...]]] = [
        (
            "UPDATE orders SET payment_status = 'paid', updated_at = ? "
            "WHERE id = ? AND bar_id = ? AND payment_status = 'unpaid' AND total_cents = 0",
            (timestamp, order_id, bar_id),
        )
    ]
    if payment is not None:
        event_id = uuid4().hex
        statements.extend(
            [
                (
                    "UPDATE payments SET status = 'paid', updated_at = ? "
                    "WHERE id = ? AND bar_id = ? AND order_id = ? AND status = 'unpaid' "
                    "AND EXISTS (SELECT 1 FROM orders WHERE id = ? AND bar_id = ? "
                    "AND payment_status = 'paid' AND total_cents = 0)",
                    (timestamp, payment["id"], bar_id, order_id, order_id, bar_id),
                ),
                (
                    "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
                    "provider_event_id, created_at) "
                    "SELECT ?, p.bar_id, p.id, 'paid', 'system', NULL, ? FROM payments p "
                    "WHERE p.id = ? AND p.bar_id = ? AND p.order_id = ? AND p.status = 'paid' "
                    "AND EXISTS (SELECT 1 FROM orders WHERE id = ? AND bar_id = ? "
                    "AND payment_status = 'paid' AND total_cents = 0) "
                    "AND NOT EXISTS (SELECT 1 FROM payment_events pe WHERE pe.payment_id = p.id "
                    "AND pe.status = 'paid')",
                    (
                        event_id,
                        timestamp,
                        payment["id"],
                        bar_id,
                        order_id,
                        order_id,
                        bar_id,
                    ),
                ),
            ]
        )
    await db.batch(statements)
    return True


def ensure_order_payment_ledger_statements(
    *,
    bar_id: str,
    order_id: str,
    provider: str,
    now: str,
    require_no_active_session: bool = False,
) -> list[tuple[str, tuple[Any, ...]]]:
    """Statements ensuring the order's single ledger row + initial event atomically.

    Reads the immutable order snapshot (``orders.total_cents`` and
    ``COALESCE(orders.currency, bars.currency)``), never mutable bar currency, and only
    inserts when the order is still payable and has no ``payments`` row or action event.
    """
    payment_id = uuid4().hex
    event_id = uuid4().hex
    active_guard = (
        " AND NOT EXISTS (SELECT 1 FROM payment_sessions ps "
        "WHERE ps.order_id = o.id AND ps.bar_id = o.bar_id "
        "AND ps.status IN ('creating', 'open', 'processing'))"
        if require_no_active_session
        else ""
    )
    payment_sql = (
        "INSERT INTO payments (id, bar_id, order_id, amount_cents, currency, status, "
        "provider, provider_payment_id, provider_checkout_session_id, idempotency_key, "
        "created_at, updated_at) "
        "SELECT ?, o.bar_id, o.id, o.total_cents, COALESCE(o.currency, b.currency), "
        "'unpaid', ?, NULL, NULL, ?, ?, ? "
        "FROM orders o JOIN bars b ON b.id = o.bar_id "
        "WHERE o.id = ? AND o.bar_id = ? "
        "AND o.payment_status = 'unpaid' "
        "AND o.status NOT IN ('cancelled', 'served') AND o.total_cents > 0 "
        "AND b.payments_enabled = 1 "
        "AND NOT EXISTS (SELECT 1 FROM payments p "
        "WHERE p.order_id = o.id AND p.bar_id = o.bar_id) "
        "AND NOT EXISTS (SELECT 1 FROM payment_action_events pae "
        "WHERE pae.order_id = o.id AND pae.bar_id = o.bar_id)"
        + active_guard
    )
    payment_params = (
        payment_id,
        provider,
        f"order:{order_id}",
        now,
        now,
        order_id,
        bar_id,
    )
    event_sql = (
        "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
        "provider_event_id, created_at) "
        "SELECT ?, p.bar_id, p.id, 'unpaid', 'system', NULL, ? FROM payments p "
        "WHERE p.order_id = ? AND p.bar_id = ? AND p.status = 'unpaid' "
        "AND NOT EXISTS (SELECT 1 FROM payment_events pe WHERE pe.payment_id = p.id)"
    )
    return [
        (payment_sql, payment_params),
        (event_sql, (event_id, now, order_id, bar_id)),
    ]


async def create_payment(
    db: Database,
    bar_id: str,
    order_id: str,
    *,
    idempotency_key: str,
    provider: str = "",
    provider_payment_id: str | None = None,
    provider_checkout_session_id: str | None = None,
    actor_role: str = "system",
    now: str | None = None,
) -> dict[str, Any]:
    """Create the order's ``unpaid`` payment plus initial event in one atomic batch."""
    bar = await db.fetch_one(
        "SELECT id, currency, payments_enabled FROM bars WHERE id = ?", (bar_id,)
    )
    if bar is None or not bar["payments_enabled"]:
        raise HTTPException(status_code=409, detail="Payments are disabled")

    order = await db.fetch_one(
        "SELECT id, bar_id, total_cents, payment_status, status FROM orders "
        "WHERE id = ? AND bar_id = ?",
        (order_id, bar_id),
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order["status"] in ("cancelled", "served"):
        raise HTTPException(status_code=409, detail="Order is not payable")
    if order["total_cents"] == 0 and order["payment_status"] == "unpaid":
        await normalize_legacy_zero_total_order(db, bar_id, order_id, now=now)
        raise HTTPException(status_code=409, detail="Order is not unpaid")

    if not isinstance(idempotency_key, str) or not idempotency_key.strip():
        raise HTTPException(status_code=422, detail="Idempotency key is required")

    existing = await db.fetch_one(
        f"SELECT {_PAYMENT_COLUMNS} FROM payments WHERE bar_id = ? AND idempotency_key = ?",
        (bar_id, idempotency_key),
    )
    if existing is not None:
        if existing["order_id"] == order_id:
            return existing
        raise HTTPException(status_code=409, detail="Idempotency key conflict")

    existing_for_order = await db.fetch_one(
        "SELECT id FROM payments WHERE bar_id = ? AND order_id = ?", (bar_id, order_id)
    )
    if existing_for_order is not None:
        raise HTTPException(status_code=409, detail="Payment already exists")

    if order["payment_status"] != "unpaid":
        raise HTTPException(status_code=409, detail="Order is not unpaid")

    timestamp = now or utc_now()
    payment_id = uuid4().hex
    event_id = uuid4().hex
    try:
        await db.batch(
            [
                (
                    "INSERT INTO payments (id, bar_id, order_id, amount_cents, currency, "
                    "status, provider, provider_payment_id, provider_checkout_session_id, "
                    "idempotency_key, created_at, updated_at) "
                    "SELECT ?, ?, ?, ?, ?, 'unpaid', ?, ?, ?, ?, ?, ? "
                    "WHERE EXISTS (SELECT 1 FROM orders WHERE id = ? AND bar_id = ? "
                    "AND payment_status = 'unpaid' "
                    "AND status NOT IN ('cancelled', 'served')) "
                    "AND NOT EXISTS (SELECT 1 FROM payment_action_events "
                    "WHERE order_id = ? AND bar_id = ?)",
                    (
                        payment_id,
                        bar_id,
                        order_id,
                        order["total_cents"],
                        bar["currency"],
                        provider,
                        provider_payment_id,
                        provider_checkout_session_id,
                        idempotency_key,
                        timestamp,
                        timestamp,
                        order_id,
                        bar_id,
                        order_id,
                        bar_id,
                    ),
                ),
                (
                    "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
                    "provider_event_id, created_at) "
                    "SELECT ?, ?, ?, 'unpaid', ?, NULL, ? "
                    "WHERE EXISTS (SELECT 1 FROM payments WHERE id = ? AND bar_id = ?)",
                    (
                        event_id,
                        bar_id,
                        payment_id,
                        actor_role,
                        timestamp,
                        payment_id,
                        bar_id,
                    ),
                ),
            ]
        )
    except Exception as exc:
        existing = await db.fetch_one(
            f"SELECT {_PAYMENT_COLUMNS} FROM payments WHERE bar_id = ? AND idempotency_key = ?",
            (bar_id, idempotency_key),
        )
        if existing is not None:
            if existing["order_id"] == order_id:
                return existing
            raise HTTPException(status_code=409, detail="Idempotency key conflict") from None
        existing_for_order = await db.fetch_one(
            "SELECT id FROM payments WHERE bar_id = ? AND order_id = ?", (bar_id, order_id)
        )
        if existing_for_order is not None:
            raise HTTPException(status_code=409, detail="Payment already exists") from None
        message = f"{type(exc).__name__} {exc}".lower()
        if "unique" in message or "constraint failed" in message or "integrity" in message:
            raise HTTPException(status_code=409, detail="Payment conflict") from None
        raise
    payment = await fetch_payment(db, bar_id, payment_id)
    if payment is None:
        raise HTTPException(status_code=409, detail="Order is not unpaid")
    return payment


async def record_order_payment_action(
    db: Database,
    bar_id: str,
    order_id: str,
    action: str,
    *,
    actor_role: str,
    reason: str = "",
    now: str | None = None,
) -> dict[str, Any]:
    """Atomically comp/void an unpaid order and mirror any existing payment ledger row.

    The audit INSERT is the guarded claim (unique event id); the order and ledger
    updates require that exact claim row, so a concurrent transition cannot produce a
    false audit entry. Raises 409 if the order was not unpaid or already had an action.
    """
    target = PAYMENT_ACTIONS.get(action)
    source = "unpaid"
    if target is None or target not in ALLOWED_PAYMENT_TRANSITIONS.get(source, frozenset()):
        raise HTTPException(status_code=409, detail="Invalid payment transition")
    timestamp = now or utc_now()
    event_id = uuid4().hex
    payment_event_id = uuid4().hex
    status_guard = (
        " AND status IN ('pending', 'accepted', 'preparing', 'cancelled')"
        if action == "void"
        else ""
    )
    statements: list[tuple[str, tuple[Any, ...]]] = [
        (
            "INSERT INTO payment_action_events (id, bar_id, order_id, action, "
            "from_status, to_status, actor_role, reason, created_at) "
            "SELECT ?, ?, ?, ?, ?, ?, ?, ?, ? "
            "WHERE EXISTS (SELECT 1 FROM orders WHERE id = ? AND bar_id = ? "
            f"AND payment_status = ?{status_guard}) "
            "AND NOT EXISTS (SELECT 1 FROM payment_action_events WHERE order_id = ?) "
            "AND NOT EXISTS (SELECT 1 FROM payments WHERE order_id = ? AND bar_id = ? "
            "AND status != ?)",
            (
                event_id,
                bar_id,
                order_id,
                action,
                source,
                target,
                actor_role,
                reason,
                timestamp,
                order_id,
                bar_id,
                source,
                order_id,
                order_id,
                bar_id,
                source,
            ),
        ),
        (
            "UPDATE orders SET payment_status = ?, updated_at = ? "
            "WHERE id = ? AND bar_id = ? AND payment_status = ? "
            "AND EXISTS (SELECT 1 FROM payment_action_events WHERE id = ? "
            "AND bar_id = ? AND order_id = ?)",
            (
                target,
                timestamp,
                order_id,
                bar_id,
                source,
                event_id,
                bar_id,
                order_id,
            ),
        ),
    ]
    if action == "void":
        statements.extend(
            [
                (
                    "UPDATE orders SET status = 'cancelled', updated_at = ? "
                    "WHERE id = ? AND bar_id = ? "
                    "AND status IN ('pending', 'accepted', 'preparing') "
                    "AND EXISTS (SELECT 1 FROM payment_action_events WHERE id = ? "
                    "AND bar_id = ? AND order_id = ?)",
                    (timestamp, order_id, bar_id, event_id, bar_id, order_id),
                ),
                (
                    "INSERT INTO order_events (id, order_id, status, actor_role, created_at) "
                    "SELECT ?, ?, 'cancelled', ?, ? "
                    "WHERE EXISTS (SELECT 1 FROM payment_action_events WHERE id = ? "
                    "AND bar_id = ? AND order_id = ?) "
                    "AND EXISTS (SELECT 1 FROM orders WHERE id = ? AND bar_id = ? "
                    "AND status = 'cancelled') "
                    "AND NOT EXISTS (SELECT 1 FROM order_events WHERE order_id = ? "
                    "AND status = 'cancelled')",
                    (
                        uuid4().hex,
                        order_id,
                        actor_role,
                        timestamp,
                        event_id,
                        bar_id,
                        order_id,
                        order_id,
                        bar_id,
                        order_id,
                    ),
                ),
            ]
        )
    statements.extend(
        [
            (
                "UPDATE payment_sessions SET status = 'cancelled', updated_at = ? "
                "WHERE order_id = ? AND bar_id = ? "
                "AND status IN ('creating', 'open', 'processing') "
                "AND EXISTS (SELECT 1 FROM payment_action_events WHERE id = ? "
                "AND bar_id = ? AND order_id = ?)",
                (timestamp, order_id, bar_id, event_id, bar_id, order_id),
            ),
            (
                "UPDATE payments SET status = ?, updated_at = ? "
                "WHERE order_id = ? AND bar_id = ? AND status = ? "
                "AND EXISTS (SELECT 1 FROM payment_action_events WHERE id = ? "
                "AND bar_id = ? AND order_id = ?)",
                (
                    target,
                    timestamp,
                    order_id,
                    bar_id,
                    source,
                    event_id,
                    bar_id,
                    order_id,
                ),
            ),
            (
                "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
                "provider_event_id, created_at) "
                "SELECT ?, p.bar_id, p.id, ?, ?, NULL, ? FROM payments p "
                "WHERE p.order_id = ? AND p.bar_id = ? AND p.status = ? "
                "AND EXISTS (SELECT 1 FROM payment_action_events WHERE id = ? "
                "AND bar_id = ? AND order_id = ?) "
                "AND NOT EXISTS (SELECT 1 FROM payment_events pe WHERE pe.payment_id = p.id "
                "AND pe.status = ?)",
                (
                    payment_event_id,
                    target,
                    actor_role,
                    timestamp,
                    order_id,
                    bar_id,
                    target,
                    event_id,
                    bar_id,
                    order_id,
                    target,
                ),
            ),
        ]
    )
    await db.batch(statements)
    event = await db.fetch_one(
        "SELECT id, bar_id, order_id, action, from_status, to_status, actor_role, reason, "
        "created_at FROM payment_action_events WHERE id = ? AND bar_id = ?",
        (event_id, bar_id),
    )
    if event is None:
        raise HTTPException(status_code=409, detail="Invalid payment transition")
    return event


async def transition_payment(
    db: Database,
    bar_id: str,
    payment_id: str,
    to_status: str,
    *,
    actor_role: str = "system",
    provider_payment_id: str | None = None,
    provider_checkout_session_id: str | None = None,
    provider_event_id: str | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """Validate and atomically apply a payment transition, mirroring the order status."""
    payment = await fetch_payment(db, bar_id, payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")

    current = payment["status"]
    if to_status not in PAYMENT_STATUSES or to_status not in ALLOWED_PAYMENT_TRANSITIONS.get(
        current, frozenset()
    ):
        raise HTTPException(status_code=409, detail="Invalid payment transition")

    if provider_event_id is not None:
        duplicate = await db.fetch_one(
            "SELECT id FROM payment_events WHERE bar_id = ? AND provider_event_id = ?",
            (bar_id, provider_event_id),
        )
        if duplicate is not None:
            raise HTTPException(status_code=409, detail="Duplicate provider event")

    timestamp = now or utc_now()
    event_id = uuid4().hex
    order_status = PAYMENT_TO_ORDER_STATUS[to_status]
    statements = [
        (
            "UPDATE payments SET status = ?, updated_at = ?, "
            "provider_payment_id = COALESCE(?, provider_payment_id), "
            "provider_checkout_session_id = COALESCE(?, provider_checkout_session_id) "
            "WHERE id = ? AND bar_id = ? AND status = ?",
            (
                to_status,
                timestamp,
                provider_payment_id,
                provider_checkout_session_id,
                payment_id,
                bar_id,
                current,
            ),
        ),
        (
            "UPDATE orders SET payment_status = ?, updated_at = ? "
            "WHERE id = ? AND bar_id = ? "
            "AND EXISTS (SELECT 1 FROM payments WHERE id = ? AND bar_id = ? AND status = ?) "
            "AND NOT EXISTS ("
            "SELECT 1 FROM payment_events WHERE payment_id = ? AND status = ?)",
            (
                order_status,
                timestamp,
                payment["order_id"],
                bar_id,
                payment_id,
                bar_id,
                to_status,
                payment_id,
                to_status,
            ),
        ),
        (
            "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
            "provider_event_id, created_at) "
            "SELECT ?, ?, ?, ?, ?, ?, ? "
            "WHERE EXISTS (SELECT 1 FROM payments WHERE id = ? AND bar_id = ? AND status = ?) "
            "AND NOT EXISTS ("
            "SELECT 1 FROM payment_events WHERE payment_id = ? AND status = ?)",
            (
                event_id,
                bar_id,
                payment_id,
                to_status,
                actor_role,
                provider_event_id,
                timestamp,
                payment_id,
                bar_id,
                to_status,
                payment_id,
                to_status,
            ),
        ),
    ]
    try:
        await db.batch(statements)
    except Exception:
        if provider_event_id is not None:
            duplicate = await db.fetch_one(
                "SELECT id FROM payment_events WHERE bar_id = ? AND provider_event_id = ?",
                (bar_id, provider_event_id),
            )
            if duplicate is not None:
                raise HTTPException(status_code=409, detail="Duplicate provider event") from None
        if provider_payment_id is not None:
            conflict = await db.fetch_one(
                "SELECT p2.id FROM payments p2 JOIN payments p1 ON p1.provider = p2.provider "
                "WHERE p1.id = ? AND p1.bar_id = ? "
                "AND p2.provider_payment_id = ? AND p2.id != p1.id",
                (payment_id, bar_id, provider_payment_id),
            )
            if conflict is not None:
                raise HTTPException(status_code=409, detail="Payment conflict") from None
        if provider_checkout_session_id is not None:
            conflict = await db.fetch_one(
                "SELECT id FROM payments WHERE bar_id = ? AND provider_checkout_session_id = ? "
                "AND id != ?",
                (bar_id, provider_checkout_session_id, payment_id),
            )
            if conflict is not None:
                raise HTTPException(status_code=409, detail="Payment conflict") from None
        raise

    updated = await fetch_payment(db, bar_id, payment_id)
    event = await db.fetch_one(
        "SELECT id FROM payment_events WHERE id = ? AND bar_id = ? AND payment_id = ?",
        (event_id, bar_id, payment_id),
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    if updated["status"] != to_status or event is None:
        raise HTTPException(status_code=409, detail="Invalid payment transition")
    return updated
