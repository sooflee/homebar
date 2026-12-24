"""Auth routes: `/api/auth/*` — host signup, login, logout, me (issue #1).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from __future__ import annotations

import time
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from auth import (
    RESERVED_SLUGS,
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    bar_json,
    dummy_password_check,
    hash_password,
    is_utf8_encodable,
    is_valid_email,
    is_valid_slug,
    load_admin_session,
    normalize_email,
    session_secret,
    sign_session,
    utc_now,
    verify_password,
)
from deps import DbSession
from error_store import allow_auth_attempt, client_ip
from routes_public import reject_non_utf8_json

router = APIRouter(prefix="/api/auth", tags=["auth"])


class SignupRequest(BaseModel):
    email: str
    password: str
    bar_name: str
    slug: str


class LoginRequest(BaseModel):
    email: str
    password: str


def _user_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "email": row["email"],
        "role": row["role"],
        "bar_id": row["bar_id"],
    }


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        path="/",
        secure=request.url.scheme == "https",
    )


def _new_token(user_id: str, bar_id: str, secret: str) -> str:
    now = int(time.time())
    return sign_session(
        {
            "sub": user_id,
            "bar_id": bar_id,
            "role": "admin",
            "iat": now,
            "exp": now + SESSION_MAX_AGE,
        },
        secret,
    )


def _secret_error() -> JSONResponse:
    return JSONResponse({"detail": "SESSION_SECRET is not configured"}, status_code=500)


async def _reject_invalid_login_json(request: Request) -> None:
    """Keep body guards for login, but report non-UTF-8 credentials as a normal 401."""
    try:
        await reject_non_utf8_json(request)
    except HTTPException as exc:
        if exc.status_code == 422 and exc.detail == "Invalid UTF-8 string":
            raise HTTPException(
                status_code=401, detail="Invalid email or password"
            ) from exc
        raise


@router.post("/signup", dependencies=[Depends(reject_non_utf8_json)])
async def signup(payload: SignupRequest, request: Request, db: DbSession) -> JSONResponse:
    allowed, retry_after = await allow_auth_attempt(db, "signup", client_ip(request))
    if not allowed:
        return JSONResponse(
            {"detail": "Too many requests"},
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )
    secret = session_secret(request)
    if secret is None:
        return _secret_error()

    email = normalize_email(payload.email)
    bar_name = payload.bar_name.strip()
    slug = payload.slug
    if not is_valid_email(email):
        return JSONResponse({"detail": "Invalid email"}, status_code=422)
    if not 8 <= len(payload.password) <= 128 or not is_utf8_encodable(payload.password):
        return JSONResponse({"detail": "Password must be 8-128 characters"}, status_code=422)
    if not 1 <= len(bar_name) <= 80 or not is_utf8_encodable(bar_name):
        return JSONResponse({"detail": "Bar name must be 1-80 characters"}, status_code=422)
    if slug in RESERVED_SLUGS:
        return JSONResponse({"detail": "Slug is reserved"}, status_code=422)
    if not is_valid_slug(slug):
        return JSONResponse({"detail": "Invalid slug"}, status_code=422)

    existing_email = await db.fetch_one(
        "SELECT id FROM users WHERE email = ? COLLATE NOCASE", (email,)
    )
    if existing_email is not None:
        return JSONResponse({"detail": "Email is already registered"}, status_code=409)
    existing_slug = await db.fetch_one("SELECT id FROM bars WHERE slug = ?", (slug,))
    if existing_slug is not None:
        return JSONResponse({"detail": "Slug is already taken"}, status_code=409)

    now = utc_now()
    bar_id = uuid4().hex
    user_id = uuid4().hex
    bar = {
        "id": bar_id,
        "slug": slug,
        "name": bar_name,
        "tagline": "",
        "currency": "USD",
        "payments_enabled": 0,
    }
    user = {"id": user_id, "email": email, "role": "admin", "bar_id": bar_id}
    try:
        await db.execute_many(
            [
                (
                    "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
                    "created_at, updated_at) VALUES (?, ?, ?, '', 'USD', 0, ?, ?)",
                    (bar_id, slug, bar_name, now, now),
                ),
                (
                    "INSERT INTO users (id, bar_id, email, password_hash, role, created_at) "
                    "VALUES (?, ?, ?, ?, 'admin', ?)",
                    (user_id, bar_id, email, hash_password(payload.password), now),
                ),
            ]
        )
    except Exception:
        # A concurrent signup can win between the SELECT checks and the insert; surface the
        # conflicting field as 409 instead of an unhandled constraint error (500). Re-raise
        # anything that is not a duplicate.
        if (
            await db.fetch_one(
                "SELECT id FROM users WHERE email = ? COLLATE NOCASE", (email,)
            )
            is not None
        ):
            return JSONResponse({"detail": "Email is already registered"}, status_code=409)
        if await db.fetch_one("SELECT id FROM bars WHERE slug = ?", (slug,)) is not None:
            return JSONResponse({"detail": "Slug is already taken"}, status_code=409)
        raise
    response = JSONResponse(
        {"user": _user_json(user), "bar": bar_json(bar)}, status_code=201
    )
    _set_session_cookie(response, request, _new_token(user_id, bar_id, secret))
    return response


@router.post("/login", dependencies=[Depends(_reject_invalid_login_json)])
async def login(payload: LoginRequest, request: Request, db: DbSession) -> JSONResponse:
    allowed, retry_after = await allow_auth_attempt(db, "login", client_ip(request))
    if not allowed:
        return JSONResponse(
            {"detail": "Too many requests"},
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )
    secret = session_secret(request)
    if secret is None:
        return _secret_error()

    email = normalize_email(payload.email)
    if not is_utf8_encodable(email) or not is_utf8_encodable(payload.password):
        return JSONResponse({"detail": "Invalid email or password"}, status_code=401)
    user = await db.fetch_one(
        "SELECT id, bar_id, email, password_hash, role FROM users "
        "WHERE email = ? COLLATE NOCASE AND role = 'admin'",
        (email,),
    )
    if user is None:
        dummy_password_check(payload.password)
        return JSONResponse({"detail": "Invalid email or password"}, status_code=401)
    if not verify_password(payload.password, user["password_hash"]):
        return JSONResponse({"detail": "Invalid email or password"}, status_code=401)

    bar = await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled FROM bars WHERE id = ?",
        (user["bar_id"],),
    )
    if bar is None:
        return JSONResponse({"detail": "Invalid email or password"}, status_code=401)
    response = JSONResponse({"user": _user_json(user), "bar": bar_json(bar)})
    _set_session_cookie(response, request, _new_token(user["id"], user["bar_id"], secret))
    return response


@router.post("/logout")
async def logout(request: Request) -> Response:
    response = Response(status_code=204)
    response.set_cookie(
        key=SESSION_COOKIE,
        value="",
        max_age=0,
        httponly=True,
        samesite="lax",
        path="/",
        secure=request.url.scheme == "https",
    )
    return response


@router.get("/me")
async def me(request: Request, db: DbSession) -> JSONResponse:
    if session_secret(request) is None:
        return _secret_error()
    session = await load_admin_session(request, db)
    if session is None:
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)
    user, _ = session
    bar = await db.fetch_one(
        "SELECT id, slug, name, tagline, currency, payments_enabled FROM bars WHERE id = ?",
        (user["bar_id"],),
    )
    if bar is None:
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)
    return JSONResponse({"user": _user_json(user), "bar": bar_json(bar)})
