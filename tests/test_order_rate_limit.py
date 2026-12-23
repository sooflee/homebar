from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import error_store
from local_db import LocalDatabase

NOW = "2026-12-21T00:00:00Z"
HEX64 = re.compile(r"^[0-9a-f]{64}$")
CLOCK_START = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)


def _insert_bar(db: LocalDatabase, bar_id: str, slug: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, "My Bar", "", "USD", 0, NOW, NOW),
        )
    )


def _insert_drink(db: LocalDatabase, drink_id: str, bar_id: str, name: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, name, price_cents, is_available, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (drink_id, bar_id, name, 1200, 1, NOW, NOW),
        )
    )


def _order_body(guest_token: str, drink_id: str) -> dict[str, object]:
    return {
        "guest_token": guest_token,
        "guest_name": "Guest",
        "items": [{"drink_id": drink_id, "quantity": 1}],
    }


def _count(db: LocalDatabase, table: str) -> int:
    row = asyncio.run(db.fetch_one(f"SELECT COUNT(*) AS count FROM {table}"))
    assert row is not None
    return int(row["count"])


def _order_counts(db: LocalDatabase) -> tuple[int, int, int]:
    return (
        _count(db, "orders"),
        _count(db, "order_items"),
        _count(db, "order_events"),
    )


def _key(scope: str, bar_id: str, identity: str, window_key: str) -> str:
    return hashlib.sha256(
        f"order-{scope}|{bar_id}|{identity}|{window_key}".encode()
    ).hexdigest()


@pytest.fixture
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> dict[str, datetime]:
    clock = {"now": CLOCK_START}
    monkeypatch.setattr(error_store, "_utcnow", lambda: clock["now"])
    return clock


def test_create_order_is_rate_limited_per_guest_token_and_inserts_nothing_on_overflow(
    client: TestClient,
    db: LocalDatabase,
    fixed_clock: dict[str, datetime],
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni")
    token = "guest-secret-token-abc"
    ip = "203.0.113.5"
    headers = {"CF-Connecting-IP": ip}
    body = _order_body(token, "drink-1")

    for _ in range(error_store.ORDER_RATE_MAX_PER_GUEST_TOKEN):
        response = client.post("/api/bars/my-bar/orders", json=body, headers=headers)
        assert response.status_code == 201

    counts_before = _order_counts(db)
    assert counts_before == (10, 10, 10)

    blocked = client.post("/api/bars/my-bar/orders", json=body, headers=headers)
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": "Too many requests"}
    assert blocked.headers["Retry-After"] == "60"
    assert _order_counts(db) == counts_before

    columns = [
        row["name"]
        for row in asyncio.run(db.fetch_all("PRAGMA table_info(order_rate_limits)"))
    ]
    assert columns == ["key", "count", "expires_at"]

    rows = asyncio.run(
        db.fetch_all("SELECT key, count, expires_at FROM order_rate_limits")
    )
    assert len(rows) == 2
    assert {row["key"] for row in rows} == {
        _key("guest", "bar-1", token, "2026-12-23T12:00:00Z"),
        _key("ip", "bar-1", ip, "2026-12-23T12:00:00Z"),
    }
    for row in rows:
        assert HEX64.match(row["key"])
        assert ip not in row["key"]
        assert token not in row["key"]
        assert row["expires_at"] == "2026-12-23T12:01:00Z"
    serialized = json.dumps(rows)
    assert ip not in serialized
    assert token not in serialized
    assert "bar-1" not in serialized

    by_key = {row["key"]: row["count"] for row in rows}
    assert by_key[_key("guest", "bar-1", token, "2026-12-23T12:00:00Z")] == 11
    assert by_key[_key("ip", "bar-1", ip, "2026-12-23T12:00:00Z")] == 10

    other_guest = client.post(
        "/api/bars/my-bar/orders",
        json=_order_body("another-guest-token", "drink-1"),
        headers=headers,
    )
    assert other_guest.status_code == 201

    fixed_clock["now"] = CLOCK_START + timedelta(seconds=61)
    after_window = client.post(
        "/api/bars/my-bar/orders", json=body, headers=headers
    )
    assert after_window.status_code == 201


def test_create_order_allows_shared_wifi_burst_and_limits_per_ip_bar(
    client: TestClient,
    db: LocalDatabase,
    fixed_clock: dict[str, datetime],
) -> None:
    _insert_bar(db, "bar-a", "bar-a")
    _insert_bar(db, "bar-b", "bar-b")
    _insert_drink(db, "drink-a", "bar-a", "Negroni")
    _insert_drink(db, "drink-b", "bar-b", "Margarita")
    ip = "198.51.100.10"
    headers = {"CF-Connecting-IP": ip}

    for index in range(error_store.ORDER_RATE_MAX_PER_IP):
        response = client.post(
            "/api/bars/bar-a/orders",
            json=_order_body(f"guest-{index}", "drink-a"),
            headers=headers,
        )
        assert response.status_code == 201

    blocked = client.post(
        "/api/bars/bar-a/orders",
        json=_order_body("guest-120", "drink-a"),
        headers=headers,
    )
    assert blocked.status_code == 429

    other_bar = client.post(
        "/api/bars/bar-b/orders",
        json=_order_body("guest-120", "drink-b"),
        headers=headers,
    )
    assert other_bar.status_code == 201

    other_ip = client.post(
        "/api/bars/bar-a/orders",
        json=_order_body("guest-120", "drink-a"),
        headers={"CF-Connecting-IP": "198.51.100.11"},
    )
    assert other_ip.status_code == 201


def test_create_order_rate_limit_is_isolated_per_bar_for_same_guest_token(
    client: TestClient,
    db: LocalDatabase,
    fixed_clock: dict[str, datetime],
) -> None:
    _insert_bar(db, "bar-a", "bar-a")
    _insert_bar(db, "bar-b", "bar-b")
    _insert_drink(db, "drink-a", "bar-a", "Negroni")
    _insert_drink(db, "drink-b", "bar-b", "Margarita")
    headers = {"CF-Connecting-IP": "203.0.113.9"}
    body_a = _order_body("shared-token", "drink-a")
    body_b = _order_body("shared-token", "drink-b")

    for _ in range(error_store.ORDER_RATE_MAX_PER_GUEST_TOKEN):
        assert (
            client.post("/api/bars/bar-a/orders", json=body_a, headers=headers).status_code
            == 201
        )
    assert (
        client.post("/api/bars/bar-a/orders", json=body_a, headers=headers).status_code
        == 429
    )
    assert (
        client.post("/api/bars/bar-b/orders", json=body_b, headers=headers).status_code
        == 201
    )


def test_order_rate_limit_counts_are_bounded_and_pruned(
    client: TestClient,
    db: LocalDatabase,
    fixed_clock: dict[str, datetime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    _insert_drink(db, "drink-1", "bar-1", "Negroni")
    expired_keys = ["expired-1", "expired-2"]
    future_keys = [f"future-{index}" for index in range(8)]
    for key in expired_keys:
        asyncio.run(
            db.execute(
                "INSERT INTO order_rate_limits (key, count, expires_at) VALUES (?, ?, ?)",
                (key, 1, "2026-12-23T11:59:00Z"),
            )
        )
    for key in future_keys:
        asyncio.run(
            db.execute(
                "INSERT INTO order_rate_limits (key, count, expires_at) VALUES (?, ?, ?)",
                (key, 1, "2026-12-23T12:01:00Z"),
            )
        )
    monkeypatch.setattr(error_store, "ORDER_RATE_LIMIT_MAX_ROWS", 5)

    response = client.post(
        "/api/bars/my-bar/orders",
        json=_order_body("guest-token", "drink-1"),
        headers={"CF-Connecting-IP": "203.0.113.5"},
    )
    assert response.status_code == 201

    rows = asyncio.run(db.fetch_all("SELECT key FROM order_rate_limits"))
    remaining = {row["key"] for row in rows}
    assert len(rows) <= 5
    assert not remaining.intersection(expired_keys)
    assert remaining >= {
        _key("guest", "bar-1", "guest-token", "2026-12-23T12:00:00Z"),
        _key("ip", "bar-1", "203.0.113.5", "2026-12-23T12:00:00Z"),
    }


def test_create_order_unknown_bar_returns_404_without_consuming_budget(
    client: TestClient,
    db: LocalDatabase,
    fixed_clock: dict[str, datetime],
) -> None:
    for _ in range(error_store.ORDER_RATE_MAX_PER_GUEST_TOKEN + 1):
        response = client.post(
            "/api/bars/no-such-bar/orders",
            json=_order_body("guest-token", "drink-1"),
            headers={"CF-Connecting-IP": "203.0.113.5"},
        )
        assert response.status_code == 404
    assert _count(db, "order_rate_limits") == 0
