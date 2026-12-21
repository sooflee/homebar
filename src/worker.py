"""Cloudflare Python Worker entrypoint.

Only imported by the Workers runtime (``pywrangler dev`` / ``pywrangler deploy``).
Local uvicorn and pytest import ``main`` directly.
"""

from workers import asgi

from main import app

Default = asgi.entrypoint(app)
