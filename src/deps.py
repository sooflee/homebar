"""Shared FastAPI dependencies.

Feature routers import ``DbSession`` from here, so they never need to touch ``main.py``:

    from deps import DbSession
    from fastapi import APIRouter

    router = APIRouter(prefix="/api/bars", tags=["public"])

    @router.get("/{slug}")
    async def get_bar(slug: str, db: DbSession) -> dict:
        ...
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from db import D1Database, Database


def get_db(request: Request) -> Database:
    """Resolve the database for this request.

    Tests and local dev set ``app.state.db``. On Workers there is no local database; the D1
    binding comes from the request scope (``env.DB``).
    """
    db = getattr(request.app.state, "db", None)
    if db is not None:
        return db

    env = request.scope.get("env")
    binding = getattr(env, "DB", None) if env is not None else None
    if binding is not None:
        return D1Database(binding)

    raise RuntimeError(
        "No database configured: bind D1 as DB on Workers, or run locally with "
        "HOMEBAR_LOCAL_DB=homebar.db"
    )


# Use `db: DbSession` in route signatures: fastapi.Depends(get_db) with the right annotation.
DbSession = Annotated[Database, Depends(get_db)]
