"""Tests for the bearer-protected internal error digest endpoint (issue #54)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from local_db import LocalDatabase

TOKEN = "monitor-test-token"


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
