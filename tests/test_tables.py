"""Restaurant table data model and admin table management (issue #348)."""

from __future__ import annotations

import asyncio
import re
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from auth import SESSION_COOKIE, sign_session
from local_db import LocalDatabase

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "migrations"
LABEL_UNIQUE_MIGRATION = (
    MIGRATIONS_DIR / "202612281500_issue-348_table_label_unique.sql"
)
SECRET = "test-session-secret"
SIGNUP = {
    "email": "host@example.com",
    "password": "correct horse",
    "bar_name": "My Bar",
    "slug": "my-bar",
}
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")
TIMESTAMP_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
TABLE_KEYS = {"id", "label", "qr_token", "is_active", "created_at", "updated_at"}
BAD_LABEL = "Table label must be 1-80 characters"


@pytest.fixture(autouse=True)
def session_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)


def _signup(client: TestClient, **overrides: str) -> tuple[dict, str]:
    response = client.post("/api/auth/signup", json={**SIGNUP, **overrides})
    assert response.status_code == 201
    token = response.cookies[SESSION_COOKIE]
    client.cookies.clear()
    return response.json(), token


def _headers(token: str) -> dict[str, str]:
    return {"Cookie": f"{SESSION_COOKIE}={token}"}


def _count(db: LocalDatabase, table: str) -> int:
    row = asyncio.run(db.fetch_one(f"SELECT COUNT(*) AS count FROM {table}"))
    assert row is not None
    return row["count"]


def test_tables_migration_constraints_and_idempotent(tmp_path: Path) -> None:
    now = "2026-12-28T15:00:00Z"
    db_path = str(tmp_path / "tables.db")
    db = LocalDatabase(db_path, MIGRATIONS_DIR)
    try:
        indexes = {
            row["name"]
            for row in asyncio.run(
                db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'index'")
            )
        }
        assert "idx_tables_bar_label_unique" in indexes

        asyncio.run(
            db.execute(
                "INSERT INTO bars (id, slug, name, created_at, updated_at) "
                "VALUES ('bar-1', 'bar-one', 'One', ?, ?)",
                (now, now),
            )
        )
        asyncio.run(
            db.execute(
                "INSERT INTO bars (id, slug, name, created_at, updated_at) "
                "VALUES ('bar-2', 'bar-two', 'Two', ?, ?)",
                (now, now),
            )
        )
        insert = (
            "INSERT INTO tables (id, bar_id, label, qr_token, is_active, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)"
        )
        asyncio.run(db.execute(insert, ("t-1", "bar-1", "4", "qr-1", now, now)))

        # Duplicate label in the same bar is rejected.
        with pytest.raises(sqlite3.IntegrityError):
            asyncio.run(db.execute(insert, ("t-2", "bar-1", "4", "qr-2", now, now)))
        # Duplicate QR token is rejected even in another bar.
        with pytest.raises(sqlite3.IntegrityError):
            asyncio.run(db.execute(insert, ("t-3", "bar-2", "5", "qr-1", now, now)))
        # Same label in another bar is allowed.
        asyncio.run(db.execute(insert, ("t-4", "bar-2", "4", "qr-3", now, now)))

        # Re-running the additive migration SQL is idempotent.
        asyncio.run(db.execute(LABEL_UNIQUE_MIGRATION.read_text(encoding="utf-8")))
    finally:
        db.close()

    reopened = LocalDatabase(db_path, MIGRATIONS_DIR)
    try:
        rows = asyncio.run(
            reopened.fetch_all("SELECT id, bar_id, label FROM tables ORDER BY id")
        )
        assert rows == [
            {"id": "t-1", "bar_id": "bar-1", "label": "4"},
            {"id": "t-4", "bar_id": "bar-2", "label": "4"},
        ]
    finally:
        reopened.close()


def test_table_endpoints_require_admin_session(
    client: TestClient, db: LocalDatabase
) -> None:
    cases = [
        ("GET", "/api/admin/tables", None),
        ("POST", "/api/admin/tables", {"label": "4"}),
        ("PATCH", "/api/admin/tables/table-1", {"label": "5"}),
        ("DELETE", "/api/admin/tables/table-1", None),
        ("POST", "/api/admin/tables/table-1/qr/rotate", None),
    ]
    for method, path, body in cases:
        kwargs = {"json": body} if body is not None else {}
        response = client.request(method, path, **kwargs)
        assert response.status_code == 401
        assert response.json() == {"detail": "Not authenticated"}

    signup, _ = _signup(client)
    now = int(time.time())
    staff_token = sign_session(
        {
            "bar_id": signup["bar"]["id"],
            "role": "bartender",
            "shift_code_id": "code",
            "iat": now,
            "exp": now + 60,
        },
        SECRET,
    )
    staff_response = client.get(
        "/api/admin/tables", headers=_headers(staff_token)
    )
    assert staff_response.status_code == 401
    assert staff_response.json() == {"detail": "Not authenticated"}
    assert _count(db, "tables") == 0


def test_admin_table_create_list_update_and_deactivate(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    headers = _headers(token)

    created = client.post(
        "/api/admin/tables", json={"label": "  4  "}, headers=headers
    )
    assert created.status_code == 201
    table = created.json()["table"]
    assert set(table) == TABLE_KEYS
    assert UUID4_HEX.match(table["id"])
    assert table["label"] == "4"
    assert isinstance(table["qr_token"], str)
    assert len(table["qr_token"]) >= 20
    assert table["qr_token"] != table["id"]
    assert table["is_active"] is True
    assert TIMESTAMP_Z.match(table["created_at"])
    assert TIMESTAMP_Z.match(table["updated_at"])

    second = client.post(
        "/api/admin/tables", json={"label": "5"}, headers=headers
    )
    assert second.status_code == 201

    listed = client.get("/api/admin/tables", headers=headers)
    assert listed.status_code == 200
    assert [row["label"] for row in listed.json()["tables"]] == ["4", "5"]
    assert set(listed.json()) == {"tables"}
    assert _count(db, "tables") == 2

    bar = client.get("/api/admin/bar", headers=headers)
    assert bar.status_code == 200
    assert bar.json()["table_count"] == 2

    # Public table menu still exposes only id + label (no qr_token leak).
    public = client.get(f"/api/bars/_tables/{table['qr_token']}")
    assert public.status_code == 200
    assert public.json()["table"] == {"id": table["id"], "label": "4"}
    assert table["qr_token"] not in public.text

    renamed = client.patch(
        f"/api/admin/tables/{table['id']}",
        json={"label": "  Patio 4  "},
        headers=headers,
    )
    assert renamed.status_code == 200
    assert renamed.json()["table"]["label"] == "Patio 4"

    deactivated = client.patch(
        f"/api/admin/tables/{table['id']}",
        json={"is_active": False},
        headers=headers,
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["table"]["is_active"] is False
    unavailable = client.get(f"/api/bars/_tables/{table['qr_token']}")
    assert unavailable.status_code == 410
    assert unavailable.json() == {"detail": "Table is unavailable"}

    reactivated = client.patch(
        f"/api/admin/tables/{table['id']}",
        json={"is_active": True},
        headers=headers,
    )
    assert reactivated.status_code == 200
    assert reactivated.json()["table"]["is_active"] is True
    assert client.get(f"/api/bars/_tables/{table['qr_token']}").status_code == 200

    deleted = client.delete(f"/api/admin/tables/{table['id']}", headers=headers)
    assert deleted.status_code == 204
    assert deleted.content == b""
    assert _count(db, "tables") == 2
    row = asyncio.run(
        db.fetch_one("SELECT is_active FROM tables WHERE id = ?", (table["id"],))
    )
    assert row == {"is_active": 0}
    assert client.get(f"/api/bars/_tables/{table['qr_token']}").status_code == 410
    # Deactivation is idempotent and keeps the row.
    assert (
        client.delete(f"/api/admin/tables/{table['id']}", headers=headers).status_code
        == 204
    )
    assert client.get("/api/admin/bar", headers=headers).json()["table_count"] == 2

    assert (
        client.patch(
            "/api/admin/tables/does-not-exist", json={"label": "9"}, headers=headers
        ).status_code
        == 404
    )
    assert (
        client.delete("/api/admin/tables/does-not-exist", headers=headers).status_code
        == 404
    )
    empty_patch = client.patch(
        f"/api/admin/tables/{table['id']}", json={}, headers=headers
    )
    assert empty_patch.status_code == 422
    assert empty_patch.json() == {"detail": "No fields to update"}
    assert signup["bar"]["id"]


@pytest.mark.parametrize("value", ["", "   ", "x" * 81, None, 5])
def test_create_table_rejects_invalid_labels(
    client: TestClient, db: LocalDatabase, value: object
) -> None:
    _, token = _signup(client)
    response = client.post(
        "/api/admin/tables", json={"label": value}, headers=_headers(token)
    )
    assert response.status_code == 422
    assert response.json() == {"detail": BAD_LABEL}
    assert _count(db, "tables") == 0


def test_create_table_requires_label_and_valid_is_active(
    client: TestClient, db: LocalDatabase
) -> None:
    _, token = _signup(client)
    headers = _headers(token)
    missing = client.post("/api/admin/tables", json={}, headers=headers)
    assert missing.status_code == 422
    assert missing.json() == {"detail": BAD_LABEL}
    bad_active = client.post(
        "/api/admin/tables",
        json={"label": "7", "is_active": "yes"},
        headers=headers,
    )
    assert bad_active.status_code == 422
    assert bad_active.json() == {"detail": "is_active must be a boolean"}
    assert _count(db, "tables") == 0


def test_update_table_rejects_invalid_fields(
    client: TestClient, db: LocalDatabase
) -> None:
    _, token = _signup(client)
    headers = _headers(token)
    created = client.post(
        "/api/admin/tables", json={"label": "4"}, headers=headers
    ).json()["table"]
    for body, detail in [
        ({"label": "   "}, BAD_LABEL),
        ({"label": "x" * 81}, BAD_LABEL),
        ({"is_active": "no"}, "is_active must be a boolean"),
    ]:
        response = client.patch(
            f"/api/admin/tables/{created['id']}", json=body, headers=headers
        )
        assert response.status_code == 422
        assert response.json() == {"detail": detail}
    row = asyncio.run(
        db.fetch_one(
            "SELECT label, is_active FROM tables WHERE id = ?", (created["id"],)
        )
    )
    assert row == {"label": "4", "is_active": 1}


def test_duplicate_labels_are_rejected_per_bar(
    client: TestClient, db: LocalDatabase
) -> None:
    _, token_a = _signup(client)
    _, token_b = _signup(
        client, email="other@example.com", bar_name="Bar B", slug="bar-b"
    )
    headers_a, headers_b = _headers(token_a), _headers(token_b)

    first = client.post("/api/admin/tables", json={"label": "4"}, headers=headers_a)
    assert first.status_code == 201
    duplicate = client.post(
        "/api/admin/tables", json={"label": " 4 "}, headers=headers_a
    )
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "Table label already exists"}
    assert _count(db, "tables") == 1

    second = client.post("/api/admin/tables", json={"label": "5"}, headers=headers_a)
    assert second.status_code == 201
    rename_conflict = client.patch(
        f"/api/admin/tables/{second.json()['table']['id']}",
        json={"label": "4"},
        headers=headers_a,
    )
    assert rename_conflict.status_code == 409
    assert rename_conflict.json() == {"detail": "Table label already exists"}
    stored = asyncio.run(
        db.fetch_one(
            "SELECT label FROM tables WHERE id = ?",
            (second.json()["table"]["id"],),
        )
    )
    assert stored == {"label": "5"}

    # Across bars the same table label is allowed.
    other_bar = client.post(
        "/api/admin/tables", json={"label": "4"}, headers=headers_b
    )
    assert other_bar.status_code == 201
    assert other_bar.json()["table"]["qr_token"] != first.json()["table"]["qr_token"]
    assert _count(db, "tables") == 3


def test_create_table_retries_on_qr_token_collision(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, token = _signup(client)
    headers = _headers(token)
    existing = client.post(
        "/api/admin/tables", json={"label": "4"}, headers=headers
    ).json()["table"]
    tokens = iter([existing["qr_token"], "fresh-unique-token"])
    monkeypatch.setattr(
        "routes_admin.secrets.token_urlsafe", lambda _size: next(tokens)
    )
    created = client.post(
        "/api/admin/tables", json={"label": "5"}, headers=headers
    )
    assert created.status_code == 201
    assert created.json()["table"]["qr_token"] == "fresh-unique-token"
    assert _count(db, "tables") == 2


def test_tables_are_isolated_across_bars(
    client: TestClient, db: LocalDatabase
) -> None:
    _, token_a = _signup(client)
    _, token_b = _signup(
        client, email="other@example.com", bar_name="Bar B", slug="bar-b"
    )
    headers_a, headers_b = _headers(token_a), _headers(token_b)
    created = client.post(
        "/api/admin/tables", json={"label": "4"}, headers=headers_a
    ).json()["table"]

    assert client.get("/api/admin/tables", headers=headers_a).json()["tables"] == [
        created
    ]
    assert client.get("/api/admin/tables", headers=headers_b).json() == {
        "tables": []
    }

    patch_foreign = client.patch(
        f"/api/admin/tables/{created['id']}",
        json={"label": "Hacked", "is_active": False},
        headers=headers_b,
    )
    assert patch_foreign.status_code == 404
    assert patch_foreign.json() == {"detail": "Table not found"}
    delete_foreign = client.delete(
        f"/api/admin/tables/{created['id']}", headers=headers_b
    )
    assert delete_foreign.status_code == 404
    assert delete_foreign.json() == {"detail": "Table not found"}

    still_there = client.get("/api/admin/tables", headers=headers_a).json()["tables"]
    assert still_there == [created]
    row = asyncio.run(
        db.fetch_one(
            "SELECT label, is_active FROM tables WHERE id = ?", (created["id"],)
        )
    )
    assert row == {"label": "4", "is_active": 1}
    assert client.get("/api/admin/bar", headers=headers_b).json()["table_count"] == 0


def test_admin_rotates_table_qr_token_safely(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", ":memory:")
    _, token = _signup(client)
    headers = _headers(token)
    created = client.post(
        "/api/admin/tables", json={"label": "4"}, headers=headers
    ).json()["table"]
    old_token = created["qr_token"]
    old_public = f"/api/bars/_tables/{old_token}"
    assert client.get(old_public).status_code == 200

    rotate_url = f"/api/admin/tables/{created['id']}/qr/rotate"
    assert client.post(rotate_url).status_code == 401

    _, other_token = _signup(
        client,
        email="other@example.com",
        bar_name="Other Bar",
        slug="other-bar",
    )
    foreign = client.post(rotate_url, headers=_headers(other_token))
    assert foreign.status_code == 404
    assert foreign.json() == {"detail": "Table not found"}

    # Retry once on a QR token collision, then succeed with a fresh token.
    other_table = client.post(
        "/api/admin/tables", json={"label": "5"}, headers=headers
    ).json()["table"]
    calls = iter([other_table["qr_token"], "rotated-table-token"])
    monkeypatch.setattr(
        "routes_admin.secrets.token_urlsafe", lambda _length: next(calls)
    )
    rotated = client.post(rotate_url, headers=headers)
    assert rotated.status_code == 200
    table = rotated.json()["table"]
    assert set(table) == TABLE_KEYS
    assert table["id"] == created["id"]
    assert table["label"] == "4"
    assert table["qr_token"] == "rotated-table-token"
    assert client.get(old_public).status_code == 404
    assert client.get("/api/bars/_tables/rotated-table-token").status_code == 200

    qr = client.get(f"/api/admin/tables/{created['id']}/qr", headers=headers)
    assert qr.status_code == 200
    assert qr.json()["url"].endswith("/t/rotated-table-token")
    assert old_token not in qr.text

    deactivated = client.patch(
        f"/api/admin/tables/{created['id']}",
        json={"is_active": False},
        headers=headers,
    )
    assert deactivated.status_code == 200
    blocked = client.post(rotate_url, headers=headers)
    assert blocked.status_code == 409
    assert blocked.json() == {"detail": "Table is inactive"}
