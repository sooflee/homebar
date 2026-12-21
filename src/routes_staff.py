"""Staff routes: `/api/staff/*` — shift-code session, order queue + status transitions,
menu management (issues #5, #6, #7).

Add endpoints for this domain here (or in a new flat module imported by this router), never
in ``src/main.py``. Use ``db: DbSession`` from ``deps`` for database access.
"""

from fastapi import APIRouter

router = APIRouter(prefix="/api/staff", tags=["staff"])
