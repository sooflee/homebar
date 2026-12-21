from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from auth import SESSION_COOKIE, STAFF_SESSION_COOKIE, make_staff_token, sign_session
from error_logging import (
    ServerErrorLoggingMiddleware,
    install_server_error_logging,
    redact,
    sanitize_path,
)
from local_db import LocalDatabase
from main import create_app

SECRET = "test-session-secret"
NOW = "2026-12-21T00:00:00Z"
MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")

RECORD_KEYS = {
    "id",
    "request_id",
    "bar_id",
    "method",
    "path",
    "status_code",
    "error_type",
    "error_message",
    "release",
    "created_at",
}


def _insert_bar(
    db: LocalDatabase, bar_id: str, slug: str, name: str = "My Bar"
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, name, "", "USD", 0, NOW, NOW),
        )
    )


def _insert_shift_code(db: LocalDatabase, shift_code_id: str, bar_id: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO shift_codes (id, bar_id, code_hash, label, role, created_by, "
            "created_at, expires_at, revoked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                shift_code_id,
                bar_id,
                f"sha256$test-{shift_code_id}",
                "Bar",
                "bartender",
                None,
                NOW,
                None,
                None,
            ),
        )
    )


def _insert_admin_user(db: LocalDatabase, user_id: str, bar_id: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO users (id, bar_id, email, password_hash, role, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, bar_id, "host@example.com", "pbkdf2_sha256$1$x$y", "admin", NOW),
        )
    )


def _server_error_logs(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "homebar.server_errors"
    ]


def _app_with_db(db: Any) -> FastAPI:
    app = create_app()
    app.state.db = db
    return app


def _server_error_rows(db: LocalDatabase) -> list[dict[str, Any]]:
    return asyncio.run(db.fetch_all("SELECT * FROM server_errors ORDER BY created_at, id"))


def test_unhandled_api_error_returns_generic_500_and_records_single_row_and_log(
    db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    app = _app_with_db(db)

    @app.post("/api/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("kaboom")

    caplog.set_level(logging.ERROR)
    with TestClient(app) as client:
        response = client.post("/api/boom")

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Internal server error"}
    assert "kaboom" not in response.text
    assert "RuntimeError" not in response.text

    rows = _server_error_rows(db)
    assert len(rows) == 1
    row = rows[0]
    assert set(row) == RECORD_KEYS
    assert UUID4_HEX.match(row["id"])
    assert UUID4_HEX.match(row["request_id"])
    assert row["bar_id"] is None
    assert row["method"] == "POST"
    assert row["path"] == "/api/boom"
    assert row["status_code"] == 500
    assert row["error_type"] == "RuntimeError"
    assert row["error_message"] == "kaboom"
    assert row["release"] == "dev"
    assert TIMESTAMP_Z.match(row["created_at"])

    logs = _server_error_logs(caplog)
    assert len(logs) == 1
    assert logs[0].startswith("server_error ")
    logged = json.loads(logs[0].split(" ", 1)[1])
    assert logged == row
    assert set(logged) == RECORD_KEYS


def test_server_error_redacts_secrets_in_message_and_strips_query(
    db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    app = _app_with_db(db)
    secrets = [
        "guest-secret",
        "admin-secret",
        "staff-secret",
        "session-secret",
        "token-secret",
        "password-secret",
        "hunter-secret",
        "bearer-secret",
        "code-secret",
    ]

    @app.post("/api/bars/demo-bar/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError(
            "boom guest_token=guest-secret homebar_admin=admin-secret; "
            "homebar_staff=staff-secret session=session-secret token=token-secret "
            "password: password-secret secret=hunter-secret "
            "Authorization: Bearer bearer-secret code=code-secret status_code=500"
        )

    caplog.set_level(logging.ERROR)
    with TestClient(app) as client:
        response = client.post("/api/bars/demo-bar/boom?guest_token=query-secret&x=1")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    for secret in [*secrets, "query-secret"]:
        assert secret not in response.text

    rows = _server_error_rows(db)
    assert len(rows) == 1
    row = rows[0]
    assert row["path"] == "/api/bars/demo-bar/boom"
    assert "guest_token=[redacted]" in row["error_message"]
    assert "status_code=500" in row["error_message"]
    for secret in [*secrets, "query-secret"]:
        assert secret not in row["error_message"]
        assert secret not in row["path"]
        assert secret not in json.dumps(row)

    logs = _server_error_logs(caplog)
    assert len(logs) == 1
    serialized = logs[0].split(" ", 1)[1]
    for secret in [*secrets, "query-secret"]:
        assert secret not in serialized
    assert json.loads(serialized) == row

    assert redact("guest_token=abc&next=1 GUEST_TOKEN=def") == (
        "guest_token=[redacted]&next=1 GUEST_TOKEN=[redacted]"
    )
    assert redact("homebar_admin=abc; Path=/") == "homebar_admin=[redacted]; Path=/"
    assert redact("password: hunter2") == "password: [redacted]"
    assert redact("status_code=500") == "status_code=500"
    assert redact("Authorization: Bearer abc.def") == "Authorization: Bearer [redacted]"
    assert redact("Bearer abc.def") == "Bearer [redacted]"
    assert redact('token="abc"') == "token=[redacted]"
    assert redact("password='hunter2'") == "password=[redacted]"
    assert redact("{'guest_token': 'abc'}") == "{'guest_token': [redacted]}"
    assert redact('{"password": "hunter2"}') == '{"password": [redacted]}'


def test_server_error_bounds_all_fields(
    db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    app = _app_with_db(db)
    long_type = type("E" * 150, (Exception,), {})
    long_message = "m" * 700

    async def raising_app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        raise long_type(long_message)

    wrapped = ServerErrorLoggingMiddleware(raising_app)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "post",
        "scheme": "http",
        "path": "/api/bars/demo-bar/boom?" + "q" * 300,
        "raw_path": b"/api/bars/demo-bar/boom",
        "query_string": b"q=" + b"q" * 300,
        "root_path": "",
        "headers": [],
        "client": ("test", 1),
        "server": ("test", 80),
        "app": app,
    }
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    caplog.set_level(logging.ERROR)
    asyncio.run(wrapped(scope, receive, send))

    start = next(m for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    assert start["status"] == 500
    assert json.loads(body) == {"detail": "Internal server error"}

    rows = _server_error_rows(db)
    assert len(rows) == 1
    row = rows[0]
    assert set(row) == RECORD_KEYS
    assert row["method"] == "POST"
    assert len(row["method"]) <= 10
    assert row["path"].startswith("/api/bars/demo-bar/boom")
    assert "?" not in row["path"]
    assert len(row["path"]) <= 200
    assert len(row["error_type"]) <= 100
    assert row["error_type"] == "E" * 100
    assert len(row["error_message"]) <= 500
    assert row["error_message"] == "m" * 500
    assert row["status_code"] == 500
    assert re.fullmatch(r"[0-9a-f]{32}", row["id"])
    assert re.fullmatch(r"[0-9a-f]{32}", row["request_id"])
    assert TIMESTAMP_Z.fullmatch(row["created_at"])

    logs = _server_error_logs(caplog)
    assert len(logs) == 1
    assert json.loads(logs[0].split(" ", 1)[1]) == row

    assert sanitize_path("") == "/"
    assert sanitize_path("/api/x?secret=1#frag") == "/api/x"
    assert sanitize_path("?only=query") == "/"
    assert len(sanitize_path("/" + "p" * 400)) == 200
    assert sanitize_path("/api/guest_token=abc") == "/api/guest_token=[redacted]"


def test_server_error_resolves_bar_id_from_public_slug_path(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")
    app = _app_with_db(db)

    @app.post("/api/bars/{slug}/boom")
    async def boom(slug: str) -> dict[str, str]:
        raise RuntimeError(f"boom {slug}")

    with TestClient(app) as client:
        response = client.post("/api/bars/demo-bar/boom")

    assert response.status_code == 500
    rows = _server_error_rows(db)
    assert len(rows) == 1
    assert rows[0]["bar_id"] == "bar-demo"
    assert rows[0]["path"] == "/api/bars/demo-bar/boom"


def test_server_error_resolves_bar_id_from_staff_session_cookie(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    _insert_bar(db, "bar-demo", "demo-bar")
    _insert_shift_code(db, "shift-1", "bar-demo")
    token = make_staff_token(
        "bar-demo",
        "bartender",
        "shift-1",
        SECRET,
        now=int(time.time()),
    )
    app = _app_with_db(db)

    @app.post("/api/staff/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("staff boom")

    with TestClient(app) as client:
        response = client.post(
            "/api/staff/boom",
            headers={"Cookie": f"{STAFF_SESSION_COOKIE}={token}"},
        )

    assert response.status_code == 500
    rows = _server_error_rows(db)
    assert len(rows) == 1
    assert rows[0]["bar_id"] == "bar-demo"
    assert token not in json.dumps(rows[0])


def test_server_error_resolves_bar_id_from_admin_session_cookie(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    _insert_bar(db, "bar-demo", "demo-bar")
    _insert_admin_user(db, "user-1", "bar-demo")
    now = int(time.time())
    token = sign_session(
        {
            "sub": "user-1",
            "bar_id": "bar-demo",
            "role": "admin",
            "iat": now,
            "exp": now + 3600,
        },
        SECRET,
    )
    app = _app_with_db(db)

    @app.post("/api/admin/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("admin boom")

    with TestClient(app) as client:
        response = client.post(
            "/api/admin/boom",
            headers={"Cookie": f"{SESSION_COOKIE}={token}"},
        )

    assert response.status_code == 500
    rows = _server_error_rows(db)
    assert len(rows) == 1
    assert rows[0]["bar_id"] == "bar-demo"
    assert token not in json.dumps(rows[0])


class _FailingLookupDatabase:
    def __init__(self, inner: LocalDatabase) -> None:
        self._inner = inner

    async def fetch_all(self, sql: str, params: Any = ()) -> list[dict[str, Any]]:
        return await self._inner.fetch_all(sql, params)

    async def fetch_one(self, sql: str, params: Any = ()) -> dict[str, Any] | None:
        raise RuntimeError("lookup failed")

    async def execute(self, sql: str, params: Any = ()) -> int:
        return await self._inner.execute(sql, params)

    async def execute_many(self, statements: Any) -> None:
        await self._inner.execute_many(statements)

    async def batch(self, statements: Any) -> None:
        await self._inner.batch(statements)


def test_server_error_bar_id_is_null_when_unresolved_or_lookup_fails(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    app = _app_with_db(db)

    @app.post("/api/bars/{slug}/boom")
    async def slug_boom(slug: str) -> dict[str, str]:
        raise RuntimeError("slug boom")

    @app.post("/api/staff/boom")
    async def staff_boom() -> dict[str, str]:
        raise RuntimeError("staff boom")

    monkeypatch.delenv("SESSION_SECRET", raising=False)
    with TestClient(app) as client:
        assert client.post("/api/bars/no-such-bar/boom").status_code == 500
        assert client.post("/api/staff/boom").status_code == 500

    rows = _server_error_rows(db)
    assert len(rows) == 2
    assert [row["bar_id"] for row in rows] == [None, None]

    failing_app = _app_with_db(_FailingLookupDatabase(db))

    @failing_app.post("/api/bars/{slug}/boom")
    async def failing_slug_boom(slug: str) -> dict[str, str]:
        raise RuntimeError("lookup boom")

    with TestClient(failing_app) as client:
        assert client.post("/api/bars/demo-bar/boom").status_code == 500

    rows = _server_error_rows(db)
    assert len(rows) == 3
    assert rows[-1]["bar_id"] is None


class _FailingExecuteDatabase:
    def __init__(self, inner: LocalDatabase) -> None:
        self._inner = inner

    async def fetch_all(self, sql: str, params: Any = ()) -> list[dict[str, Any]]:
        return await self._inner.fetch_all(sql, params)

    async def fetch_one(self, sql: str, params: Any = ()) -> dict[str, Any] | None:
        return await self._inner.fetch_one(sql, params)

    async def execute(self, sql: str, params: Any = ()) -> int:
        raise RuntimeError("db down")

    async def execute_many(self, statements: Any) -> None:
        raise RuntimeError("db down")

    async def batch(self, statements: Any) -> None:
        raise RuntimeError("db down")


def test_server_error_recording_failure_still_returns_500_and_logs(
    db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    app = _app_with_db(_FailingExecuteDatabase(db))

    @app.post("/api/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("explode")

    caplog.set_level(logging.ERROR)
    with TestClient(app) as client:
        response = client.post("/api/boom")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    logs = _server_error_logs(caplog)
    assert len(logs) == 1
    logged = json.loads(logs[0].split(" ", 1)[1])
    assert logged["error_type"] == "RuntimeError"
    assert logged["error_message"] == "explode"
    assert _server_error_rows(db) == []


def test_non_api_exception_is_not_recorded(
    db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    app = _app_with_db(db)

    @app.post("/not-api/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("outside api")

    caplog.set_level(logging.ERROR)
    with TestClient(app) as client, pytest.raises(RuntimeError, match="outside api"):
        client.post("/not-api/boom")

    assert _server_error_logs(caplog) == []
    assert _server_error_rows(db) == []


def test_response_already_started_is_reraised_and_not_recorded(
    db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    app = _app_with_db(db)

    async def partial_app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        raise RuntimeError("mid-stream failure")

    wrapped = ServerErrorLoggingMiddleware(partial_app)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/boom",
        "raw_path": b"/api/boom",
        "query_string": b"",
        "root_path": "",
        "headers": [],
        "client": ("test", 1),
        "server": ("test", 80),
        "app": app,
    }
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    caplog.set_level(logging.ERROR)
    with pytest.raises(RuntimeError, match="mid-stream failure"):
        asyncio.run(wrapped(scope, receive, send))

    assert [message["type"] for message in messages] == ["http.response.start"]
    assert _server_error_logs(caplog) == []
    assert _server_error_rows(db) == []


def test_handled_http_errors_are_not_recorded(
    db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    app = _app_with_db(db)

    @app.post("/api/handled")
    async def handled() -> dict[str, str]:
        raise HTTPException(status_code=503, detail="later")

    @app.post("/api/validate")
    async def validate(count: int) -> dict[str, int]:
        return {"count": count}

    caplog.set_level(logging.ERROR)
    with TestClient(app) as client:
        assert client.post("/api/handled").status_code == 503
        assert client.post("/api/validate").status_code == 422
        assert client.get("/api/no-such-route").status_code == 404

    assert _server_error_logs(caplog) == []
    assert _server_error_rows(db) == []


def test_server_errors_migration_is_idempotent_and_has_expected_columns(
    db: LocalDatabase,
) -> None:
    db.apply_migrations(MIGRATIONS_DIR)

    columns = asyncio.run(db.fetch_all("PRAGMA table_info(server_errors)"))
    assert [column["name"] for column in columns] == [
        "id",
        "request_id",
        "bar_id",
        "method",
        "path",
        "status_code",
        "error_type",
        "error_message",
        "release",
        "created_at",
    ]

    indexes = asyncio.run(
        db.fetch_all(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'server_errors'"
        )
    )
    index_names = {row["name"] for row in indexes}
    assert "idx_server_errors_created" in index_names
    assert "idx_server_errors_bar" in index_names
    assert "idx_server_errors_release_created" in index_names


def test_install_server_error_logging_registers_middleware_once() -> None:
    app = FastAPI()
    install_server_error_logging(app)
    assert ServerErrorLoggingMiddleware in {
        middleware.cls for middleware in app.user_middleware
    }


def test_server_error_records_release_and_prunes_old_rows(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RELEASE", "abc1234")
    asyncio.run(
        db.execute(
            "INSERT INTO server_errors (id, request_id, bar_id, method, path, status_code, "
            "error_type, error_message, release, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, "
            "?, ?, ?)",
            (
                "old-server",
                "req-old",
                None,
                "GET",
                "/api/old",
                500,
                "OldError",
                "old",
                "",
                "2000-01-01T00:00:00Z",
            ),
        )
    )
    app = _app_with_db(db)

    @app.post("/api/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("release boom")

    with TestClient(app) as client:
        response = client.post("/api/boom")

    assert response.status_code == 500
    rows = _server_error_rows(db)
    assert len(rows) == 1
    assert rows[0]["error_type"] == "RuntimeError"
    assert rows[0]["release"] == "abc1234"
