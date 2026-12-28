"""Cloudflare Python Worker entrypoint.

Only imported by the Workers runtime (``pywrangler dev`` / ``pywrangler deploy``).
Local uvicorn and pytest import ``main`` directly.
"""

import logging
from typing import Any

from workers import asgi

from db import D1Database
from main import app
from payments import run_scheduled_payments

logger = logging.getLogger(__name__)
_AsgiEntrypoint = asgi.entrypoint(app)


class Default(_AsgiEntrypoint):
    async def scheduled(self, *args: Any) -> None:
        env = getattr(self, "env", None)
        if env is None:
            for arg in args:
                if arg is not None and hasattr(arg, "DB"):
                    env = arg
                    break
        if env is None:
            return
        binding = getattr(env, "DB", None)
        if binding is None:
            return
        try:
            await run_scheduled_payments(env, db=D1Database(binding))
        except Exception as exc:  # noqa: BLE001 - cron handler must fail closed, no secret logs
            logger.error("Scheduled payment maintenance failed: %s", type(exc).__name__)
