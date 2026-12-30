"""Password hashing and signed-cookie admin sessions for Opentap.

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
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Request, Response

from db import Database
from deps import DbSession

SESSION_COOKIE = "homebar_admin"
SESSION_MAX_AGE = 604800
STAFF_SESSION_COOKIE = "homebar_staff"
STAFF_SESSION_MAX_AGE = 43200
STAFF_ROLES = ("bartender", "server")
SHIFT_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PBKDF2_ITERATIONS = 600_000
RESERVED_SLUGS = {"api", "staff", "admin", "b", "login", "signup"}
_DUMMY_SALT = b"\x00" * 16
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
    if any(field not in payload for field in ("bar_id", "role", "exp")):
        return None
    if not isinstance(payload["bar_id"], str):
        return None
    role = payload["role"]
    if role == "admin":
        if not isinstance(payload.get("sub"), str):
            return None
    elif role in STAFF_ROLES:
        if not isinstance(payload.get("shift_code_id"), str):
            return None
    else:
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
    if payload is None or payload["role"] != "admin":
        return None
    user = await db.fetch_one(
        "SELECT id, email, role, bar_id FROM users WHERE id = ? AND role = 'admin'",
        (payload["sub"],),
    )
    if user is None or user["bar_id"] != payload["bar_id"]:
        return None
    return user, token


def generate_shift_code() -> str:
    """Return a random 12-character shift code formatted ``XXXX-XXXX-XXXX``."""
    chars = "".join(secrets.choice(SHIFT_CODE_ALPHABET) for _ in range(12))
    return f"{chars[:4]}-{chars[4:8]}-{chars[8:]}"


def normalize_shift_code(code: str) -> str | None:
    """Normalize human-entered shift codes; return ``None`` for unusable input."""
    if not isinstance(code, str) or not code.isascii() or len(code) > 64:
        return None
    normalized = "".join(code.split()).replace("-", "").upper()
    return normalized


def hash_shift_code(code: str) -> str:
    """Deterministic hash stored in ``shift_codes.code_hash`` (never the plaintext)."""
    normalized = normalize_shift_code(code)
    if normalized is None:
        raise ValueError("Invalid shift code")
    return "sha256$" + hashlib.sha256(normalized.encode()).hexdigest()


def make_staff_token(
    bar_id: str,
    role: str,
    shift_code_id: str,
    secret: str,
    now: int | None = None,
) -> str:
    issued = int(time.time()) if now is None else now
    return sign_session(
        {
            "bar_id": bar_id,
            "role": role,
            "shift_code_id": shift_code_id,
            "iat": issued,
            "exp": issued + STAFF_SESSION_MAX_AGE,
        },
        secret,
    )


def clear_cookie(response: Response, request: Request, key: str) -> None:
    """Expire a session cookie with the same attributes used when setting it."""
    response.set_cookie(
        key=key,
        value="",
        max_age=0,
        httponly=True,
        samesite="lax",
        path="/",
        secure=request.url.scheme == "https",
    )


async def load_staff_session(request: Request, db: Database) -> dict[str, Any] | None:
    """Resolve the active session, preferring a valid admin session over a staff one.

    Returns an admin session when both cookies are present so a stale staff cookie cannot
    shadow the host's own bar; otherwise validates the staff cookie and shift code row.
    """
    admin = await load_admin_session(request, db)
    if admin is not None:
        user, _ = admin
        return {
            "bar_id": user["bar_id"],
            "role": "admin",
            "shift_code_id": None,
            "label": "",
        }
    token = request.cookies.get(STAFF_SESSION_COOKIE)
    secret = session_secret(request)
    if token and secret:
        payload = verify_session(token, secret)
        if payload is not None and payload["role"] in STAFF_ROLES:
            row = await db.fetch_one(
                "SELECT id, bar_id, label, role, expires_at, revoked_at FROM shift_codes "
                "WHERE id = ? AND bar_id = ?",
                (payload["shift_code_id"], payload["bar_id"]),
            )
            if (
                row is not None
                and row["revoked_at"] is None
                and row["role"] == payload["role"]
                and (row["expires_at"] is None or row["expires_at"] > utc_now())
            ):
                return {
                    "bar_id": row["bar_id"],
                    "role": row["role"],
                    "shift_code_id": row["id"],
                    "label": row["label"],
                }
    return None


async def require_staff_session(request: Request, db: DbSession) -> dict[str, Any]:
    session = await load_staff_session(request, db)
    if session is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return session


def require_staff_roles(*roles: str) -> Callable[..., Any]:
    async def dependency(request: Request, db: DbSession) -> dict[str, Any]:
        session = await require_staff_session(request, db)
        if session["role"] != "admin" and session["role"] not in roles:
            raise HTTPException(status_code=403, detail="Insufficient role")
        return session

    return dependency


def is_utf8_encodable(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def normalize_email(email: str) -> str:
    return email.strip().lower()


def normalize_slug(slug: str) -> str:
    return slug.strip()


def is_valid_email(email: str) -> bool:
    if len(email) > 254 or not is_utf8_encodable(email):
        return False
    if email.count("@") != 1 or any(char.isspace() for char in email):
        return False
    local, domain = email.split("@", 1)
    if not local or not domain:
        return False
    return "." in domain and not domain.startswith(".") and not domain.endswith(".")


def is_valid_slug(slug: str) -> bool:
    return (
        2 <= len(slug) <= 40
        and _SLUG_RE.fullmatch(slug) is not None
        and slug not in RESERVED_SLUGS
    )


def bar_json(row: dict[str, Any]) -> dict[str, Any]:
    """Serialize a ``bars`` row to the public/admin API shape."""
    return {
        "id": row["id"],
        "slug": row["slug"],
        "name": row["name"],
        "tagline": row["tagline"],
        "currency": row["currency"],
        "payments_enabled": bool(row["payments_enabled"]),
        "price_exponent_mode": row.get("price_exponent_mode") or "legacy_100",
    }
