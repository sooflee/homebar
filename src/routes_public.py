"""Public / guest routes: `/api/bars/*` — public menu, guest orders, guest order status
(issues #2, #3, #4, #8).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from deps import DbSession
from menu import fetch_public_menu

router = APIRouter(prefix="/api/bars", tags=["public"])


@router.get("/{slug}")
async def public_menu(slug: str, db: DbSession) -> JSONResponse:
    menu = await fetch_public_menu(db, slug)
    if menu is None:
        return JSONResponse({"detail": "Bar not found"}, status_code=404)
    return JSONResponse(menu)
