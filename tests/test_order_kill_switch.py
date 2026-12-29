from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from auth import hash_shift_code
from local_db import LocalDatabase
from main import create_app

SECRET = "test-session-secret"
NOW = "2026-12-21T00:00:00Z"
PATHS = ("slug", "table", "staff")


@pytest.fixture(autouse=True)
def env_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    monkeypatch.delenv("PAYMENTS_KILL_SWITCH", raising=False)


def _client(db: LocalDatabase) -> TestClient:
    app = create_app()
    app.state.db = db
    return TestClient(app)


def _insert_bar(
    db: LocalDatabase, bar_id: str, slug: str, *, payments_enabled: int
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, "My Bar", "", "USD", payments_enabled, NOW, NOW),
        )
    )


def _insert_drink(db: LocalDatabase, drink_id: str, bar_id: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, name, price_cents, is_available, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            (drink_id, bar_id, "Negroni", 1200, NOW, NOW),
        )
    )


def _insert_table(
    db: LocalDatabase, table_id: str, bar_id: str, qr_token: str
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO tables (id, bar_id, label, qr_token, is_active, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            (table_id, bar_id, "4", qr_token, NOW, NOW),
        )
    )


def _insert_shift_code(db: LocalDatabase, bar_id: str, code: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO shift_codes (id, bar_id, code_hash, label, role, created_by, "
            "created_at, expires_at, revoked_at) VALUES (?, ?, ?, ?, ?, NULL, ?, NULL, NULL)",
            (f"shift-{bar_id}", bar_id, hash_shift_code(code), "Code", "bartender", NOW),
        )
    )


def _counts(db: LocalDatabase) -> tuple[int, int, int]:
    counts = []
    for table in ("orders", "order_items", "order_events"):
        row = asyncio.run(db.fetch_one(f"SELECT COUNT(*) AS count FROM {table}"))
        assert row is not None
        counts.append(row["count"])
    return tuple(counts)


def _submit_order(
    client: TestClient, path: str, *, guest_token: str = "guest-token"
) -> object:
    if path == "slug":
        return client.post(
            "/api/bars/my-bar/orders",
            json={
                "guest_token": guest_token,
                "guest_name": "Alex",
                "items": [{"drink_id": "drink-1", "quantity": 1}],
            },
        )
    if path == "table":
        return client.post(
            "/api/bars/_tables/qr-token/orders",
            json={
                "guest_token": guest_token,
                "guest_name": "Alex",
                "items": [{"drink_id": "drink-1", "quantity": 1}],
            },
        )
    login = client.post("/api/staff/session", json={"code": "BAR1-CODE-0001"})
    assert login.status_code == 200
    return client.post(
        "/api/staff/orders",
        json={
            "guest_name": "Alex",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    )


def _seed(db: LocalDatabase, *, payments_enabled: int) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=payments_enabled)
    _insert_drink(db, "drink-1", "bar-1")
    _insert_table(db, "table-1", "bar-1", "qr-token")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0001")


@pytest.mark.parametrize("path", PATHS)
def test_kill_switch_blocks_payments_enabled_order_creation(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    _seed(db, payments_enabled=1)
    monkeypatch.setenv("PAYMENTS_KILL_SWITCH", "1")
    response = _submit_order(_client(db), path)
    assert response.status_code == 503
    assert response.json() == {"detail": "Payments are unavailable"}
    assert _counts(db) == (0, 0, 0)


@pytest.mark.parametrize("path", PATHS)
def test_kill_switch_allows_payments_disabled_order_creation(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    _seed(db, payments_enabled=0)
    monkeypatch.setenv("PAYMENTS_KILL_SWITCH", "1")
    response = _submit_order(_client(db), path)
    assert response.status_code == 201
    assert response.json()["payment_status"] == "not_required"
    assert _counts(db) == (1, 1, 1)


@pytest.mark.parametrize("path", PATHS)
def test_clearing_kill_switch_restores_order_creation(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    _seed(db, payments_enabled=1)
    monkeypatch.setenv("PAYMENTS_KILL_SWITCH", "1")
    client = _client(db)
    blocked = _submit_order(client, path)
    assert blocked.status_code == 503
    assert _counts(db) == (0, 0, 0)

    monkeypatch.setenv("PAYMENTS_KILL_SWITCH", "0")
    response = _submit_order(client, path)
    assert response.status_code == 201
    assert response.json()["payment_status"] == "unpaid"
    assert _counts(db) == (1, 1, 1)
