"""Admin routes: `/api/admin/*` — bar settings, shift-code management, order history
(issues #5, #9, #10).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/api/admin", tags=["admin"])
