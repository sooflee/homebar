"""FastAPI application for Homebar.

The same app object runs in two places:

- Locally with uvicorn (``PYTHONPATH=src HOMEBAR_LOCAL_DB=homebar.db uv run uvicorn main:app
  --port 8100``), backed by ``LocalDatabase`` (SQLite).
- On Cloudflare Workers via ``worker.py``, backed by the D1 binding ``DB`` and serving
  the built React SPA from the static-assets binding ``ASSETS``.

Composition root only: feature endpoints live in the domain routers (``routes_auth.py``,
``routes_public.py``, ``routes_staff.py``, ``routes_admin.py``) registered below. Feature PRs
edit their router module, never this file.

Note: the Workers Python bundler flattens the files in ``src/`` into top-level modules,
so imports here are absolute (``from db import ...``), not package-relative.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from deps import DbSession
from error_logging import install_server_error_logging
from release import release_id
from routes_admin import router as admin_router
from routes_auth import router as auth_router
from routes_internal import router as internal_router
from routes_public import router as public_router
from routes_staff import router as staff_router
from security_headers import install_security_headers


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
    local_dev = bool(os.environ.get("HOMEBAR_LOCAL_DB"))
    app = FastAPI(
        title="Homebar API",
        version="0.1.0",
        docs_url="/api/docs" if local_dev else None,
        openapi_url="/api/openapi.json" if local_dev else None,
        lifespan=lifespan,
    )

    install_server_error_logging(app)
    install_security_headers(app, docs_enabled=local_dev)

    # Domain routers first (registered once here). Add new endpoints in these modules.
    app.include_router(auth_router)
    app.include_router(public_router)
    app.include_router(staff_router)
    app.include_router(admin_router)
    app.include_router(internal_router)

    @app.get("/api/health")
    async def health(request: Request, db: DbSession) -> dict[str, Any]:
        row = await db.fetch_one("SELECT 1 AS ok")
        return {
            "status": "ok",
            "database": bool(row and row["ok"] == 1),
            "release": release_id(request),
        }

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
