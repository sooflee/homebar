from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import error_store
from local_db import LocalDatabase

NOW = "2026-12-21T00:00:00Z"
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")

RECORD_KEYS = {"id", "bar_id", "route", "error_name", "error_message", "release", "created_at"}


def _insert_bar(db: LocalDatabase, bar_id: str, slug: str, name: str = "My Bar") -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, name, "", "USD", 0, NOW, NOW),
        )
    )


def _count(db: LocalDatabase, table: str) -> int:
    row = asyncio.run(db.fetch_one(f"SELECT COUNT(*) AS count FROM {table}"))
    assert row is not None
    return row["count"]


def _post_json_ascii(client: TestClient, path: str, body: dict):
    """Send JSON with ``\\uXXXX`` escapes (httpx's json= uses ensure_ascii=False)."""
    return client.post(
        path,
        content=json.dumps(body).encode("ascii"),
        headers={"Content-Type": "application/json"},
    )


def _client_error_logs(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "homebar.client_errors"
    ]


def test_report_client_error_stores_and_logs(
    client: TestClient, db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")
    caplog.set_level(logging.WARNING)

    response = client.post(
        "/api/bars/client-errors",
        json={
            "route": "/b/demo-bar?x=1#frag",
            "error_name": " TypeError ",
            "error_message": "  boom  ",
            "bar_slug": " demo-bar ",
        },
    )

    assert response.status_code == 202
    payload = response.json()
    assert set(payload) == {"id"}
    error_id = payload["id"]
    assert UUID4_HEX.match(error_id)

    row = asyncio.run(
        db.fetch_one("SELECT * FROM client_errors WHERE id = ?", (error_id,))
    )
    assert row is not None
    assert row["id"] == error_id
    assert row["bar_id"] == "bar-demo"
    assert row["route"] == "/b/demo-bar"
    assert row["error_name"] == "TypeError"
    assert row["error_message"] == "boom"
    assert row["release"] == "dev"
    assert TIMESTAMP_Z.match(row["created_at"])

    logs = _client_error_logs(caplog)
    assert len(logs) == 1
    assert logs[0].startswith("client_error ")
    logged = json.loads(logs[0].split(" ", 1)[1])
    assert logged == {
        "id": row["id"],
        "bar_id": row["bar_id"],
        "route": row["route"],
        "error_name": row["error_name"],
        "error_message": row["error_message"],
        "release": "dev",
        "created_at": row["created_at"],
    }


def test_report_client_error_unknown_or_missing_bar_stores_null_bar_id(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    for bar_slug in (None, "", "   ", "no-such-bar"):
        body: dict[str, object] = {
            "route": "/b/whatever",
            "error_name": "Error",
            "error_message": "boom",
        }
        if bar_slug is not None:
            body["bar_slug"] = bar_slug
        response = client.post("/api/bars/client-errors", json=body)
        assert response.status_code == 202
        row = asyncio.run(
            db.fetch_one("SELECT * FROM client_errors WHERE id = ?", (response.json()["id"],))
        )
        assert row is not None
        assert row["bar_id"] is None

    bars = asyncio.run(db.fetch_one("SELECT COUNT(*) AS count FROM bars"))
    assert bars is not None
    assert bars["count"] == 1


def test_report_client_error_redacts_and_strips_guest_token(
    client: TestClient, db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")
    caplog.set_level(logging.WARNING)

    response = client.post(
        "/api/bars/client-errors",
        json={
            "route": "/b/demo-bar?guest_token=route-secret#frag",
            "error_name": "Error",
            "error_message": (
                "boom guest_token=secret123&next=1 GUEST_TOKEN=abc123 rest"
            ),
            "bar_slug": "demo-bar",
            "guest_token": "extra-secret",
        },
    )

    assert response.status_code == 202
    assert set(response.json()) == {"id"}
    assert "extra-secret" not in json.dumps(response.json())

    row = asyncio.run(
        db.fetch_one("SELECT * FROM client_errors WHERE id = ?", (response.json()["id"],))
    )
    assert row is not None
    assert row["route"] == "/b/demo-bar"
    assert row["error_message"] == (
        "boom guest_token=[redacted]&next=1 guest_token=[redacted] rest"
    )
    assert "secret123" not in row["error_message"]
    assert "route-secret" not in row["route"]

    logs = _client_error_logs(caplog)
    assert len(logs) == 1
    serialized = logs[0].split(" ", 1)[1]
    assert "extra-secret" not in serialized
    logged = json.loads(serialized)
    assert set(logged) == RECORD_KEYS
    assert logged["error_message"] == row["error_message"]


@pytest.mark.parametrize(
    "body",
    [
        {"route": "a" * 201, "error_name": "Error"},
        {"route": "/", "error_name": "E" * 101},
        {"route": "/", "error_name": "Error", "error_message": "m" * 501},
        {"route": "   ", "error_name": "Error"},
        {"route": "/", "error_name": "   "},
        {"error_name": "Error"},
        {"route": "/"},
        {},
    ],
)
def test_report_client_error_rejects_invalid_payloads(
    client: TestClient, db: LocalDatabase, caplog: pytest.LogCaptureFixture, body: dict
) -> None:
    caplog.set_level(logging.WARNING)

    response = client.post("/api/bars/client-errors", json=body)

    assert response.status_code == 422
    assert "detail" in response.json()
    count = asyncio.run(db.fetch_one("SELECT COUNT(*) AS count FROM client_errors"))
    assert count is not None
    assert count["count"] == 0
    assert _client_error_logs(caplog) == []


def test_report_client_error_stores_explicit_release_and_prunes_old_rows(
    client: TestClient, db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    asyncio.run(
        db.execute(
            "INSERT INTO client_errors (id, bar_id, route, error_name, error_message, "
            "release, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("old-row", None, "/old", "OldError", "old", "", "2000-01-01T00:00:00Z"),
        )
    )

    response = client.post(
        "/api/bars/client-errors",
        json={
            "route": "/b/demo-bar",
            "error_name": "Error",
            "error_message": "boom",
            "release": "abc1234",
        },
    )

    assert response.status_code == 202
    rows = asyncio.run(db.fetch_all("SELECT id, release FROM client_errors"))
    assert [row["id"] for row in rows] == [response.json()["id"]]
    assert rows[0]["release"] == "abc1234"
    logged = json.loads(_client_error_logs(caplog)[0].split(" ", 1)[1])
    assert logged["release"] == "abc1234"
    assert set(logged) == RECORD_KEYS


@pytest.mark.parametrize(
    "overrides",
    [
        {"route": "javascript:[x](https://evil.example)"},
        {"route": "no-leading-slash"},
        {"route": "/b/x`[y]"},
        {"route": "/b/x@victim"},
        {"route": "/b/x\nnext"},
        {"error_name": "E`[x](https://evil)"},
        {"error_name": "TypeError @sooflee"},
        {"error_name": "<img src=x>"},
        {"release": "anything"},
        {"release": "abc"},
        {"release": "v1.2.3"},
        {"release": "@evil"},
    ],
)
def test_report_client_error_rejects_malicious_route_name_and_release(
    client: TestClient,
    db: LocalDatabase,
    caplog: pytest.LogCaptureFixture,
    overrides: dict[str, str],
) -> None:
    caplog.set_level(logging.WARNING)
    body = {
        "route": "/b/demo-bar",
        "error_name": "TypeError",
        "error_message": "boom",
        **overrides,
    }

    response = client.post("/api/bars/client-errors", json=body)

    assert response.status_code == 422
    assert "detail" in response.json()
    count = asyncio.run(db.fetch_one("SELECT COUNT(*) AS count FROM client_errors"))
    assert count is not None
    assert count["count"] == 0
    assert _client_error_logs(caplog) == []


def test_report_client_error_strips_control_chars_and_normalizes_release(
    client: TestClient, db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    full_sha = "abcdef0123456789abcdef0123456789abcdef01"

    response = client.post(
        "/api/bars/client-errors",
        json={
            "route": "/b/demo-bar?guest_token=route-secret#frag",
            "error_name": "TypeError",
            "error_message": "a\x00b\nc\td\x7fe guest_token=secret123&next=1",
            "release": full_sha,
        },
    )

    assert response.status_code == 202
    row = asyncio.run(
        db.fetch_one("SELECT * FROM client_errors WHERE id = ?", (response.json()["id"],))
    )
    assert row is not None
    assert row["route"] == "/b/demo-bar"
    assert row["error_message"] == "a b c d e guest_token=[redacted]&next=1"
    assert all(ch.isprintable() for ch in row["error_message"])
    assert "\n" not in row["error_message"]
    assert "secret123" not in row["error_message"]
    assert row["release"] == full_sha[:7]

    logged = json.loads(_client_error_logs(caplog)[0].split(" ", 1)[1])
    assert logged["release"] == full_sha[:7]
    assert logged["error_message"] == row["error_message"]


def test_report_client_error_rate_limits_flood_and_preserves_rows(
    client: TestClient,
    db: LocalDatabase,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.WARNING)
    clock = {"now": datetime.now(UTC).replace(microsecond=0)}
    monkeypatch.setattr(error_store, "_utcnow", lambda: clock["now"])
    genuine_created = clock["now"].strftime("%Y-%m-%dT%H:%M:%SZ")
    asyncio.run(
        db.execute(
            "INSERT INTO client_errors (id, bar_id, route, error_name, error_message, "
            "release, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("genuine", None, "/b/demo-bar", "GenuineError", "real", "dev", genuine_created),
        )
    )
    body = {
        "route": "/b/demo-bar",
        "error_name": "TypeError",
        "error_message": "boom",
    }
    headers = {"CF-Connecting-IP": "203.0.113.5"}

    for _ in range(error_store.CLIENT_ERROR_RATE_LIMIT):
        response = client.post("/api/bars/client-errors", json=body, headers=headers)
        assert response.status_code == 202

    rate_limited = client.post("/api/bars/client-errors", json=body, headers=headers)
    assert rate_limited.status_code == 429
    assert rate_limited.json() == {"detail": "Too many error reports"}
    assert rate_limited.headers["Retry-After"] == "60"

    rows = asyncio.run(db.fetch_all("SELECT id FROM client_errors"))
    assert len(rows) == error_store.CLIENT_ERROR_RATE_LIMIT + 1
    assert any(row["id"] == "genuine" for row in rows)
    assert len(_client_error_logs(caplog)) == error_store.CLIENT_ERROR_RATE_LIMIT

    keys = [
        row["key"]
        for row in asyncio.run(db.fetch_all("SELECT key FROM client_error_rate_limits"))
    ]
    assert len(keys) == 1
    assert re.fullmatch(r"[0-9a-f]{64}", keys[0])
    assert keys[0] != "203.0.113.5"
    assert "203.0.113.5" not in keys[0]

    other_ip = client.post(
        "/api/bars/client-errors",
        json=body,
        headers={"CF-Connecting-IP": "198.51.100.7"},
    )
    assert other_ip.status_code == 202
    assert len(_client_error_logs(caplog)) == error_store.CLIENT_ERROR_RATE_LIMIT + 1

    clock["now"] += timedelta(seconds=error_store.CLIENT_ERROR_RATE_WINDOW_SECONDS + 1)
    after_window = client.post("/api/bars/client-errors", json=body, headers=headers)
    assert after_window.status_code == 202
    assert len(_client_error_logs(caplog)) == error_store.CLIENT_ERROR_RATE_LIMIT + 2

@pytest.mark.parametrize(
    "overrides",
    [
        {"route": "/\ud800"},
        {"error_name": "Error\ud800"},
        {"error_message": "boom\ud800"},
        {"bar_slug": "demo\ud800"},
        {"release": "dev\ud800"},
        {"route": "/" + "x" * 200 + "\ud800"},
    ],
)
def test_report_client_error_rejects_non_utf8_encodable_strings(
    client: TestClient, db: LocalDatabase, overrides: dict
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")
    body = {
        "route": "/b/demo-bar",
        "error_name": "TypeError",
        "error_message": "boom",
        **overrides,
    }

    response = _post_json_ascii(client, "/api/bars/client-errors", body)

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid UTF-8 string"}
    assert _count(db, "client_errors") == 0
    assert _count(db, "server_errors") == 0
