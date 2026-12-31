"""Server-side payment state machine, provider configuration seam, and persistence helpers.

Worker-safe: uses only the ``Database`` protocol and stdlib/FastAPI (never ``sqlite3`` or
``local_db``) and raises FastAPI ``HTTPException`` so future routes can propagate them
directly. Provider configuration is resolved fail-closed from Worker bindings/process env;
secrets are never logged, returned, or exposed in provider ``repr``. Providers are the
network-free local/test ``stub`` (gated by ``HOMEBAR_LOCAL_DB``) and a stdlib HTTPS/REST
``stripe`` adapter (no SDK, injectable transport for tests, no redirects so the bearer key
is never forwarded). Reconcile/expire maintenance helpers are called by the Worker Cron
Trigger (``run_scheduled_payments``). The public webhook route
(``handle_webhook_request``, wired at ``POST /api/bars/payments/webhook``) verifies raw-body
signatures and applies the ADR 0025 atomic updates. No live charges move and tests/CI never
call Stripe.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from auth import utc_now
from db import Database

PAYMENT_PROVIDER_ENV = "PAYMENT_PROVIDER"
PAYMENT_PROVIDER_SECRET_ENV = "PAYMENT_PROVIDER_SECRET"
STRIPE_SECRET_KEY_ENV = "STRIPE_SECRET_KEY"
STRIPE_WEBHOOK_SECRET_ENV = "STRIPE_WEBHOOK_SECRET"
PAYMENTS_KILL_SWITCH_ENV = "PAYMENTS_KILL_SWITCH"
PAYMENTS_RECONCILE_MINUTES_ENV = "PAYMENTS_RECONCILE_MINUTES"
PUBLIC_BASE_URL_ENV = "PUBLIC_BASE_URL"

DEFAULT_PAYMENTS_RECONCILE_MINUTES = 15
MAX_PAYMENTS_RECONCILE_MINUTES = 1440
EXPIRE_MAX_ATTEMPTS = 8
EXPIRE_MAX_AGE_SECONDS = 24 * 60 * 60
EXPIRE_BACKOFF_BASE_SECONDS = 60
EXPIRE_BACKOFF_MAX_SECONDS = 3600
MAINTENANCE_BATCH_LIMIT = 50
STRIPE_API_BASE = "https://api.stripe.com"
STRIPE_REQUEST_TIMEOUT_SECONDS = 10

TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
MAX_WEBHOOK_BODY_BYTES = 64 * 1024
STRIPE_SIGNATURE_TOLERANCE_SECONDS = 300

TableBinding = tuple[str, int, str]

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
        retryable: bool | None = None,
        status_code: int | None = None,
        code: str = "",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = _bounded_code(code or (f"http_{status_code}" if status_code else "error"))
        if retryable is None:
            retryable = (
                status_code is None
                or status_code in (408, 409, 425, 429)
                or status_code >= 500
            )
        self.retryable = retryable


class StripeWebhookError(ValueError):
    """Untrusted or malformed Stripe webhook input."""


class StripeWebhookConfigError(RuntimeError):
    """Missing or blank Stripe webhook signing secret."""


class UnsupportedStripeEventError(StripeWebhookError):
    """A validly signed event whose type is outside the supported set."""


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
    allowed_types: frozenset[str] | set[str] | None = None,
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
    if allowed_types is not None and event_type not in allowed_types:
        raise UnsupportedStripeEventError("Unsupported Stripe webhook event")
    return parsed


def verify_and_parse_stripe_event(
    payload: bytes,
    signature_header: str | None,
    secret: str | None,
    allowed_types: frozenset[str] | set[str] | None = None,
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


class PaymentConfigError(RuntimeError):
    """Invalid payment configuration; callers fail closed."""


PaymentProviderError = ProviderError


StripeTransport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]
SessionClock = Callable[[], datetime]


def _bounded_code(value: object, fallback: str = "error") -> str:
    text = str(value or "").strip()
    safe = "".join(char for char in text if char.isalnum() or char in "_-.")[:64]
    return safe or fallback


def _parse_timestamp(value: str) -> datetime:
    try:
        return datetime.strptime(value, TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC)


def _format_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime(TIMESTAMP_FORMAT)


def _utc_now_datetime() -> datetime:
    return datetime.now(UTC)


def validate_public_base_url(raw: str | None) -> str | None:
    """Return the canonical ``scheme://host[:port]`` origin or ``None`` if invalid."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or any(char.isspace() for char in text):
        return None
    try:
        parts = urlsplit(text)
        _ = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return None
    if not parts.hostname:
        return None
    return f"{parts.scheme}://{parts.netloc.lower()}"


class PaymentProvider(Protocol):
    name: str

    def is_configured(self) -> bool: ...

    def create_checkout(
        self,
        *,
        order_id: str,
        payment_session_id: str,
        amount_cents: int,
        currency: str,
        idempotency_key: str,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, str],
    ) -> dict[str, Any]: ...

    def expire_session(self, provider_session_id: str) -> None: ...

    def retrieve_session(self, provider_session_id: str) -> dict[str, Any]: ...


_STUB_SESSIONS: dict[str, dict[str, Any]] = {}
_STUB_IDEMPOTENCY: dict[str, dict[str, Any]] = {}


@dataclass
class StubPaymentProvider:
    """Local/test-only provider; deterministic, network-free, and idempotent."""

    secret: str = field(default="", repr=False)
    name: str = "stub"
    now: SessionClock = field(default=_utc_now_datetime, repr=False, compare=False)
    _sessions: dict[str, dict[str, Any]] = field(
        default_factory=dict, repr=False, compare=False
    )
    _idempotency: dict[str, dict[str, Any]] = field(
        default_factory=dict, repr=False, compare=False
    )

    def is_configured(self) -> bool:
        return bool(self.secret)

    def create_checkout(
        self,
        *,
        order_id: str,
        payment_session_id: str,
        amount_cents: int,
        currency: str,
        idempotency_key: str,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, str],
    ) -> dict[str, Any]:
        if not isinstance(payment_session_id, str) or not payment_session_id.strip():
            raise PaymentProviderError(
                "Invalid payment session id", code="invalid_request", retryable=False
            )
        if (
            not isinstance(amount_cents, int)
            or isinstance(amount_cents, bool)
            or amount_cents < 0
        ):
            raise PaymentProviderError("Invalid amount", code="invalid_request", retryable=False)
        currency_code = str(currency).strip().upper()
        if len(currency_code) != 3:
            raise PaymentProviderError("Invalid currency", code="invalid_request", retryable=False)
        cached = self._idempotency.get(idempotency_key)
        if cached is not None:
            return dict(cached)
        provider_session_id = f"stub_cs_{payment_session_id}"
        result = {
            "provider_session_id": provider_session_id,
            "checkout_url": f"stub://checkout/{payment_session_id}",
            "expires_at": _format_timestamp(self.now() + timedelta(minutes=30)),
        }
        self._sessions[provider_session_id] = {
            "order_id": order_id,
            "payment_session_id": payment_session_id,
            "amount_cents": amount_cents,
            "currency": currency_code,
            "success_url": success_url,
            "cancel_url": cancel_url,
            "metadata": dict(metadata),
            "status": "open",
            "payment_status": "unpaid",
            "payment_intent_status": None,
        }
        self._idempotency[idempotency_key] = dict(result)
        return result

    def expire_session(self, provider_session_id: str) -> None:
        session = self._sessions.get(provider_session_id)
        if session is None:
            raise PaymentProviderError(
                "Stub session not found",
                status_code=404,
                code="resource_missing",
                retryable=False,
            )
        session["status"] = "expired"
        session["payment_status"] = "unpaid"
        session["payment_intent_status"] = "canceled"

    def retrieve_session(self, provider_session_id: str) -> dict[str, Any]:
        session = self._sessions.get(provider_session_id)
        if session is None:
            raise PaymentProviderError(
                "Stub session not found",
                status_code=404,
                code="resource_missing",
                retryable=False,
            )
        return {
            "status": session["status"],
            "payment_status": session["payment_status"],
            "payment_intent_status": session["payment_intent_status"],
            "amount_cents": session["amount_cents"],
            "currency": session["currency"],
        }


def _default_stripe_transport(
    method: str, url: str, headers: dict[str, str], body: bytes | None
) -> tuple[int, bytes]:
    import urllib.error
    import urllib.request

    class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
        """Reject redirects so ``Authorization`` is never forwarded to another origin."""

        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
            return None

    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(request, timeout=STRIPE_REQUEST_TIMEOUT_SECONDS) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        try:
            payload = exc.read()
        except Exception:
            payload = b""
        return int(exc.code), payload


def _stripe_error_code(payload: bytes, status_code: int) -> str:
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return f"http_{status_code}"
    error = parsed.get("error") if isinstance(parsed, dict) else None
    if not isinstance(error, dict):
        return f"http_{status_code}"
    return _bounded_code(error.get("code") or error.get("type"), f"http_{status_code}")


@dataclass
class StripeProvider:
    """Direct Stripe HTTPS/REST adapter using stdlib only (no Stripe SDK)."""

    secret_key: str = field(default="", repr=False)
    webhook_secret: str = field(default="", repr=False)
    public_base_url: str = ""
    api_base: str = STRIPE_API_BASE
    transport: StripeTransport | None = field(default=None, repr=False, compare=False)
    name: str = "stripe"

    def is_configured(self) -> bool:
        return (
            bool(self.secret_key.strip())
            and bool(self.webhook_secret.strip())
            and validate_public_base_url(self.public_base_url) is not None
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        form: list[tuple[str, str]] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        url = f"{self.api_base.rstrip('/')}/{path.lstrip('/')}"
        headers = {
            "Authorization": f"Bearer {self.secret_key}",
            "Accept": "application/json",
            "User-Agent": "opentap-payments",
        }
        body: bytes | None = None
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = urlencode(form).encode("utf-8")
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        transport = self.transport or _default_stripe_transport
        try:
            status_code, payload = transport(method, url, headers, body)
        except PaymentProviderError:
            raise
        except Exception:
            raise PaymentProviderError(
                "Stripe request failed", code="network_error", retryable=True
            ) from None
        if status_code < 200 or status_code >= 300:
            raise PaymentProviderError(
                f"Stripe request failed ({status_code})",
                status_code=status_code,
                code=_stripe_error_code(payload, status_code),
            )
        try:
            parsed = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise PaymentProviderError(
                "Invalid Stripe response",
                status_code=status_code,
                code="invalid_response",
                retryable=True,
            ) from None
        if not isinstance(parsed, dict):
            raise PaymentProviderError(
                "Invalid Stripe response",
                status_code=status_code,
                code="invalid_response",
                retryable=True,
            )
        return parsed

    def create_checkout(
        self,
        *,
        order_id: str,
        payment_session_id: str,
        amount_cents: int,
        currency: str,
        idempotency_key: str,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, str],
    ) -> dict[str, Any]:
        if (
            not isinstance(order_id, str)
            or not order_id.strip()
            or not isinstance(payment_session_id, str)
            or not payment_session_id.strip()
            or not isinstance(idempotency_key, str)
            or not idempotency_key.strip()
        ):
            raise PaymentProviderError(
                "Invalid checkout request", code="invalid_request", retryable=False
            )
        if (
            not isinstance(amount_cents, int)
            or isinstance(amount_cents, bool)
            or amount_cents < 0
        ):
            raise PaymentProviderError("Invalid amount", code="invalid_request", retryable=False)
        currency_code = str(currency).strip().lower()
        if len(currency_code) != 3:
            raise PaymentProviderError("Invalid currency", code="invalid_request", retryable=False)
        combined_metadata = {
            str(key): str(value)
            for key, value in (metadata or {}).items()
            if str(key) not in ("order_id", "payment_session_id")
        }
        combined_metadata["order_id"] = order_id
        combined_metadata["payment_session_id"] = payment_session_id
        form = [
            ("mode", "payment"),
            ("success_url", success_url),
            ("cancel_url", cancel_url),
            ("client_reference_id", order_id),
            ("line_items[0][price_data][currency]", currency_code),
            ("line_items[0][price_data][unit_amount]", str(amount_cents)),
            ("line_items[0][price_data][product_data][name]", f"Order {order_id}"),
            ("line_items[0][quantity]", "1"),
        ]
        form.extend((f"metadata[{key}]", value) for key, value in sorted(combined_metadata.items()))
        response = self._request(
            "POST",
            "v1/checkout/sessions",
            form=form,
            idempotency_key=idempotency_key,
        )
        session_id = response.get("id")
        checkout_url = response.get("url")
        expires_at = response.get("expires_at")
        if (
            not isinstance(session_id, str)
            or not session_id
            or not isinstance(checkout_url, str)
            or not checkout_url
            or not isinstance(expires_at, int)
            or isinstance(expires_at, bool)
        ):
            raise PaymentProviderError(
                "Invalid Stripe session response", code="invalid_response", retryable=True
            )
        return {
            "provider_session_id": session_id,
            "checkout_url": checkout_url,
            "expires_at": _format_timestamp(datetime.fromtimestamp(expires_at, UTC)),
        }

    def expire_session(self, provider_session_id: str) -> None:
        session_id = quote(provider_session_id, safe="")
        self._request("POST", f"v1/checkout/sessions/{session_id}/expire", form=[])

    def retrieve_session(self, provider_session_id: str) -> dict[str, Any]:
        session_id = quote(provider_session_id, safe="")
        query = urlencode([("expand[]", "payment_intent")])
        response = self._request("GET", f"v1/checkout/sessions/{session_id}?{query}")
        payment_intent = response.get("payment_intent")
        payment_intent_status = (
            payment_intent.get("status") if isinstance(payment_intent, dict) else None
        )
        status = response.get("status")
        payment_status = response.get("payment_status")
        amount_total = response.get("amount_total")
        currency = response.get("currency")
        return {
            "status": status if isinstance(status, str) else None,
            "payment_status": payment_status if isinstance(payment_status, str) else None,
            "payment_intent_status": (
                payment_intent_status if isinstance(payment_intent_status, str) else None
            ),
            "amount_cents": (
                amount_total
                if isinstance(amount_total, int) and not isinstance(amount_total, bool)
                else None
            ),
            "currency": (
                currency.strip().upper()
                if isinstance(currency, str) and currency.strip()
                else None
            ),
        }


def env_setting(source: object | None, name: str) -> str | None:
    """Read a config value from Worker bindings first, then the process environment."""
    env = source
    scope = getattr(source, "scope", None) if source is not None else None
    if isinstance(scope, dict) and "env" in scope:
        env = scope.get("env")
    value = getattr(env, name, None) if env is not None else None
    if not value:
        value = os.environ.get(name)
    if not value:
        return None
    text = str(value)
    return text if text.strip() else None


_env_setting = env_setting


def payments_kill_switch_active(
    request: Request | None = None, *, env: object | None = None
) -> bool:
    """Return True when ``PAYMENTS_KILL_SWITCH`` blocks new payments (fail-safe)."""
    source = request if request is not None else env
    raw = _env_setting(source, PAYMENTS_KILL_SWITCH_ENV)
    if raw is None:
        return False
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def resolve_payments_reconcile_minutes(
    request: Request | None = None, *, env: object | None = None
) -> int:
    """Validate ``PAYMENTS_RECONCILE_MINUTES`` (default 15, fail closed on bad input)."""
    source = request if request is not None else env
    raw = _env_setting(source, PAYMENTS_RECONCILE_MINUTES_ENV)
    if raw is None:
        return DEFAULT_PAYMENTS_RECONCILE_MINUTES
    text = raw.strip()
    if not (text.isascii() and text.isdigit()):
        raise PaymentConfigError("Invalid PAYMENTS_RECONCILE_MINUTES")
    minutes = int(text)
    if minutes < 1 or minutes > MAX_PAYMENTS_RECONCILE_MINUTES:
        raise PaymentConfigError("Invalid PAYMENTS_RECONCILE_MINUTES")
    return minutes


def resolve_payment_provider(
    request: Request | None = None, *, env: object | None = None
) -> PaymentProvider | None:
    """Resolve the configured provider, failing closed to ``None`` when incomplete."""
    source = request if request is not None else env
    name = (_env_setting(source, PAYMENT_PROVIDER_ENV) or "").strip().lower()
    if name == "stub":
        if not _env_setting(source, "HOMEBAR_LOCAL_DB"):
            return None
        secret = _env_setting(source, PAYMENT_PROVIDER_SECRET_ENV)
        if not secret:
            return None
        provider = StubPaymentProvider(
            secret=secret.strip(),
            _sessions=_STUB_SESSIONS,
            _idempotency=_STUB_IDEMPOTENCY,
        )
        return provider if provider.is_configured() else None
    if name == "stripe":
        secret_key = _env_setting(source, STRIPE_SECRET_KEY_ENV)
        webhook_secret = _env_setting(source, STRIPE_WEBHOOK_SECRET_ENV)
        base_url = validate_public_base_url(_env_setting(source, PUBLIC_BASE_URL_ENV))
        if not secret_key or not webhook_secret or base_url is None:
            return None
        provider = StripeProvider(
            secret_key=secret_key.strip(),
            webhook_secret=webhook_secret.strip(),
            public_base_url=base_url,
        )
        return provider if provider.is_configured() else None
    return None


def payments_configured(
    request: Request | None = None, *, env: object | None = None
) -> bool:
    provider = resolve_payment_provider(request, env=env)
    return (
        provider is not None
        and provider.is_configured()
        and not payments_kill_switch_active(request, env=env)
    )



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


async def fetch_latest_payment_actions(
    db: Database, bar_id: str, order_ids: list[str]
) -> dict[str, dict[str, Any]]:
    """Return each order's latest comp/void audit action. Bar-scoped."""
    if not order_ids:
        return {}
    actions: dict[str, dict[str, Any]] = {}
    for start in range(0, len(order_ids), 90):
        chunk = order_ids[start : start + 90]
        placeholders = ", ".join("?" for _ in chunk)
        rows = await db.fetch_all(
            "SELECT order_id, action, reason, actor_role, created_at "
            "FROM payment_action_events "
            f"WHERE bar_id = ? AND order_id IN ({placeholders}) "
            "ORDER BY order_id ASC, created_at DESC, rowid DESC",
            (bar_id, *chunk),
        )
        for row in rows:
            order_id = row["order_id"]
            if order_id in actions:
                continue
            actions[order_id] = {
                "action": row["action"],
                "reason": row["reason"],
                "actor_role": row["actor_role"],
                "created_at": row["created_at"],
            }
    return actions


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


def _payment_review_insert_statement(
    bar_id: str,
    *,
    source: str,
    reason: str,
    order_id: str | None = None,
    payment_session_id: str | None = None,
    provider_event_id: str | None = None,
    detail: str = "",
    now: str | None = None,
    active_session_bar_id: str | None = None,
) -> tuple[str, tuple[Any, ...]]:
    bounded_detail = (detail if isinstance(detail, str) else "")[:PAYMENT_REVIEW_DETAIL_MAX]
    values = (
        uuid4().hex,
        bar_id,
        order_id,
        payment_session_id,
        source,
        reason,
        provider_event_id or None,
        bounded_detail,
        now or utc_now(),
    )
    if active_session_bar_id is None:
        return (
            "INSERT INTO payment_review_events (id, bar_id, order_id, payment_session_id, "
            "source, reason, provider_event_id, detail, resolution_status, created_at, "
            "resolved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, NULL) "
            "ON CONFLICT DO NOTHING",
            values,
        )
    return (
        "INSERT INTO payment_review_events (id, bar_id, order_id, payment_session_id, "
        "source, reason, provider_event_id, detail, resolution_status, created_at, "
        "resolved_at) SELECT ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, NULL "
        "WHERE EXISTS (SELECT 1 FROM payment_sessions WHERE id = ? AND bar_id = ? "
        "AND provider_expire_pending = 1 AND status != 'succeeded') "
        "ON CONFLICT DO NOTHING",
        (*values, payment_session_id, active_session_bar_id),
    )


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
    statement = _payment_review_insert_statement(
        bar_id,
        source=source,
        reason=reason,
        order_id=order_id,
        payment_session_id=payment_session_id,
        provider_event_id=provider_event_id,
        detail=detail,
        now=now,
    )
    inserted = await db.execute(*statement)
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


async def backfill_order_snapshots(
    db: Database,
    *,
    bar_id: str | None = None,
    order_id: str | None = None,
) -> int:
    """Fill NULL order currency/price-mode snapshots left by mixed-version deploys.

    Idempotent and bar-safe: only rows with a missing snapshot are updated, a NULL
    ``currency`` copies the order's bar currency, and a NULL ``price_exponent_mode``
    always becomes ``legacy_100`` (never the bar's current mode). Returns rows changed.
    """
    sql = (
        "UPDATE orders SET "
        "currency = CASE WHEN currency IS NULL THEN "
        "(SELECT b.currency FROM bars b WHERE b.id = orders.bar_id) ELSE currency END, "
        "price_exponent_mode = CASE WHEN price_exponent_mode IS NULL THEN 'legacy_100' "
        "ELSE price_exponent_mode END "
        "WHERE (currency IS NULL OR price_exponent_mode IS NULL) "
        "AND EXISTS (SELECT 1 FROM bars b WHERE b.id = orders.bar_id)"
    )
    params: list[Any] = []
    if bar_id is not None:
        sql += " AND orders.bar_id = ?"
        params.append(bar_id)
    if order_id is not None:
        sql += " AND orders.id = ?"
        params.append(order_id)
    return await db.execute(sql, tuple(params))


def table_binding_guard(
    alias: str,
    table_binding: TableBinding | None,
    *,
    allow_table_orders: bool = False,
) -> tuple[str, tuple[Any, ...]]:
    """SQL fragment restricting an order alias to walk-up, any, or a table-bound order."""
    if table_binding is None:
        if allow_table_orders:
            return "", ()
        return f" AND {alias}.table_id IS NULL", ()
    table_id, table_session_epoch, qr_token = table_binding
    return (
        f" AND {alias}.table_id = ? AND {alias}.table_session_epoch = ? "
        f"AND EXISTS (SELECT 1 FROM tables t WHERE t.id = {alias}.table_id "
        f"AND t.bar_id = {alias}.bar_id AND t.is_active = 1 AND t.qr_token = ? "
        f"AND t.session_epoch = {alias}.table_session_epoch)",
        (table_id, table_session_epoch, qr_token),
    )


def ensure_order_payment_ledger_statements(
    *,
    bar_id: str,
    order_id: str,
    provider: str,
    now: str,
    require_no_active_session: bool = False,
    table_binding: TableBinding | None = None,
    allow_table_orders: bool = False,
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
    table_guard, table_params = table_binding_guard(
        "o", table_binding, allow_table_orders=allow_table_orders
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
        + table_guard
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
        *table_params,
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
    order_currency = await db.fetch_one(
        "SELECT currency FROM orders WHERE id = ? AND bar_id = ?",
        (order_id, bar_id),
    )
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
                        (order_currency or {}).get("currency") or bar["currency"],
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


async def _mirror_comp_void_settlement_race(
    db: Database,
    bar_id: str,
    order_id: str,
    *,
    action: str,
    now: str,
) -> bool:
    """Record a lost comp/void race when a settlement won; idempotent per order/session."""
    order = await db.fetch_one(
        "SELECT status, payment_status, total_cents FROM orders "
        "WHERE id = ? AND bar_id = ?",
        (order_id, bar_id),
    )
    if order is None or order["total_cents"] <= 0:
        # Zero-total orders can be lazily normalized to paid without any money moving;
        # that is never a settlement race worth a money-review alert.
        return False
    existing_action = await db.fetch_one(
        "SELECT id FROM payment_action_events WHERE order_id = ? AND bar_id = ? LIMIT 1",
        (order_id, bar_id),
    )
    if existing_action is not None:
        return False
    ledger = await db.fetch_one(
        "SELECT status FROM payments WHERE order_id = ? AND bar_id = ?",
        (order_id, bar_id),
    )
    session = await db.fetch_one(
        "SELECT id FROM payment_sessions WHERE order_id = ? AND bar_id = ? "
        "AND status = 'succeeded' ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (order_id, bar_id),
    )
    settled = (
        order["payment_status"] == "paid"
        or (ledger is not None and ledger["status"] == "paid")
        or session is not None
    )
    if not settled:
        return False
    return await record_payment_review_event(
        db,
        bar_id,
        source="comp_void",
        reason="settlement_race",
        order_id=order_id,
        payment_session_id=session["id"] if session is not None else None,
        detail=f"{action} lost race to settlement",
        now=now,
    )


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

    The audit INSERT is the guarded claim (unique event id); the order, session, and
    ledger updates require that exact claim row, so a concurrent transition cannot produce
    a false audit entry. Active payment sessions are cancelled and an open provider session
    arms bounded expiry retries. Raises 409 if the order was not unpaid, had already had an
    action, or lost a race (mirroring a settlement race to ``payment_review_events``).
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
            "AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.order_id = ? AND p.bar_id = ? "
            "AND (p.status != ? OR EXISTS (SELECT 1 FROM payment_events pe "
            "WHERE pe.payment_id = p.id AND pe.status = ?)))",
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
                target,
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
    session_arms_expire = (
        "status = 'open' AND provider_session_id IS NOT NULL "
        "AND TRIM(provider_session_id) != ''"
    )
    statements.extend(
        [
            (
                "UPDATE payment_sessions SET status = 'cancelled', "
                "provider_expire_pending = CASE WHEN "
                f"{session_arms_expire} THEN 1 ELSE 0 END, "
                "expire_attempts = CASE WHEN "
                f"{session_arms_expire} THEN 0 ELSE expire_attempts END, "
                "expire_next_attempt_at = CASE WHEN "
                f"{session_arms_expire} THEN ? ELSE expire_next_attempt_at END, "
                "expire_first_failed_at = CASE WHEN "
                f"{session_arms_expire} THEN NULL ELSE expire_first_failed_at END, "
                "expire_last_error_code = CASE WHEN "
                f"{session_arms_expire} THEN NULL ELSE expire_last_error_code END, "
                "updated_at = ? "
                "WHERE order_id = ? AND bar_id = ? "
                "AND status IN ('creating', 'open', 'processing') "
                "AND EXISTS (SELECT 1 FROM payment_action_events WHERE id = ? "
                "AND bar_id = ? AND order_id = ?)",
                (
                    timestamp,
                    timestamp,
                    order_id,
                    bar_id,
                    event_id,
                    bar_id,
                    order_id,
                ),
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
    if event is not None:
        return event
    await _mirror_comp_void_settlement_race(
        db, bar_id, order_id, action=action, now=timestamp
    )
    raise HTTPException(status_code=409, detail="Invalid payment transition")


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


SUPPORTED_WEBHOOK_EVENT_TYPES = frozenset(
    {
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
        "checkout.session.async_payment_failed",
        "checkout.session.expired",
    }
)
_WEBHOOK_EVENT_COLUMNS = (
    "id, bar_id, payment_session_id, order_id, provider_event_id, event_type, "
    "payment_status, amount_cents, currency, base_outcome, review_reason, "
    "transition_applied, outcome, created_at"
)


def _metadata_disagrees(metadata: dict[str, Any], session: dict[str, Any]) -> bool:
    for key, expected in (
        ("payment_session_id", session["id"]),
        ("order_id", session["order_id"]),
    ):
        if (
            key in metadata
            and metadata[key] is not None
            and str(metadata[key]) != str(expected)
        ):
            return True
    return False


def _metadata_value(metadata: dict[str, Any], key: str) -> str | None:
    if key not in metadata or metadata[key] is None:
        return None
    return str(metadata[key])


def _ledger_has_conflict(
    ledger: dict[str, Any] | None,
    *,
    paid_event_exists: bool,
    session_amount: int,
    session_currency: str,
    already_settled: bool,
) -> bool:
    if ledger is None:
        return False
    if int(ledger["amount_cents"]) != session_amount:
        return True
    if str(ledger["currency"]).strip().upper() != session_currency:
        return True
    if already_settled:
        return ledger["status"] != "paid"
    return ledger["status"] != "unpaid" or paid_event_exists


def _order_unpaid_guard(alias: str) -> str:
    return (
        f" AND EXISTS (SELECT 1 FROM orders o WHERE o.id = {alias}.order_id "
        f"AND o.bar_id = {alias}.bar_id AND o.payment_status = 'unpaid')"
    )


def _ledger_compatible_guard(alias: str) -> str:
    return (
        " AND NOT EXISTS (SELECT 1 FROM payments p "
        f"WHERE p.order_id = {alias}.order_id AND p.bar_id = {alias}.bar_id "
        f"AND (p.status != 'unpaid' OR p.amount_cents != {alias}.amount_cents "
        f"OR upper(p.currency) != upper({alias}.currency) "
        "OR EXISTS (SELECT 1 FROM payment_events pe "
        "JOIN payments p2 ON p2.id = pe.payment_id "
        "WHERE p2.order_id = p.order_id AND pe.status = 'paid')))"
    )


def _success_session_statement(
    *,
    session_id: Any,
    bar_id: Any,
    order_id: Any,
    provider_session_id: Any,
    amount_cents: Any,
    currency: Any,
    statuses: tuple[str, ...],
    now: str,
    extra_sql: str = "",
    extra_params: tuple[Any, ...] = (),
) -> tuple[str, tuple[Any, ...]]:
    placeholders = ", ".join("?" for _ in statuses)
    sql = (
        "UPDATE payment_sessions SET status = 'succeeded', paid_at = ?, updated_at = ? "
        "WHERE id = ? AND bar_id = ? AND order_id = ? "
        f"AND status IN ({placeholders}) "
        "AND provider_session_id = ? AND amount_cents = ? AND upper(currency) = upper(?)"
        + _order_unpaid_guard("payment_sessions")
        + _ledger_compatible_guard("payment_sessions")
        + extra_sql
    )
    params = (
        now,
        now,
        session_id,
        bar_id,
        order_id,
        *statuses,
        provider_session_id,
        amount_cents,
        currency,
        *extra_params,
    )
    return sql, params


def _success_order_statement(
    *,
    order_id: Any,
    bar_id: Any,
    session_id: Any,
    amount_cents: Any,
    currency: Any,
    now: str,
    extra_sql: str = "",
    extra_params: tuple[Any, ...] = (),
) -> tuple[str, tuple[Any, ...]]:
    sql = (
        "UPDATE orders SET payment_status = 'paid', updated_at = ? "
        "WHERE id = ? AND bar_id = ? AND payment_status = 'unpaid'"
        + extra_sql
        + " AND EXISTS (SELECT 1 FROM payment_sessions ps "
        "WHERE ps.id = ? AND ps.bar_id = ? AND ps.status = 'succeeded' "
        "AND ps.amount_cents = ? AND upper(ps.currency) = upper(?))"
    )
    params = (
        now,
        order_id,
        bar_id,
        *extra_params,
        session_id,
        bar_id,
        amount_cents,
        currency,
    )
    return sql, params


def _success_ledger_update_statement(
    *,
    order_id: Any,
    bar_id: Any,
    session_id: Any,
    amount_cents: Any,
    currency: Any,
    now: str,
    extra_sql: str = "",
    extra_params: tuple[Any, ...] = (),
) -> tuple[str, tuple[Any, ...]]:
    sql = (
        "UPDATE payments SET status = 'paid', updated_at = ? "
        "WHERE order_id = ? AND bar_id = ? AND status = 'unpaid' "
        "AND amount_cents = ? AND upper(currency) = upper(?)"
        + extra_sql
        + " AND EXISTS (SELECT 1 FROM payment_sessions ps "
        "WHERE ps.id = ? AND ps.bar_id = ? AND ps.status = 'succeeded' "
        "AND ps.amount_cents = ? AND upper(ps.currency) = upper(?))"
    )
    params = (
        now,
        order_id,
        bar_id,
        amount_cents,
        currency,
        *extra_params,
        session_id,
        bar_id,
        amount_cents,
        currency,
    )
    return sql, params


def _success_ledger_event_statement(
    *,
    event_id: str,
    order_id: Any,
    bar_id: Any,
    session_id: Any,
    amount_cents: Any,
    currency: Any,
    now: str,
    extra_sql: str = "",
    extra_params: tuple[Any, ...] = (),
) -> tuple[str, tuple[Any, ...]]:
    sql = (
        "INSERT INTO payment_events (id, bar_id, payment_id, status, actor_role, "
        "provider_event_id, created_at) "
        "SELECT ?, p.bar_id, p.id, 'paid', 'system', NULL, ? FROM payments p "
        "WHERE p.order_id = ? AND p.bar_id = ? AND p.status = 'paid' "
        "AND p.amount_cents = ? AND upper(p.currency) = upper(?)"
        + extra_sql
        + " AND EXISTS (SELECT 1 FROM payment_sessions ps "
        "WHERE ps.id = ? AND ps.bar_id = ? AND ps.status = 'succeeded')"
        + " AND NOT EXISTS (SELECT 1 FROM payment_events pe "
        "WHERE pe.payment_id = p.id AND pe.status = 'paid')"
    )
    params = (
        event_id,
        now,
        order_id,
        bar_id,
        amount_cents,
        currency,
        *extra_params,
        session_id,
        bar_id,
    )
    return sql, params


def _provider_event_unique_error(exc: BaseException) -> bool:
    message = f"{type(exc).__name__} {exc}".lower()
    return "provider_event_id" in message and (
        "unique" in message or "constraint" in message or "duplicate" in message
    )


def _webhook_review_statement(
    row: dict[str, Any], *, reason: str, now: str
) -> tuple[str, tuple[Any, ...]]:
    return _payment_review_insert_statement(
        row["bar_id"],
        source="webhook",
        reason=reason,
        order_id=row.get("order_id"),
        payment_session_id=row.get("payment_session_id"),
        provider_event_id=row.get("provider_event_id"),
        detail="",
        now=now,
    )


async def _ensure_webhook_review_mirror(
    db: Database, row: dict[str, Any], *, now: str
) -> bool:
    reason = row.get("review_reason")
    if reason not in PAYMENT_REVIEW_REASONS:
        return False
    statement = _webhook_review_statement(row, reason=reason, now=now)
    return await db.execute(*statement) > 0


async def _finalize_webhook_event(
    db: Database, row: dict[str, Any], outcome: str, *, now: str
) -> None:
    statements: list[tuple[str, tuple[Any, ...]]] = [
        (
            "UPDATE payment_webhook_events SET outcome = ? "
            "WHERE id = ? AND bar_id = ? AND outcome = 'received'",
            (outcome, row["id"], row["bar_id"]),
        )
    ]
    if outcome == "needs_review":
        reason = row.get("review_reason")
        if reason not in PAYMENT_REVIEW_REASONS:
            reason = "late_settlement"
        statements.append(_webhook_review_statement(row, reason=reason, now=now))
    await db.batch(statements)


async def _duplicate_webhook_outcome(
    db: Database, provider_event_id: str, *, now: str
) -> str:
    existing = await db.fetch_one(
        f"SELECT {_WEBHOOK_EVENT_COLUMNS} FROM payment_webhook_events "
        "WHERE provider_event_id = ?",
        (provider_event_id,),
    )
    if existing is None:
        return "ignored"
    stored_outcome = existing["outcome"]
    if stored_outcome != "received":
        if stored_outcome == "needs_review":
            await _ensure_webhook_review_mirror(db, existing, now=now)
        return stored_outcome
    if int(existing["transition_applied"] or 0) == 1:
        outcome = "processed"
    else:
        outcome = existing["base_outcome"]
        if outcome not in ("processed", "ignored", "needs_review"):
            outcome = "ignored"
    await _finalize_webhook_event(db, existing, outcome, now=now)
    return outcome


async def process_webhook_event(
    db: Database,
    event: dict[str, Any],
    *,
    provider_name: str | None = None,
    now: str | None = None,
) -> str | None:
    """Apply one verified, supported Checkout webhook event atomically.

    Returns the final outcome (``processed``, ``ignored``, or ``needs_review``) or
    ``None`` for an unmatched event, which is acknowledged without persisting anything.
    """
    event_type = event.get("type")
    if event_type not in SUPPORTED_WEBHOOK_EVENT_TYPES:
        return None
    data = event.get("data")
    obj = data.get("object") if isinstance(data, dict) else None
    if not isinstance(obj, dict):
        raise StripeWebhookError("Malformed Stripe webhook event")
    provider_session_id = obj.get("id")
    if not isinstance(provider_session_id, str) or not provider_session_id.strip():
        raise StripeWebhookError("Malformed Stripe webhook event")
    provider_event_id = event.get("id")
    if not isinstance(provider_event_id, str) or not provider_event_id.strip():
        raise StripeWebhookError("Invalid Stripe webhook event")

    raw_payment_status = obj.get("payment_status")
    payment_status = (
        raw_payment_status.strip().lower()
        if isinstance(raw_payment_status, str) and raw_payment_status.strip()
        else None
    )
    if event_type == "checkout.session.completed" and payment_status not in ("paid", "unpaid"):
        raise StripeWebhookError("Malformed Stripe webhook event")
    if payment_status is None:
        if event_type == "checkout.session.async_payment_succeeded":
            payment_status = "paid"
        elif event_type == "checkout.session.async_payment_failed":
            payment_status = "unpaid"
    amount_total = obj.get("amount_total")
    if not isinstance(amount_total, int) or isinstance(amount_total, bool) or amount_total < 0:
        raise StripeWebhookError("Malformed Stripe webhook event")
    raw_currency = obj.get("currency")
    if not isinstance(raw_currency, str) or len(raw_currency.strip()) != 3:
        raise StripeWebhookError("Malformed Stripe webhook event")
    provider_currency = raw_currency.strip().upper()
    metadata_obj = obj.get("metadata")
    if metadata_obj is None:
        metadata_obj = {}
    if not isinstance(metadata_obj, dict):
        raise StripeWebhookError("Malformed Stripe webhook event")

    is_settlement = event_type == "checkout.session.async_payment_succeeded" or (
        event_type == "checkout.session.completed" and payment_status == "paid"
    )
    if event_type == "checkout.session.completed":
        target_status = "succeeded" if payment_status == "paid" else "processing"
        source_statuses = ("open", "processing") if payment_status == "paid" else ("open",)
    elif event_type == "checkout.session.async_payment_succeeded":
        target_status = "succeeded"
        source_statuses = ("open", "processing")
    elif event_type == "checkout.session.async_payment_failed":
        target_status = "failed"
        source_statuses = ("open", "processing")
    else:
        target_status = "expired"
        source_statuses = ("open", "processing")
    requires_order_unpaid = target_status in ("succeeded", "processing")

    session = await db.fetch_one(
        "SELECT id, bar_id, order_id, provider, provider_session_id, amount_cents, "
        "currency, status FROM payment_sessions WHERE provider_session_id = ?",
        (provider_session_id,),
    )
    if session is None:
        return None
    if provider_name is not None and session["provider"] != provider_name:
        return None
    order = await db.fetch_one(
        "SELECT id, payment_status FROM orders WHERE id = ? AND bar_id = ?",
        (session["order_id"], session["bar_id"]),
    )
    if order is None:
        return None

    metadata_mismatch = _metadata_disagrees(metadata_obj, session)
    meta_session_id = _metadata_value(metadata_obj, "payment_session_id")
    meta_order_id = _metadata_value(metadata_obj, "order_id")
    session_amount = int(session["amount_cents"])
    session_currency = str(session["currency"]).strip().upper()
    amount_currency_match = (
        amount_total == session_amount and provider_currency == session_currency
    )
    already_settled = (
        session["status"] == "succeeded" and order["payment_status"] == "paid"
    )

    ledger: dict[str, Any] | None = None
    paid_event_exists = False
    if is_settlement and not metadata_mismatch:
        ledger = await db.fetch_one(
            "SELECT id, status, amount_cents, currency FROM payments "
            "WHERE order_id = ? AND bar_id = ? LIMIT 1",
            (session["order_id"], session["bar_id"]),
        )
        paid_event = await db.fetch_one(
            "SELECT 1 AS found FROM payment_events pe "
            "JOIN payments p ON p.id = pe.payment_id "
            "WHERE p.order_id = ? AND p.bar_id = ? AND pe.status = 'paid' LIMIT 1",
            (session["order_id"], session["bar_id"]),
        )
        paid_event_exists = paid_event is not None
    ledger_conflict = (
        is_settlement
        and not metadata_mismatch
        and _ledger_has_conflict(
            ledger,
            paid_event_exists=paid_event_exists,
            session_amount=session_amount,
            session_currency=session_currency,
            already_settled=already_settled,
        )
    )
    if is_settlement:
        if metadata_mismatch:
            base_outcome, review_reason = "needs_review", "metadata_mismatch"
        elif ledger_conflict:
            base_outcome, review_reason = "needs_review", "ledger_conflict"
        elif not amount_currency_match:
            base_outcome, review_reason = "needs_review", "amount_currency_mismatch"
        elif already_settled:
            base_outcome, review_reason = "ignored", None
        else:
            base_outcome, review_reason = "needs_review", "late_settlement"
    else:
        base_outcome, review_reason = "ignored", None

    timestamp = now or utc_now()
    new_event_id = uuid4().hex
    statements: list[tuple[str, tuple[Any, ...]]] = [
        (
            "INSERT INTO payment_webhook_events (id, bar_id, payment_session_id, order_id, "
            "provider_event_id, event_type, payment_status, amount_cents, currency, "
            "base_outcome, review_reason, transition_applied, outcome, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'received', ?) "
            "ON CONFLICT(provider_event_id) DO NOTHING",
            (
                new_event_id,
                session["bar_id"],
                session["id"],
                session["order_id"],
                provider_event_id,
                event_type,
                payment_status,
                amount_total,
                provider_currency,
                base_outcome,
                review_reason,
                timestamp,
            ),
        )
    ]
    marker_idx = session_idx = order_idx = ledger_update_idx = ledger_event_idx = None
    meta_sql = " AND (? IS NULL OR ? = ?) AND (? IS NULL OR ? = ?)"
    meta_params = (
        meta_session_id,
        meta_session_id,
        session["id"],
        meta_order_id,
        meta_order_id,
        session["order_id"],
    )
    status_placeholders = ", ".join("?" for _ in source_statuses)

    if not metadata_mismatch:
        marker_sql = (
            "UPDATE payment_webhook_events SET transition_applied = 1 "
            "WHERE id = ? AND outcome = 'received'"
            + meta_sql
            + " AND EXISTS (SELECT 1 FROM payment_sessions ps "
            "WHERE ps.id = ? AND ps.bar_id = ? AND ps.order_id = ? "
            "AND ps.provider_session_id = ? "
            f"AND ps.status IN ({status_placeholders}) "
            "AND ps.amount_cents = ? AND upper(ps.currency) = ?"
            + (_order_unpaid_guard("ps") if requires_order_unpaid else "")
            + (_ledger_compatible_guard("ps") if is_settlement else "")
            + " AND NOT EXISTS (SELECT 1 FROM payment_webhook_events e "
            "WHERE e.provider_event_id = ? AND e.id != ?))"
        )
        marker_params = (
            new_event_id,
            *meta_params,
            session["id"],
            session["bar_id"],
            session["order_id"],
            provider_session_id,
            *source_statuses,
            amount_total,
            provider_currency,
            provider_event_id,
            new_event_id,
        )
        marker_idx = len(statements)
        statements.append((marker_sql, marker_params))

        if is_settlement:
            session_idx = len(statements)
            statements.append(
                _success_session_statement(
                    session_id=session["id"],
                    bar_id=session["bar_id"],
                    order_id=session["order_id"],
                    provider_session_id=provider_session_id,
                    amount_cents=amount_total,
                    currency=provider_currency,
                    statuses=source_statuses,
                    now=timestamp,
                    extra_sql=(
                        " AND NOT EXISTS (SELECT 1 FROM payment_webhook_events e "
                        "WHERE e.provider_event_id = ? AND e.id != ?)"
                        + meta_sql
                        + " AND EXISTS (SELECT 1 FROM payment_webhook_events e "
                        "WHERE e.id = ? AND e.transition_applied = 1)"
                    ),
                    extra_params=(
                        provider_event_id,
                        new_event_id,
                        *meta_params,
                        new_event_id,
                    ),
                )
            )
        else:
            session_sql = (
                "UPDATE payment_sessions SET status = ?, updated_at = ? "
                "WHERE id = ? AND bar_id = ? AND order_id = ? AND provider_session_id = ? "
                f"AND status IN ({status_placeholders}) "
                "AND amount_cents = ? AND upper(currency) = ?"
                + (_order_unpaid_guard("payment_sessions") if requires_order_unpaid else "")
                + " AND NOT EXISTS (SELECT 1 FROM payment_webhook_events e "
                "WHERE e.provider_event_id = ? AND e.id != ?)"
                + meta_sql
                + " AND EXISTS (SELECT 1 FROM payment_webhook_events e "
                "WHERE e.id = ? AND e.transition_applied = 1)"
            )
            session_params = (
                target_status,
                timestamp,
                session["id"],
                session["bar_id"],
                session["order_id"],
                provider_session_id,
                *source_statuses,
                amount_total,
                provider_currency,
                provider_event_id,
                new_event_id,
                *meta_params,
                new_event_id,
            )
            session_idx = len(statements)
            statements.append((session_sql, session_params))

        if is_settlement:
            marker_extra_sql = meta_sql + (
                " AND EXISTS (SELECT 1 FROM payment_webhook_events e "
                "WHERE e.id = ? AND e.transition_applied = 1)"
            )
            marker_extra_params = (*meta_params, new_event_id)
            order_idx = len(statements)
            statements.append(
                _success_order_statement(
                    order_id=session["order_id"],
                    bar_id=session["bar_id"],
                    session_id=session["id"],
                    amount_cents=amount_total,
                    currency=provider_currency,
                    now=timestamp,
                    extra_sql=marker_extra_sql,
                    extra_params=marker_extra_params,
                )
            )

            if ledger is not None:
                ledger_update_idx = len(statements)
                statements.append(
                    _success_ledger_update_statement(
                        order_id=session["order_id"],
                        bar_id=session["bar_id"],
                        session_id=session["id"],
                        amount_cents=amount_total,
                        currency=provider_currency,
                        now=timestamp,
                        extra_sql=marker_extra_sql,
                        extra_params=marker_extra_params,
                    )
                )
                ledger_event_idx = len(statements)
                statements.append(
                    _success_ledger_event_statement(
                        event_id=uuid4().hex,
                        order_id=session["order_id"],
                        bar_id=session["bar_id"],
                        session_id=session["id"],
                        amount_cents=amount_total,
                        currency=provider_currency,
                        now=timestamp,
                        extra_sql=marker_extra_sql,
                        extra_params=marker_extra_params,
                    )
                )

    try:
        counts = await db.batch_changes(statements)
    except Exception as exc:
        if _provider_event_unique_error(exc):
            return await _duplicate_webhook_outcome(db, provider_event_id, now=timestamp)
        raise

    def _count(index: int | None) -> int:
        if index is None or counts is None or index >= len(counts):
            return 0
        return int(counts[index])

    if _count(0) == 0:
        return await _duplicate_webhook_outcome(db, provider_event_id, now=timestamp)

    marker_count = _count(marker_idx)
    session_count = _count(session_idx)
    order_count = _count(order_idx)
    ledger_count = _count(ledger_update_idx) + _count(ledger_event_idx)
    if metadata_mismatch:
        final_outcome = "needs_review" if is_settlement else "ignored"
    elif is_settlement:
        ledger_ok = ledger is None or ledger_count == 2
        if (
            marker_count == 1
            and session_count == 1
            and order_count == 1
            and ledger_ok
        ):
            final_outcome = "processed"
        else:
            final_outcome = base_outcome
    else:
        final_outcome = "processed" if marker_count == 1 and session_count == 1 else "ignored"

    await _finalize_webhook_event(
        db,
        {
            "id": new_event_id,
            "bar_id": session["bar_id"],
            "payment_session_id": session["id"],
            "order_id": session["order_id"],
            "provider_event_id": provider_event_id,
            "review_reason": review_reason,
        },
        final_outcome,
        now=timestamp,
    )
    return final_outcome


async def handle_webhook_request(
    db: Database, request: Request, *, now: str | None = None
) -> JSONResponse:
    """Public webhook route logic: size/signature/parse checks then dispatch."""
    content_length = request.headers.get("content-length")
    if (
        isinstance(content_length, str)
        and content_length.strip().isdigit()
        and int(content_length.strip()) > MAX_WEBHOOK_BODY_BYTES
    ):
        return JSONResponse({"detail": "Request body too large"}, status_code=413)
    try:
        body = await request.body()
    except Exception:
        return JSONResponse({"detail": "Invalid request body"}, status_code=400)
    if len(body) > MAX_WEBHOOK_BODY_BYTES:
        return JSONResponse({"detail": "Request body too large"}, status_code=413)

    provider = resolve_payment_provider(request)
    if provider is None or not provider.is_configured():
        return JSONResponse(
            {"detail": "Payments provider is not configured"}, status_code=503
        )
    if getattr(provider, "name", "") == "stripe":
        secret = getattr(provider, "webhook_secret", "")
    else:
        secret = getattr(provider, "secret", "")
    if not isinstance(secret, str) or not secret.strip():
        return JSONResponse(
            {"detail": "Stripe webhook secret is not configured"}, status_code=503
        )
    signature_header = request.headers.get("stripe-signature")
    try:
        verify_stripe_signature(body, signature_header, secret)
    except StripeWebhookConfigError:
        return JSONResponse(
            {"detail": "Stripe webhook secret is not configured"}, status_code=503
        )
    except StripeWebhookError:
        return JSONResponse({"detail": "Invalid Stripe signature"}, status_code=400)
    try:
        event = parse_stripe_event(body, SUPPORTED_WEBHOOK_EVENT_TYPES)
    except UnsupportedStripeEventError:
        return JSONResponse({"received": True, "outcome": "ignored"})
    except StripeWebhookError:
        return JSONResponse(
            {"detail": "Malformed Stripe webhook payload"}, status_code=400
        )
    try:
        outcome = await process_webhook_event(
            db, event, provider_name=provider.name, now=now
        )
    except StripeWebhookError:
        return JSONResponse(
            {"detail": "Malformed Stripe webhook payload"}, status_code=400
        )
    return JSONResponse({"received": True, "outcome": outcome or "ignored"})


def map_provider_session_status(result: dict[str, Any] | None) -> str:
    """Map a retrieved provider session to a reconciliation outcome.

    Returns ``success``, ``failed``, ``expired``, ``processing``, or ``ambiguous``.
    """
    if not isinstance(result, dict):
        return "ambiguous"
    status = result.get("status")
    payment_status = result.get("payment_status")
    payment_intent_status = result.get("payment_intent_status")
    if status not in ("open", "complete", "expired"):
        return "ambiguous"
    if payment_status == "paid" or payment_intent_status == "succeeded":
        return "success"
    if status == "expired":
        return "expired"
    if payment_intent_status == "canceled":
        return "failed"
    if (
        status == "complete"
        and payment_status == "unpaid"
        and payment_intent_status == "requires_payment_method"
    ):
        return "failed"
    if payment_intent_status in ("processing", "requires_action", "requires_confirmation"):
        return "processing"
    if status == "open" and payment_intent_status in (None, "requires_payment_method"):
        return "processing"
    if status == "complete" and payment_status == "unpaid":
        return "processing"
    return "ambiguous"


def _expire_error_code(exc: BaseException) -> str:
    if isinstance(exc, PaymentProviderError):
        if exc.code:
            return _bounded_code(exc.code)
        if isinstance(exc.status_code, int):
            return _bounded_code(f"http_{exc.status_code}")
    return _bounded_code(type(exc).__name__)


def _expire_error_retryable(exc: BaseException) -> bool:
    if isinstance(exc, PaymentProviderError):
        return exc.retryable
    return True


def _expire_clear_statement(
    row: dict[str, Any], timestamp: str, error_code: str | None = None
) -> tuple[str, tuple[Any, ...]]:
    return (
        "UPDATE payment_sessions SET provider_expire_pending = 0, "
        "expire_next_attempt_at = NULL, expire_first_failed_at = NULL, "
        "expire_last_error_code = ?, updated_at = ? "
        "WHERE id = ? AND bar_id = ? AND provider_expire_pending = 1 "
        "AND status != 'succeeded'",
        (error_code, timestamp, row["id"], row["bar_id"]),
    )


async def retry_pending_expires(
    db: Database,
    provider: PaymentProvider | None,
    *,
    now: str | None = None,
    limit: int = MAINTENANCE_BATCH_LIMIT,
) -> dict[str, int]:
    """Retry ``provider_expire_pending`` sessions with bounded backoff and review rows."""
    counts = {"checked": 0, "cleared": 0, "retrying": 0, "review": 0, "skipped": 0}
    if provider is None or not provider.is_configured() or limit <= 0:
        return counts
    now_str = now or utc_now()
    now_dt = _parse_timestamp(now_str)
    rows = await db.fetch_all(
        "SELECT id, bar_id, order_id, provider, provider_session_id, status, "
        "provider_expire_pending, expire_attempts, expire_next_attempt_at, "
        "expire_first_failed_at, expire_last_error_code "
        "FROM payment_sessions WHERE provider_expire_pending = 1 "
        "AND provider_session_id IS NOT NULL AND TRIM(provider_session_id) != '' "
        "AND status != 'succeeded' "
        "AND (expire_next_attempt_at IS NULL OR expire_next_attempt_at <= ?) "
        "ORDER BY created_at ASC, rowid ASC LIMIT ?",
        (now_str, limit),
    )
    for row in rows:
        counts["checked"] += 1
        if provider.name != row["provider"]:
            counts["skipped"] += 1
            continue
        provider_session_id = row["provider_session_id"]
        error_code: str | None = None
        retryable = False
        try:
            provider.expire_session(provider_session_id)
        except PaymentProviderError as exc:
            if exc.status_code == 404:
                error_code = None
            else:
                error_code = _expire_error_code(exc)
                retryable = _expire_error_retryable(exc)
        except Exception as exc:
            error_code = _expire_error_code(exc)
            retryable = True

        if error_code is None:
            clear_sql, clear_params = _expire_clear_statement(row, now_str)
            updated = await db.execute(clear_sql, clear_params)
            counts["cleared" if updated > 0 else "skipped"] += 1
            continue

        attempts = int(row["expire_attempts"] or 0) + 1
        first_failed_at = row["expire_first_failed_at"] or now_str
        first_failed_dt = _parse_timestamp(first_failed_at)
        capped = attempts >= EXPIRE_MAX_ATTEMPTS or (
            (now_dt - first_failed_dt).total_seconds() >= EXPIRE_MAX_AGE_SECONDS
        )
        if not retryable or capped:
            detail = (
                f"expire failed: code={error_code} attempts={attempts} "
                f"capped={int(capped)}"
            )
            clear_sql, clear_params = _expire_clear_statement(row, now_str, error_code)
            review_sql, review_params = _payment_review_insert_statement(
                row["bar_id"],
                source="expire",
                reason="expire_failure",
                order_id=row["order_id"],
                payment_session_id=row["id"],
                detail=detail,
                now=now_str,
                active_session_bar_id=row["bar_id"],
            )
            await db.batch(
                [(review_sql, review_params), (clear_sql, clear_params)]
            )
            current = await db.fetch_one(
                "SELECT status, provider_expire_pending, expire_last_error_code "
                "FROM payment_sessions WHERE id = ? AND bar_id = ?",
                (row["id"], row["bar_id"]),
            )
            applied = bool(
                current is not None
                and current["status"] != "succeeded"
                and int(current["provider_expire_pending"] or 0) == 0
                and current["expire_last_error_code"] == error_code
            )
            counts["review" if applied else "skipped"] += 1
            continue

        delay_seconds = min(
            EXPIRE_BACKOFF_BASE_SECONDS * (2**attempts),
            EXPIRE_BACKOFF_MAX_SECONDS,
        )
        next_attempt_at = _format_timestamp(now_dt + timedelta(seconds=delay_seconds))
        updated = await db.execute(
            "UPDATE payment_sessions SET expire_attempts = ?, "
            "expire_next_attempt_at = ?, expire_first_failed_at = ?, "
            "expire_last_error_code = ?, updated_at = ? "
            "WHERE id = ? AND bar_id = ? AND provider_expire_pending = 1 "
            "AND status != 'succeeded' AND expire_attempts = ?",
            (
                attempts,
                next_attempt_at,
                first_failed_at,
                error_code,
                now_str,
                row["id"],
                row["bar_id"],
                int(row["expire_attempts"] or 0),
            ),
        )
        counts["retrying" if updated > 0 else "skipped"] += 1
    return counts


async def _record_reconcile_review(
    db: Database,
    row: dict[str, Any],
    *,
    reason: str,
    detail: str,
    now: str,
) -> bool:
    return await record_payment_review_event(
        db,
        row["bar_id"],
        source="reconcile",
        reason=reason,
        order_id=row["order_id"],
        payment_session_id=row["id"],
        detail=detail,
        now=now,
    )


async def _apply_reconciled_success(
    db: Database, row: dict[str, Any], *, now: str
) -> bool:
    session_id = row["id"]
    bar_id = row["bar_id"]
    order_id = row["order_id"]
    common = {
        "order_id": order_id,
        "bar_id": bar_id,
        "session_id": session_id,
        "amount_cents": row["amount_cents"],
        "currency": row["currency"],
        "now": now,
    }
    await db.batch(
        [
            _success_session_statement(
                **common,
                provider_session_id=row["provider_session_id"],
                statuses=("processing",),
            ),
            _success_order_statement(**common),
            _success_ledger_update_statement(**common),
            _success_ledger_event_statement(**common, event_id=uuid4().hex),
        ]
    )
    session = await db.fetch_one(
        "SELECT status FROM payment_sessions WHERE id = ? AND bar_id = ?",
        (session_id, bar_id),
    )
    order = await db.fetch_one(
        "SELECT payment_status FROM orders WHERE id = ? AND bar_id = ?",
        (order_id, bar_id),
    )
    return bool(
        session is not None
        and session["status"] == "succeeded"
        and order is not None
        and order["payment_status"] == "paid"
    )


async def reconcile_processing_sessions(
    db: Database,
    provider: PaymentProvider | None,
    *,
    now: str | None = None,
    reconcile_minutes: int | None = None,
    limit: int = MAINTENANCE_BATCH_LIMIT,
) -> dict[str, int]:
    """Reconcile stale ``processing`` payment sessions via provider status queries."""
    counts = {
        "checked": 0,
        "succeeded": 0,
        "failed": 0,
        "expired": 0,
        "processing": 0,
        "review": 0,
        "skipped": 0,
    }
    minutes = (
        DEFAULT_PAYMENTS_RECONCILE_MINUTES
        if reconcile_minutes is None
        else reconcile_minutes
    )
    if (
        not isinstance(minutes, int)
        or isinstance(minutes, bool)
        or minutes < 1
        or minutes > MAX_PAYMENTS_RECONCILE_MINUTES
    ):
        raise PaymentConfigError("Invalid PAYMENTS_RECONCILE_MINUTES")
    if limit <= 0:
        return counts
    now_str = now or utc_now()
    cutoff = _format_timestamp(_parse_timestamp(now_str) - timedelta(minutes=minutes))
    rows = await db.fetch_all(
        "SELECT id, bar_id, order_id, provider, provider_session_id, amount_cents, "
        "currency, status, updated_at FROM payment_sessions WHERE status = 'processing' "
        "AND updated_at <= ? ORDER BY updated_at ASC, rowid ASC LIMIT ?",
        (cutoff, limit),
    )
    for row in rows:
        counts["checked"] += 1
        provider_session_id = row["provider_session_id"]
        if (
            provider is None
            or not provider.is_configured()
            or provider.name != row["provider"]
            or not provider_session_id
            or not str(provider_session_id).strip()
        ):
            if await _record_reconcile_review(
                db,
                row,
                reason="provider_ambiguity",
                detail="provider unavailable or session mismatch",
                now=now_str,
            ):
                counts["review"] += 1
            continue
        try:
            result = provider.retrieve_session(provider_session_id)
        except Exception as exc:
            if await _record_reconcile_review(
                db,
                row,
                reason="provider_ambiguity",
                detail=f"retrieve failed: {_expire_error_code(exc)}",
                now=now_str,
            ):
                counts["review"] += 1
            continue
        if not isinstance(result, dict):
            if await _record_reconcile_review(
                db,
                row,
                reason="provider_ambiguity",
                detail="retrieve returned invalid session",
                now=now_str,
            ):
                counts["review"] += 1
            continue
        amount_cents = result.get("amount_cents")
        currency = result.get("currency")
        normalized_currency = (
            currency.strip().upper() if isinstance(currency, str) else None
        )
        if (
            not isinstance(amount_cents, int)
            or isinstance(amount_cents, bool)
            or not normalized_currency
        ):
            if await _record_reconcile_review(
                db,
                row,
                reason="provider_ambiguity",
                detail="retrieve missing amount or currency",
                now=now_str,
            ):
                counts["review"] += 1
            continue
        if (
            amount_cents != row["amount_cents"]
            or normalized_currency != str(row["currency"]).strip().upper()
        ):
            detail = (
                f"amount/currency mismatch: provider={amount_cents} {normalized_currency} "
                f"expected={row['amount_cents']} {row['currency']}"
            )
            if await _record_reconcile_review(
                db,
                row,
                reason="amount_currency_mismatch",
                detail=detail,
                now=now_str,
            ):
                counts["review"] += 1
            continue
        mapping = map_provider_session_status(result)
        if mapping == "processing":
            counts["processing"] += 1
            continue
        if mapping == "ambiguous":
            detail = (
                f"unmapped status={result.get('status')} "
                f"payment_status={result.get('payment_status')} "
                f"payment_intent_status={result.get('payment_intent_status')}"
            )
            if await _record_reconcile_review(
                db,
                row,
                reason="provider_ambiguity",
                detail=detail,
                now=now_str,
            ):
                counts["review"] += 1
            continue
        if mapping == "success":
            applied = await _apply_reconciled_success(db, row, now=now_str)
            if applied:
                counts["succeeded"] += 1
            else:
                ledger = await db.fetch_one(
                    "SELECT id FROM payments WHERE order_id = ? AND bar_id = ?",
                    (row["order_id"], row["bar_id"]),
                )
                reason = "ledger_conflict" if ledger is not None else "late_settlement"
                if await _record_reconcile_review(
                    db,
                    row,
                    reason=reason,
                    detail="settlement guard rejected reconcile success",
                    now=now_str,
                ):
                    counts["review"] += 1
                else:
                    counts["skipped"] += 1
            continue
        target_status = "failed" if mapping == "failed" else "expired"
        updated = await db.execute(
            "UPDATE payment_sessions SET status = ?, updated_at = ? "
            "WHERE id = ? AND bar_id = ? AND status = 'processing' "
            "AND provider_session_id = ? AND amount_cents = ? AND upper(currency) = upper(?)",
            (
                target_status,
                now_str,
                row["id"],
                row["bar_id"],
                provider_session_id,
                row["amount_cents"],
                row["currency"],
            ),
        )
        if updated > 0:
            counts[target_status] += 1
        else:
            counts["skipped"] += 1
    return counts


async def run_payment_maintenance(
    db: Database,
    provider: PaymentProvider | None,
    *,
    now: str | None = None,
    reconcile_minutes: int | None = None,
    limit: int = MAINTENANCE_BATCH_LIMIT,
) -> dict[str, Any]:
    """Run one bounded reconciliation + expire-retry maintenance pass."""
    return {
        "reconcile": await reconcile_processing_sessions(
            db,
            provider,
            now=now,
            reconcile_minutes=reconcile_minutes,
            limit=limit,
        ),
        "expire": await retry_pending_expires(db, provider, now=now, limit=limit),
    }


async def run_scheduled_payments(
    env: object,
    *,
    db: Database | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """Worker Cron Trigger entrypoint helper; fails closed when unconfigured."""
    target_db = db
    if target_db is None:
        binding = getattr(env, "DB", None)
        if binding is not None:
            from db import D1Database

            target_db = D1Database(binding)
    updated = 0
    if target_db is not None:
        updated = await backfill_order_snapshots(target_db)
    provider = resolve_payment_provider(env=env)
    if provider is None or not provider.is_configured():
        return {"skipped": "provider_unavailable"}
    try:
        minutes = resolve_payments_reconcile_minutes(env=env)
    except PaymentConfigError:
        return {"skipped": "invalid_reconcile_minutes"}
    if target_db is None:
        return {"skipped": "database_unavailable"}
    result = await run_payment_maintenance(
        target_db, provider, now=now, reconcile_minutes=minutes
    )
    result["backfill"] = {"orders_updated": updated}
    return result
