from __future__ import annotations

import asyncio
import re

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
