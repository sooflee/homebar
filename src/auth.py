"""Password hashing and signed-cookie admin sessions for Homebar.

Stdlib crypto only (Pyodide/Workers-safe): PBKDF2-HMAC-SHA256 password hashes and
HMAC-SHA256 signed session tokens. Never import sqlite3/local_db here.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import Request

from db import Database

SESSION_COOKIE = "homebar_admin"
SESSION_MAX_AGE = 604800
PBKDF2_ITERATIONS = 600_000
RESERVED_SLUGS = {"api", "staff", "admin", "b", "login", "signup"}
_DUMMY_SALT = b"\x00" * 16
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def utc_now() -> str:
    """UTC timestamp as ``YYYY-MM-DDTHH:MM:SSZ``."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${_b64url_encode(salt)}${_b64url_encode(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations_text, salt_b64, hash_b64 = stored.split("$")
        iterations = int(iterations_text)
        if algorithm != "pbkdf2_sha256" or iterations < 1:
            return False
        salt = _b64url_decode(salt_b64)
        expected = _b64url_decode(hash_b64)
        password_bytes = password.encode()
    except (AttributeError, ValueError, TypeError, binascii.Error):
        return False
    if not salt or not expected:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password_bytes, salt, iterations)
    return hmac.compare_digest(actual, expected)


def dummy_password_check(password: str) -> None:
    """Spend one PBKDF2 computation so unknown-email logins take similar time."""
    hashlib.pbkdf2_hmac("sha256", password.encode(), _DUMMY_SALT, PBKDF2_ITERATIONS)


def _sign(payload_b64: str, secret: str) -> str:
    digest = hmac.new(secret.encode(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return _b64url_encode(digest)


def sign_session(payload: dict[str, Any], secret: str) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    payload_b64 = _b64url_encode(raw)
    return f"{payload_b64}.{_sign(payload_b64, secret)}"


def verify_session(token: str, secret: str) -> dict[str, Any] | None:
    if not isinstance(token, str) or not token.isascii() or token.count(".") != 1:
        return None
    payload_b64, sig_b64 = token.split(".")
    if not payload_b64 or not sig_b64:
        return None
    try:
        expected_sig = _sign(payload_b64, secret)
    except (UnicodeEncodeError, TypeError):
        return None
    if not hmac.compare_digest(expected_sig.encode(), sig_b64.encode()):
        return None
    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, binascii.Error):
        return None
    if not isinstance(payload, dict):
        return None
    if any(field not in payload for field in ("sub", "bar_id", "role", "exp")):
        return None
    if not isinstance(payload["sub"], str) or not isinstance(payload["bar_id"], str):
        return None
    if payload["role"] != "admin":
        return None
    exp = payload["exp"]
    if not isinstance(exp, (int, float)) or isinstance(exp, bool) or exp <= time.time():
        return None
    return payload


def session_secret(request: Request) -> str | None:
    """Resolve ``SESSION_SECRET`` from the Workers env binding or process env.

    Returns ``None`` when unset so callers fail closed (never a default secret).
    """
    env = request.scope.get("env")
    value = getattr(env, "SESSION_SECRET", None) if env is not None else None
    if not value:
        value = os.environ.get("SESSION_SECRET")
    return value or None


async def load_admin_session(request: Request, db: Database) -> tuple[dict[str, Any], str] | None:
    """Return ``(user_row, token)`` for a valid admin session cookie, else ``None``."""
    token = request.cookies.get(SESSION_COOKIE)
    secret = session_secret(request)
    if not token or not secret:
        return None
    payload = verify_session(token, secret)
    if payload is None:
        return None
    user = await db.fetch_one(
        "SELECT id, email, role, bar_id FROM users WHERE id = ? AND role = 'admin'",
        (payload["sub"],),
    )
    if user is None or user["bar_id"] != payload["bar_id"]:
        return None
    return user, token


def is_utf8_encodable(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def normalize_email(email: str) -> str:
    return email.strip().lower()


def is_valid_email(email: str) -> bool:
    return (
        len(email) <= 254
        and is_utf8_encodable(email)
        and _EMAIL_RE.fullmatch(email) is not None
    )


def is_valid_slug(slug: str) -> bool:
    return (
        2 <= len(slug) <= 40
        and _SLUG_RE.fullmatch(slug) is not None
        and slug not in RESERVED_SLUGS
    )
