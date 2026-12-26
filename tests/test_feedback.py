from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from auth import hash_shift_code
from local_db import LocalDatabase
from main import create_app

SECRET = "test-session-secret"
NOW = "2026-12-21T00:00:00Z"
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
FEEDBACK_KEYS = {"id", "bar_id", "source", "kind", "message", "created_at"}


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)


def _insert_bar(db: LocalDatabase, bar_id: str, slug: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, "My Bar", "", "USD", 0, NOW, NOW),
        )
    )


def _insert_shift_code(db: LocalDatabase, bar_id: str, code: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO shift_codes (id, bar_id, code_hash, label, role, created_by, "
            "created_at, expires_at, revoked_at) VALUES (?, ?, ?, ?, ?, NULL, ?, NULL, NULL)",
            (f"shift-{bar_id}", bar_id, hash_shift_code(code), "Bartender", "bartender", NOW),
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


def _feedback_count(db: LocalDatabase, bar_id: str | None = None) -> int:
    if bar_id is None:
        row = asyncio.run(db.fetch_one("SELECT COUNT(*) AS count FROM feedback"))
    else:
        row = asyncio.run(
            db.fetch_one("SELECT COUNT(*) AS count FROM feedback WHERE bar_id = ?", (bar_id,))
        )
    assert row is not None
    return row["count"]


def test_guest_feedback_persists_without_pii_or_guest_token(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    response = client.post(
        "/api/bars/demo-bar/feedback",
        json={
            "message": "  Please add a cider  ",
            "guest_token": "secret-guest-token",
        },
    )

    assert response.status_code == 201
    payload = response.json()
    assert set(payload) == FEEDBACK_KEYS
    assert UUID4_HEX.match(payload["id"])
    assert payload["bar_id"] == "bar-demo"
    assert payload["source"] == "guest"
    assert payload["kind"] == "bug"
    assert payload["message"] == "Please add a cider"
    assert TIMESTAMP_Z.match(payload["created_at"])

    row = asyncio.run(db.fetch_one("SELECT * FROM feedback WHERE id = ?", (payload["id"],)))
    assert row is not None
    assert set(row) == FEEDBACK_KEYS
    assert row["bar_id"] == "bar-demo"
    assert row["source"] == "guest"
    assert row["kind"] == "bug"
    assert row["message"] == "Please add a cider"
    assert row["created_at"] == payload["created_at"]
    assert "secret-guest-token" not in " ".join(str(value) for value in row.values())

    columns = asyncio.run(db.fetch_all("PRAGMA table_info(feedback)"))
    assert {column["name"] for column in columns} == FEEDBACK_KEYS


def test_guest_feedback_rejects_unknown_bar_and_invalid_payloads(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    unknown_bar = client.post(
        "/api/bars/no-such-bar/feedback", json={"kind": "bug", "message": "test"}
    )
    assert unknown_bar.status_code == 404
    assert unknown_bar.json() == {"detail": "Bar not found"}

    for body in (
        {"kind": "bug", "message": ""},
        {"kind": "bug", "message": "   "},
        {"kind": "bug", "message": "x" * 501},
        {"kind": "other", "message": "test"},
    ):
        response = client.post("/api/bars/demo-bar/feedback", json=body)
        assert response.status_code == 422
        assert "detail" in response.json()

    assert _feedback_count(db) == 0


def test_staff_feedback_requires_session(client: TestClient, db: LocalDatabase) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    response = client.post("/api/staff/feedback", json={"kind": "idea", "message": "test"})

    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}
    assert _feedback_count(db) == 0


def test_staff_feedback_uses_session_bar(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "bar-one")
    _insert_bar(db, "bar-2", "bar-two")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0001")

    app = create_app()
    app.state.db = db
    with TestClient(app) as staff_client:
        login = staff_client.post("/api/staff/session", json={"code": "BAR1-CODE-0001"})
        assert login.status_code == 200
        response = staff_client.post(
            "/api/staff/feedback",
            json={"kind": "idea", "message": "  Queue cards are great  ", "bar_id": "bar-2"},
        )

    assert response.status_code == 201
    payload = response.json()
    assert set(payload) == FEEDBACK_KEYS
    assert UUID4_HEX.match(payload["id"])
    assert payload["bar_id"] == "bar-1"
    assert payload["source"] == "staff"
    assert payload["kind"] == "idea"
    assert payload["message"] == "Queue cards are great"
    assert TIMESTAMP_Z.match(payload["created_at"])

    row = asyncio.run(db.fetch_one("SELECT * FROM feedback WHERE id = ?", (payload["id"],)))
    assert row is not None
    assert row["bar_id"] == "bar-1"
    assert row["source"] == "staff"
    assert row["message"] == "Queue cards are great"
    assert _feedback_count(db, "bar-2") == 0


def test_guest_feedback_is_rate_limited_per_bar(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")
    _insert_bar(db, "bar-other", "other-bar")
    _insert_shift_code(db, "bar-demo", "DEMO-CODE-0001")

    for index in range(5):
        assert client.post(
            "/api/bars/demo-bar/feedback",
            json={"message": "spam"},
            headers={"cf-connecting-ip": f"198.51.100.{index + 1}"},
        ).status_code == 201

    limited = client.post(
        "/api/bars/demo-bar/feedback",
        json={"message": "spam"},
        headers={"cf-connecting-ip": "198.51.100.99"},
    )
    assert limited.status_code == 429
    assert limited.json() == {"detail": "Too many requests"}
    assert _feedback_count(db, "bar-demo") == 5

    other_bar = client.post("/api/bars/other-bar/feedback", json={"message": "hello"})
    assert other_bar.status_code == 201

    app = create_app()
    app.state.db = db
    with TestClient(app) as staff_client:
        login = staff_client.post("/api/staff/session", json={"code": "DEMO-CODE-0001"})
        assert login.status_code == 200
        staff = staff_client.post(
            "/api/staff/feedback", json={"kind": "idea", "message": "staff note"}
        )
    assert staff.status_code == 201
    assert _feedback_count(db, "bar-demo") == 6


def test_guest_feedback_prunes_old_rows(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    old = (datetime.now(UTC) - timedelta(days=200)).strftime("%Y-%m-%dT%H:%M:%SZ")
    asyncio.run(
        db.execute(
            "INSERT INTO feedback (id, bar_id, source, kind, message, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("old-feedback", "bar-demo", "guest", "bug", "old", old),
        )
    )

    response = client.post(
        "/api/bars/demo-bar/feedback", json={"message": "fresh"}
    )

    assert response.status_code == 201
    rows = asyncio.run(db.fetch_all("SELECT id FROM feedback"))
    assert [row["id"] for row in rows] == [response.json()["id"]]

@pytest.mark.parametrize(
    "body",
    [
        {"message": "\ud800"},
        {"kind": "\ud800", "message": "ok"},
        {"message": "x" * 500 + "\ud800"},
    ],
)
def test_guest_feedback_rejects_non_utf8_encodable_strings(
    client: TestClient, db: LocalDatabase, body: dict
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    response = _post_json_ascii(client, "/api/bars/demo-bar/feedback", body)

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid UTF-8 string"}
    assert _feedback_count(db) == 0
    assert _count(db, "server_errors") == 0


def test_guest_feedback_accepts_paired_surrogate_escape(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")

    response = _post_json_ascii(
        client, "/api/bars/demo-bar/feedback", {"message": "ok \ud83d\ude00"}
    )

    assert response.status_code == 201
    assert response.json()["message"] == "ok \U0001f600"
    row = asyncio.run(db.fetch_one("SELECT message FROM feedback"))
    assert row is not None
    assert row["message"] == "ok \U0001f600"


@pytest.mark.parametrize(
    "body",
    [
        {"message": "\ud800"},
        {"kind": "\ud800", "message": "ok"},
        {"message": "ok", "\ud800": "x"},
        {"message": "x" * 500 + "\ud800"},
    ],
)
def test_staff_feedback_rejects_non_utf8_encodable_strings(
    db: LocalDatabase, body: dict
) -> None:
    _insert_bar(db, "bar-1", "bar-one")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0001")

    app = create_app()
    app.state.db = db
    with TestClient(app) as staff_client:
        login = staff_client.post("/api/staff/session", json={"code": "BAR1-CODE-0001"})
        assert login.status_code == 200
        response = _post_json_ascii(staff_client, "/api/staff/feedback", body)

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid UTF-8 string"}
    assert _feedback_count(db) == 0
    assert _count(db, "server_errors") == 0


def test_staff_feedback_accepts_paired_surrogate_escape(db: LocalDatabase) -> None:
    _insert_bar(db, "bar-1", "bar-one")
    _insert_shift_code(db, "bar-1", "BAR1-CODE-0001")

    app = create_app()
    app.state.db = db
    with TestClient(app) as staff_client:
        login = staff_client.post("/api/staff/session", json={"code": "BAR1-CODE-0001"})
        assert login.status_code == 200
        response = _post_json_ascii(
            staff_client, "/api/staff/feedback", {"message": "ok \ud83d\ude00"}
        )

    assert response.status_code == 201
    assert response.json()["message"] == "ok \U0001f600"
    row = asyncio.run(db.fetch_one("SELECT message FROM feedback"))
    assert row is not None
    assert row["message"] == "ok \U0001f600"


def test_guest_feedback_is_rate_limited_per_client_before_bar_budget(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")
    url = "/api/bars/demo-bar/feedback"

    for _ in range(2):
        assert client.post(
            url, json={"message": "from a"}, headers={"cf-connecting-ip": "203.0.113.1"}
        ).status_code == 201

    throttled = client.post(
        url, json={"message": "from a"}, headers={"cf-connecting-ip": "203.0.113.1"}
    )
    assert throttled.status_code == 429
    assert throttled.json() == {"detail": "Too many requests"}

    # Client B still has its own sub-budget and the bar cap still has room.
    assert client.post(
        url, json={"message": "from b"}, headers={"cf-connecting-ip": "203.0.113.2"}
    ).status_code == 201

    # Two more distinct clients fill the bar budget to 5; a 6th fresh client is capped.
    for ip in ("203.0.113.3", "203.0.113.4"):
        assert client.post(
            url, json={"message": "fill"}, headers={"cf-connecting-ip": ip}
        ).status_code == 201
    bar_limited = client.post(
        url, json={"message": "overflow"}, headers={"cf-connecting-ip": "203.0.113.5"}
    )
    assert bar_limited.status_code == 429
    assert bar_limited.json() == {"detail": "Too many requests"}
    assert _feedback_count(db, "bar-demo") == 5


def test_public_event_rate_limit_table_stores_only_hashed_keys(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-demo", "demo-bar")
    raw_ip = "203.0.113.77"
    assert client.post(
        "/api/bars/demo-bar/feedback",
        json={"message": "hi"},
        headers={"cf-connecting-ip": raw_ip},
    ).status_code == 201

    rows = asyncio.run(db.fetch_all("SELECT * FROM public_event_rate_limits"))
    assert len(rows) == 1
    row = rows[0]
    assert set(row) == {"key", "count", "expires_at"}
    assert len(row["key"]) == 64
    assert raw_ip not in row["key"]
    assert raw_ip not in str(row.values())
    assert "bar-demo" not in str(row.values())
