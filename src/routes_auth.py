"""Auth routes: `/api/auth/*` — host signup, login, logout, me (issue #1).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/api/auth", tags=["auth"])
