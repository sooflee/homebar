from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from local_db import LocalDatabase

NOW = "2026-12-21T00:00:00Z"
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")
EVENTS = ("menu_viewed", "cart_opened", "order_placed", "orders_viewed")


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


def test_record_funnel_event_stores_known_bar(client: TestClient, db: LocalDatabase) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    response = client.post(
        "/api/bars/funnel-events",
        json={"event": "menu_viewed", "bar_slug": " demo-bar "},
    )

    assert response.status_code == 202
    payload = response.json()
    assert set(payload) == {"id"}
    event_id = payload["id"]
    assert UUID4_HEX.match(event_id)

    row = asyncio.run(db.fetch_one("SELECT * FROM funnel_events WHERE id = ?", (event_id,)))
    assert row is not None
    assert row["bar_id"] == "bar-demo"
    assert row["event"] == "menu_viewed"
    assert TIMESTAMP_Z.match(row["created_at"])


def test_record_funnel_event_all_four_events(client: TestClient, db: LocalDatabase) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    for event in EVENTS:
        response = client.post(
            "/api/bars/funnel-events",
            json={"event": event, "bar_slug": "demo-bar"},
        )
        assert response.status_code == 202
        assert UUID4_HEX.match(response.json()["id"])

    rows = asyncio.run(
        db.fetch_all("SELECT event FROM funnel_events ORDER BY rowid ASC")
    )
    assert [row["event"] for row in rows] == list(EVENTS)


@pytest.mark.parametrize("bar_slug", [None, "", "   ", "no-such-bar"])
def test_record_funnel_event_unknown_or_missing_bar_stores_null(
    client: TestClient, db: LocalDatabase, bar_slug: str | None
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")
    body: dict[str, object] = {"event": "menu_viewed"}
    if bar_slug is not None:
        body["bar_slug"] = bar_slug

    response = client.post("/api/bars/funnel-events", json=body)

    assert response.status_code == 202
    row = asyncio.run(
        db.fetch_one("SELECT * FROM funnel_events WHERE id = ?", (response.json()["id"],))
    )
    assert row is not None
    assert row["bar_id"] is None

    bars = asyncio.run(db.fetch_one("SELECT COUNT(*) AS count FROM bars"))
    assert bars is not None
    assert bars["count"] == 1


@pytest.mark.parametrize(
    "body",
    [
        {"event": "unknown_event"},
        {"event": "menu_viewed", "bar_slug": "s" * 101},
        {"event": "menu_viewed", "guest_token": "secret"},
        {"event": "menu_viewed", "ip": "127.0.0.1"},
        {"event": "menu_viewed", "user_agent": "test-agent"},
        {"event": "menu_viewed", "bar_slug": "demo-bar", "metadata": {"x": 1}},
        {"bar_slug": "demo-bar"},
        {},
    ],
)
def test_record_funnel_event_rejects_invalid_payloads(
    client: TestClient, db: LocalDatabase, body: dict
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    response = client.post("/api/bars/funnel-events", json=body)

    assert response.status_code == 422
    assert "detail" in response.json()
    count = asyncio.run(db.fetch_one("SELECT COUNT(*) AS count FROM funnel_events"))
    assert count is not None
    assert count["count"] == 0


def test_funnel_events_table_has_only_privacy_safe_columns(db: LocalDatabase) -> None:
    columns = asyncio.run(db.fetch_all("PRAGMA table_info(funnel_events)"))
    assert [column["name"] for column in columns] == [
        "id",
        "bar_id",
        "event",
        "created_at",
    ]


def test_record_funnel_event_rate_limits_per_bar_and_event(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")
    _insert_bar(db, "bar-other", "other-bar")
    body = {"event": "menu_viewed", "bar_slug": "demo-bar"}

    for index in range(60):
        assert client.post(
            "/api/bars/funnel-events",
            json=body,
            headers={"cf-connecting-ip": f"198.51.100.{index + 1}"},
        ).status_code == 202

    limited = client.post(
        "/api/bars/funnel-events",
        json=body,
        headers={"cf-connecting-ip": "198.51.100.99"},
    )
    assert limited.status_code == 429
    assert limited.json() == {"detail": "Too many requests"}
    count = asyncio.run(
        db.fetch_one(
            "SELECT COUNT(*) AS count FROM funnel_events WHERE bar_id = ? AND event = ?",
            ("bar-demo", "menu_viewed"),
        )
    )
    assert count is not None
    assert count["count"] == 60

    other_event = client.post(
        "/api/bars/funnel-events",
        json={"event": "cart_opened", "bar_slug": "demo-bar"},
    )
    assert other_event.status_code == 202
    other_bar = client.post(
        "/api/bars/funnel-events",
        json={"event": "menu_viewed", "bar_slug": "other-bar"},
    )
    assert other_bar.status_code == 202
    unknown_bar = client.post(
        "/api/bars/funnel-events",
        json={"event": "menu_viewed", "bar_slug": "no-such-bar"},
    )
    assert unknown_bar.status_code == 202


def test_record_funnel_event_prunes_old_rows(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    old = (datetime.now(UTC) - timedelta(days=200)).strftime("%Y-%m-%dT%H:%M:%SZ")
    asyncio.run(
        db.execute(
            "INSERT INTO funnel_events (id, bar_id, event, created_at) VALUES (?, ?, ?, ?)",
            ("old-event", "bar-demo", "menu_viewed", old),
        )
    )

    response = client.post(
        "/api/bars/funnel-events",
        json={"event": "menu_viewed", "bar_slug": "demo-bar"},
    )

    assert response.status_code == 202
    rows = asyncio.run(db.fetch_all("SELECT id FROM funnel_events"))
    assert [row["id"] for row in rows] == [response.json()["id"]]

@pytest.mark.parametrize(
    "body",
    [
        {"event": "menu_viewed", "bar_slug": "\ud800"},
        {"event": "\ud800"},
        {"event": "menu_viewed", "\ud800": "x"},
    ],
)
def test_record_funnel_event_rejects_non_utf8_encodable_strings(
    client: TestClient, db: LocalDatabase, body: dict
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    response = _post_json_ascii(client, "/api/bars/funnel-events", body)

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid UTF-8 string"}
    assert _count(db, "funnel_events") == 0
    assert _count(db, "server_errors") == 0


def test_record_funnel_event_is_rate_limited_per_client_before_bar_budget(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")
    body = {"event": "menu_viewed", "bar_slug": "demo-bar"}
    client_a = {"cf-connecting-ip": "203.0.113.10"}
    client_b = {"cf-connecting-ip": "203.0.113.11"}

    for _ in range(10):
        assert client.post(
            "/api/bars/funnel-events", json=body, headers=client_a
        ).status_code == 202

    throttled = client.post("/api/bars/funnel-events", json=body, headers=client_a)
    assert throttled.status_code == 429
    assert throttled.json() == {"detail": "Too many requests"}

    assert client.post(
        "/api/bars/funnel-events", json=body, headers=client_b
    ).status_code == 202

    # Fill the remaining bar budget from distinct clients; a fresh client is then capped
    # by the bar+event cap rather than its own sub-budget.
    for index in range(49):
        assert client.post(
            "/api/bars/funnel-events",
            json=body,
            headers={"cf-connecting-ip": f"203.0.114.{index + 1}"},
        ).status_code == 202
    bar_limited = client.post(
        "/api/bars/funnel-events",
        json=body,
        headers={"cf-connecting-ip": "203.0.115.1"},
    )
    assert bar_limited.status_code == 429
    count = asyncio.run(
        db.fetch_one(
            "SELECT COUNT(*) AS count FROM funnel_events "
            "WHERE bar_id = ? AND event = ?",
            ("bar-demo", "menu_viewed"),
        )
    )
    assert count is not None
    assert count["count"] == 60


def test_record_funnel_event_null_bar_is_rate_limited_per_client(
    client: TestClient, db: LocalDatabase
) -> None:
    body = {"event": "menu_viewed"}
    client_a = {"cf-connecting-ip": "203.0.113.20"}
    client_b = {"cf-connecting-ip": "203.0.113.21"}

    for _ in range(10):
        assert client.post(
            "/api/bars/funnel-events", json=body, headers=client_a
        ).status_code == 202
    assert client.post(
        "/api/bars/funnel-events", json=body, headers=client_a
    ).status_code == 429
    assert client.post(
        "/api/bars/funnel-events", json=body, headers=client_b
    ).status_code == 202
