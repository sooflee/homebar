"""Security response headers for every HTTP response.

Worker/Pyodide-safe: stdlib + FastAPI only, no ``sqlite3``/``local_db`` imports.
A pure ASGI middleware sets/replaces the canonical header set on every response
(including 404s and the error-logging 500), so values are never duplicated.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data: https:; connect-src 'self'; font-src 'self'; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; "
        "frame-ancestors 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}


class SecurityHeadersMiddleware:
    """Pure ASGI middleware applying ``SECURITY_HEADERS`` to every response."""

    def __init__(self, app: Any, *, docs_enabled: bool = False) -> None:
        self.app = app
        self.docs_enabled = docs_enabled

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", "") or "")
        skip_csp = self.docs_enabled and path.startswith("/api/docs")
        headers = {
            name.lower(): (name, value)
            for name, value in SECURITY_HEADERS.items()
            if not (skip_csp and name == "Content-Security-Policy")
        }

        async def send_wrapper(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                existing = list(message.get("headers") or [])
                kept = [
                    (key, value)
                    for key, value in existing
                    if key.decode("latin-1").lower() not in headers
                ]
                for name, value in headers.values():
                    kept.append((name.encode("latin-1"), value.encode("latin-1")))
                message = {**message, "headers": kept}
            await send(message)

        await self.app(scope, receive, send_wrapper)


def install_security_headers(app: FastAPI, *, docs_enabled: bool) -> None:
    """Register the security-headers middleware on ``app``."""
    app.add_middleware(SecurityHeadersMiddleware, docs_enabled=docs_enabled)
