"""Tests for the bearer-protected internal error digest endpoint (issue #54)."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from local_db import LocalDatabase

TOKEN = "monitor-test-token"


async def _asgi_get(app, path: str, headers: list[tuple[bytes, bytes]]) -> tuple[int, bytes]:
    """Drive the ASGI app directly so raw (non-ASCII latin-1) headers can be sent."""
    messages: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("test", 1),
        "server": ("test", 80),
    }
    await app(scope, receive, send)
    start = next(m for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return start["status"], body


def _server_error_count(db: LocalDatabase) -> int:
    rows = asyncio.run(db.fetch_all("SELECT COUNT(*) AS n FROM server_errors"))
    return int(rows[0]["n"])


def _server_error_logs(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "homebar.server_errors"
    ]


def _ts(minutes_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _insert_client(
    db: LocalDatabase,
    row_id: str,
    *,
    route: str = "/b/demo-bar",
    error_name: str = "TypeError",
    error_message: str = "boom",
    release: str = "abc1234",
    minutes_ago: float = 5,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO client_errors (id, bar_id, route, error_name, error_message, "
            "release, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                row_id,
                None,
                route,
                error_name,
                error_message,
                release,
                _ts(minutes_ago),
            ),
        )
    )


def _insert_server(
    db: LocalDatabase,
    row_id: str,
    *,
    path: str = "/api/boom",
    error_type: str = "RuntimeError",
    error_message: str = "server boom",
    release: str = "abc1234",
    minutes_ago: float = 5,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO server_errors (id, request_id, bar_id, method, path, status_code, "
            "error_type, error_message, release, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row_id,
                f"req-{row_id}",
                None,
                "POST",
                path,
                500,
                error_type,
                error_message,
                release,
                _ts(minutes_ago),
            ),
        )
    )


def _insert_bar(db: LocalDatabase, bar_id: str, slug: str) -> None:
    now = _ts(0)
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, '', 'USD', 0, ?, ?)",
            (bar_id, slug, slug.title(), now, now),
        )
    )


def _insert_feedback(
    db: LocalDatabase,
    row_id: str,
    bar_id: str,
    *,
    source: str = "guest",
    kind: str = "bug",
    message: str = "Something broke",
    minutes_ago: float = 5,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO feedback (id, bar_id, source, kind, message, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (row_id, bar_id, source, kind, message, _ts(minutes_ago)),
        )
    )


def test_error_digest_requires_configured_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ERROR_MONITOR_TOKEN", raising=False)
    response = client.get("/api/internal/error-digest")
    assert response.status_code == 503
    assert response.json() == {"detail": "Error monitor is not configured"}


def test_error_digest_rejects_missing_or_wrong_bearer(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ERROR_MONITOR_TOKEN", TOKEN)
    assert client.get("/api/internal/error-digest").status_code == 401
    response = client.get(
        "/api/internal/error-digest", headers={"Authorization": "Bearer wrong"}
    )
    assert response.status_code == 401
    response = client.get(
        "/api/internal/error-digest", headers={"Authorization": f"Basic {TOKEN}"}
    )
    assert response.status_code == 401


def test_error_digest_rejects_non_ascii_bearer_without_500_or_server_error_row(
    client: TestClient,
    db: LocalDatabase,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("ERROR_MONITOR_TOKEN", TOKEN)
    caplog.set_level(logging.ERROR)

    for raw_auth in (b"Bearer \xe9", b"Bearer \xff", b"Bearer \xc3\xa9"):
        status, body = asyncio.run(
            _asgi_get(
                client.app,
                "/api/internal/error-digest",
                [(b"authorization", raw_auth)],
            )
        )
        assert status == 401
        assert json.loads(body) == {"detail": "Not authenticated"}

    assert _server_error_count(db) == 0
    assert _server_error_logs(caplog) == []


def test_error_digest_rejects_non_ascii_expected_token_without_500(
    client: TestClient,
    db: LocalDatabase,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("ERROR_MONITOR_TOKEN", "monitor-t\xe9k")
    caplog.set_level(logging.ERROR)

    for header in (b"Bearer monitor-token", b"Bearer monitor-t\xe9k"):
        status, body = asyncio.run(
            _asgi_get(
                client.app,
                "/api/internal/error-digest",
                [(b"authorization", header)],
            )
        )
        assert status == 401
        assert json.loads(body) == {"detail": "Not authenticated"}

    assert _server_error_count(db) == 0
    assert _server_error_logs(caplog) == []


def test_error_digest_groups_by_fingerprint_and_release(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ERROR_MONITOR_TOKEN", TOKEN)
    _insert_client(db, "c1", minutes_ago=10)
    _insert_client(db, "c2", minutes_ago=5)
    _insert_client(db, "c-old-release", release="old1111", minutes_ago=6)
    _insert_server(db, "s1", minutes_ago=4)
    _insert_server(db, "s2", minutes_ago=3)
    _insert_client(db, "old-window", minutes_ago=25 * 60)

    response = client.get(
        "/api/internal/error-digest?window_hours=24&min_count=1",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["window_hours"] == 24
    assert payload["min_count"] == 1
    assert payload["total_rows"] == 5
    groups = payload["groups"]
    assert len(groups) == 3
    by_key = {(group["source"], group["release"], group["count"]) for group in groups}
    assert by_key == {
        ("client_error", "abc1234", 2),
        ("server_error", "abc1234", 2),
        ("client_error", "old1111", 1),
    }
    top = groups[0]
    assert top["count"] == 2
    assert any(
        group["source"] == "server_error" and group["route"] == "/api/boom" for group in groups
    )
    for group in groups:
        assert len(group["fingerprint"]) == 16
        assert group["first_seen"] <= group["last_seen"]


def test_error_digest_filters_by_min_count(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ERROR_MONITOR_TOKEN", TOKEN)
    _insert_client(db, "c1")
    _insert_client(db, "c2")
    _insert_client(db, "c3", error_message="single")

    response = client.get(
        "/api/internal/error-digest?min_count=2",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )

    assert response.status_code == 200
    groups = response.json()["groups"]
    assert len(groups) == 1
    assert groups[0]["error_message"] == "boom"
    assert groups[0]["count"] == 2


def test_feedback_digest_requires_configured_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ERROR_MONITOR_TOKEN", raising=False)
    response = client.get("/api/internal/feedback-digest")
    assert response.status_code == 503
    assert response.json() == {"detail": "Error monitor is not configured"}


def test_feedback_digest_rejects_missing_or_wrong_bearer(
    client: TestClient,
    db: LocalDatabase,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("ERROR_MONITOR_TOKEN", TOKEN)
    caplog.set_level(logging.ERROR)
    assert client.get("/api/internal/feedback-digest").status_code == 401
    response = client.get(
        "/api/internal/feedback-digest", headers={"Authorization": "Bearer wrong"}
    )
    assert response.status_code == 401
    response = client.get(
        "/api/internal/feedback-digest", headers={"Authorization": f"Basic {TOKEN}"}
    )
    assert response.status_code == 401

    for raw_auth in (b"Bearer \xe9", b"Bearer \xff", b"Bearer \xc3\xa9"):
        status, body = asyncio.run(
            _asgi_get(
                client.app,
                "/api/internal/feedback-digest",
                [(b"authorization", raw_auth)],
            )
        )
        assert status == 401
        assert json.loads(body) == {"detail": "Not authenticated"}

    assert _server_error_count(db) == 0
    assert _server_error_logs(caplog) == []


def test_feedback_digest_returns_recent_feedback_newest_first_with_bar_slug(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ERROR_MONITOR_TOKEN", TOKEN)
    _insert_bar(db, "bar-1", "demo-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_feedback(
        db, "f1", "bar-1", source="guest", kind="bug", message="Oldest", minutes_ago=30
    )
    _insert_feedback(
        db, "f2", "bar-2", source="staff", kind="idea", message="Middle", minutes_ago=20
    )
    _insert_feedback(
        db, "f3", "bar-1", source="guest", kind="bug", message="Newest", minutes_ago=10
    )

    response = client.get(
        "/api/internal/feedback-digest",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["window_hours"] == 168
    assert payload["limit"] == 100
    assert payload["source"] is None
    assert payload["bar_slug"] is None
    assert payload["count"] == 3
    assert payload["since"].endswith("Z") and payload["generated_at"].endswith("Z")
    items = payload["items"]
    assert [item["id"] for item in items] == ["f3", "f2", "f1"]
    assert [item["bar_slug"] for item in items] == ["demo-bar", "other-bar", "demo-bar"]
    assert [item["message"] for item in items] == ["Newest", "Middle", "Oldest"]
    assert items[0]["source"] == "guest"
    assert items[1]["source"] == "staff"
    assert items[1]["kind"] == "idea"
    assert items[0]["created_at"].endswith("Z")
    for item in items:
        assert set(item) == {"id", "bar_slug", "source", "kind", "message", "created_at"}


def test_feedback_digest_filters_by_window_source_and_bar(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ERROR_MONITOR_TOKEN", TOKEN)
    _insert_bar(db, "bar-1", "demo-bar")
    _insert_bar(db, "bar-2", "other-bar")
    _insert_feedback(db, "recent-guest", "bar-1", source="guest", minutes_ago=10)
    _insert_feedback(db, "recent-staff", "bar-1", source="staff", minutes_ago=20)
    _insert_feedback(db, "other-staff", "bar-2", source="staff", minutes_ago=30)
    _insert_feedback(db, "old-guest", "bar-1", source="guest", minutes_ago=200 * 60)
    headers = {"Authorization": f"Bearer {TOKEN}"}

    response = client.get(
        "/api/internal/feedback-digest?window_hours=168", headers=headers
    )
    assert {item["id"] for item in response.json()["items"]} == {
        "recent-guest",
        "recent-staff",
        "other-staff",
    }

    response = client.get("/api/internal/feedback-digest?source=staff", headers=headers)
    assert {item["id"] for item in response.json()["items"]} == {
        "recent-staff",
        "other-staff",
    }

    response = client.get("/api/internal/feedback-digest?bar_slug=other-bar", headers=headers)
    assert {item["id"] for item in response.json()["items"]} == {"other-staff"}

    response = client.get(
        "/api/internal/feedback-digest?source=staff&bar_slug=demo-bar", headers=headers
    )
    assert {item["id"] for item in response.json()["items"]} == {"recent-staff"}

    response = client.get(
        "/api/internal/feedback-digest?bar_slug=unknown-bar", headers=headers
    )
    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["count"] == 0


def test_feedback_digest_bounds_limit_and_truncates_message(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ERROR_MONITOR_TOKEN", TOKEN)
    _insert_bar(db, "bar-1", "demo-bar")
    _insert_feedback(db, "f1", "bar-1", message="a" * 600, minutes_ago=5)
    _insert_feedback(db, "f2", "bar-1", message="second", minutes_ago=10)
    headers = {"Authorization": f"Bearer {TOKEN}"}

    response = client.get("/api/internal/feedback-digest?limit=1", headers=headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["limit"] == 1
    assert payload["count"] == 1
    assert len(payload["items"]) == 1
    assert payload["items"][0]["message"] == "a" * 500

    for query in ("window_hours=0", "window_hours=721", "limit=0", "limit=501", "source=bot"):
        response = client.get(f"/api/internal/feedback-digest?{query}", headers=headers)
        assert response.status_code == 422, query
