"""FastAPI application for Homebar.

The same app object runs in two places:

- Locally with uvicorn (``PYTHONPATH=src HOMEBAR_LOCAL_DB=homebar.db uv run uvicorn main:app
  --port 8100``), backed by ``LocalDatabase`` (SQLite).
- On Cloudflare Workers via ``worker.py``, backed by the D1 binding ``DB`` and serving
  the built React SPA from the static-assets binding ``ASSETS``.

Note: the Workers Python bundler flattens the files in ``src/`` into top-level modules,
so imports here are absolute (``from db import ...``), not package-relative.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response

from db import D1Database, Database
from menu import fetch_public_menu


def get_db(request: Request) -> Database:
    """Resolve the database for this request.

    Tests and local dev set ``app.state.db``. On Workers there is no local database;
    the D1 binding comes from the request scope (``env.DB``).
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


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Local-dev convenience only. Workers never sets HOMEBAR_LOCAL_DB, and this import
    # and path lookup stay lazy: Pyodide has no sqlite3 module, and the repo's
    # migrations/ directory is not shipped in the Worker bundle.
    db_path = os.environ.get("HOMEBAR_LOCAL_DB")
    if db_path:
        from local_db import LocalDatabase

        migrations_dir = Path(__file__).resolve().parents[1] / "migrations"
        app.state.db = LocalDatabase(db_path, migrations_dir)
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="Homebar API",
        version="0.1.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )

    @app.get("/api/health")
    async def health(db: Annotated[Database, Depends(get_db)]) -> dict[str, Any]:
        row = await db.fetch_one("SELECT 1 AS ok")
        return {"status": "ok", "database": bool(row and row["ok"] == 1)}

    @app.get("/api/bars/{slug}")
    async def public_menu(
        slug: str, db: Annotated[Database, Depends(get_db)]
    ) -> JSONResponse:
        menu = await fetch_public_menu(db, slug)
        if menu is None:
            return JSONResponse({"detail": "Bar not found"}, status_code=404)
        return JSONResponse(menu)

    # On Workers, unmatched paths (including SPA routes like /b/my-bar) are served
    # from the static-assets binding. Locally Vite serves the SPA instead.
    @app.get("/{path:path}", include_in_schema=False)
    async def static_assets(path: str, request: Request) -> Response:
        # Unknown API routes must stay JSON 404s; only non-API paths are SPA routes.
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)

        env = request.scope.get("env")
        assets = getattr(env, "ASSETS", None) if env is not None else None
        if assets is None:
            return JSONResponse({"detail": "Not Found"}, status_code=404)

        resp = await assets.fetch(f"https://assets.local/{path}")
        if resp.status == 404:
            resp = await assets.fetch("https://assets.local/index.html")
        body = await resp.bytes()
        return Response(content=body, status_code=resp.status, headers=dict(resp.headers))

    return app


app = create_app()
