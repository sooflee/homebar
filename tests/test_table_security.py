"""Table QR token lifecycle, public abuse limits, and guest table-access isolation (#355)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

import checkout
import error_logging
import error_store
import routes_admin
import routes_public
from auth import SESSION_COOKIE, hash_shift_code
from error_store import PUBLIC_EVENT_RATE_LIMIT_MAX_ROWS, allow_public_event_write
from local_db import LocalDatabase
from payments import StubPaymentProvider, create_payment

SECRET = "test-session-secret"
NOW = "2026-12-21T00:00:00Z"
CLOCK_START = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)
SIGNUP = {
    "email": "host@example.com",
    "password": "correct horse",
    "bar_name": "My Bar",
    "slug": "my-bar",
}
UUID4_HEX = re.compile(r"^[0-9a-f]{32}$")
URLSAFE_TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_SECRET", SECRET)
    monkeypatch.setattr(error_store, "_utcnow", lambda: CLOCK_START)
    for name in (
        "HOMEBAR_LOCAL_DB",
        "HOMEBAR_E2E_DISABLE_RATE_LIMITS",
        "PAYMENT_PROVIDER",
        "PAYMENT_PROVIDER_SECRET",
        "PUBLIC_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)


def _configure_stub_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", "/tmp/homebar-table-security-test.db")
    monkeypatch.setenv("PAYMENT_PROVIDER", "stub")
    monkeypatch.setenv("PAYMENT_PROVIDER_SECRET", "stub-secret")


def _signup(client: TestClient, **overrides: str) -> tuple[dict, str]:
    response = client.post("/api/auth/signup", json={**SIGNUP, **overrides})
    assert response.status_code == 201
    token = response.cookies[SESSION_COOKIE]
    client.cookies.clear()
    return response.json(), token


def _headers(token: str) -> dict[str, str]:
    return {"Cookie": f"{SESSION_COOKIE}={token}"}


def _insert_bar(
    db: LocalDatabase,
    bar_id: str,
    slug: str,
    *,
    currency: str = "USD",
    payments_enabled: int = 0,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, "My Bar", "", currency, payments_enabled, NOW, NOW),
        )
    )


def _insert_drink(
    db: LocalDatabase, drink_id: str, bar_id: str, name: str = "Negroni",
    *, price_cents: int = 1200,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO drinks (id, bar_id, name, price_cents, is_available, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            (drink_id, bar_id, name, price_cents, NOW, NOW),
        )
    )


def _insert_table(
    db: LocalDatabase,
    table_id: str,
    bar_id: str,
    label: str,
    qr_token: str,
    *,
    is_active: int = 1,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO tables (id, bar_id, label, qr_token, is_active, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (table_id, bar_id, label, qr_token, is_active, NOW, NOW),
        )
    )


def _insert_shift_code(
    db: LocalDatabase, bar_id: str, code: str, role: str = "bartender"
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO shift_codes (id, bar_id, code_hash, label, role, created_by, "
            "created_at, expires_at, revoked_at) VALUES (?, ?, ?, ?, ?, NULL, ?, NULL, NULL)",
            (
                f"shift-{bar_id}-{role}-{code}",
                bar_id,
                hash_shift_code(code),
                role,
                role,
                NOW,
            ),
        )
    )


def _insert_table_order(
    db: LocalDatabase,
    order_id: str,
    bar_id: str,
    table_id: str,
    status: str,
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, status, payment_status, "
            "total_cents, table_id, created_at, updated_at) "
            "VALUES (?, ?, 'guest-1', ?, 'not_required', 0, ?, ?, ?)",
            (order_id, bar_id, status, table_id, NOW, NOW),
        )
    )


def _staff_client(db: LocalDatabase, code: str) -> TestClient:
    from main import create_app

    app = create_app()
    app.state.db = db
    client = TestClient(app)
    response = client.post("/api/staff/session", json={"code": code})
    assert response.status_code == 200
    return client


def _count(db: LocalDatabase, table: str) -> int:
    row = asyncio.run(db.fetch_one(f"SELECT COUNT(*) AS count FROM {table}"))
    assert row is not None
    return int(row["count"])


def _use_small_table_rate_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep rate-limit behavioral tests fast with the autouse frozen clock."""
    monkeypatch.setattr(routes_public, "TABLE_ACCESS_RATE_MAX_PER_IP", 12)
    monkeypatch.setattr(routes_public, "TABLE_TOKEN_RATE_MAX_PER_IP", 6)


def _audit_logs(caplog: pytest.LogCaptureFixture) -> list[dict]:
    records = []
    for record in caplog.records:
        if record.name == "homebar.table_audit":
            message = record.getMessage()
            assert message.startswith("table_audit ")
            records.append(json.loads(message.split(" ", 1)[1]))
    return records


def test_table_tokens_are_opaque_unique_and_rotation_deactivation_invalidate(
    client: TestClient, db: LocalDatabase
) -> None:
    signup, token = _signup(client)
    headers = _headers(token)
    tables = []
    for label in ("1", "2", "Patio 4", "Bar 7"):
        response = client.post(
            "/api/admin/tables", json={"label": label}, headers=headers
        )
        assert response.status_code == 201
        tables.append(response.json()["table"])

    tokens = [table["qr_token"] for table in tables]
    assert len(set(tokens)) == len(tokens)
    for table in tables:
        assert URLSAFE_TOKEN.fullmatch(table["qr_token"])
        assert table["qr_token"] != table["id"]
        assert table["qr_token"] != table["label"]
        assert table["qr_token"] != signup["bar"]["slug"]
        assert UUID4_HEX.match(table["id"])

    target = tables[0]
    old_token = target["qr_token"]
    assert client.get(f"/api/bars/_tables/{old_token}").status_code == 200

    rotated = client.post(
        f"/api/admin/tables/{target['id']}/qr/rotate", headers=headers
    )
    assert rotated.status_code == 200
    new_token = rotated.json()["table"]["qr_token"]
    assert URLSAFE_TOKEN.fullmatch(new_token)
    assert new_token != old_token
    assert client.get(f"/api/bars/_tables/{old_token}").status_code == 404
    assert client.get(f"/api/bars/_tables/{new_token}").status_code == 200

    deactivated = client.delete(
        f"/api/admin/tables/{target['id']}", headers=headers
    )
    assert deactivated.status_code == 204
    assert client.get(f"/api/bars/_tables/{new_token}").status_code == 410
    assert client.get(f"/api/bars/_tables/{old_token}").status_code == 404
    # Rotating an inactive table never revives it or mints a usable token.
    assert (
        client.post(
            f"/api/admin/tables/{target['id']}/qr/rotate", headers=headers
        ).status_code
        == 409
    )


def test_table_rotation_and_deactivation_audit_without_tokens(
    client: TestClient, db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    # Default/root logging is WARNING; audit records must survive it.
    caplog.set_level(logging.WARNING)
    _, token = _signup(client)
    headers = _headers(token)
    created = client.post(
        "/api/admin/tables", json={"label": "Patio 4"}, headers=headers
    ).json()["table"]
    old_token = created["qr_token"]
    rotated = client.post(
        f"/api/admin/tables/{created['id']}/qr/rotate", headers=headers
    )
    assert rotated.status_code == 200
    new_token = rotated.json()["table"]["qr_token"]

    assert (
        client.delete(
            f"/api/admin/tables/{created['id']}", headers=headers
        ).status_code
        == 204
    )
    # Idempotent repeat deactivation does not duplicate the audit event.
    assert (
        client.delete(
            f"/api/admin/tables/{created['id']}", headers=headers
        ).status_code
        == 204
    )
    reactivated = client.patch(
        f"/api/admin/tables/{created['id']}",
        json={"is_active": True},
        headers=headers,
    )
    assert reactivated.status_code == 200
    assert (
        client.patch(
            f"/api/admin/tables/{created['id']}",
            json={"is_active": False},
            headers=headers,
        ).status_code
        == 200
    )
    # Repeat (no-op) PATCHes must not emit duplicate audit records.
    assert (
        client.patch(
            f"/api/admin/tables/{created['id']}",
            json={"is_active": False},
            headers=headers,
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/admin/tables/{created['id']}",
            json={"is_active": False, "label": "Patio 4"},
            headers=headers,
        ).status_code
        == 200
    )

    audit = _audit_logs(caplog)
    assert [record["action"] for record in audit] == [
        "table_qr_rotated",
        "table_deactivated",
        "table_activated",
        "table_deactivated",
    ]
    for record in audit:
        assert record["table_id"] == created["id"]
        assert record["bar_id"]
        assert UUID4_HEX.match(record["actor_admin_id"])
    assert all(
        record.levelno >= logging.WARNING
        for record in caplog.records
        if record.name == "homebar.table_audit"
    )
    serialized = json.dumps(audit)
    assert old_token not in serialized
    assert new_token not in serialized
    assert SIGNUP["password"] not in serialized
    assert token not in serialized
    for record in caplog.records:
        assert old_token not in record.getMessage()
        assert new_token not in record.getMessage()


@pytest.mark.parametrize("status", ["pending", "accepted", "preparing", "ready"])
def test_admin_rotate_and_deactivate_blocked_by_active_orders(
    client: TestClient,
    db: LocalDatabase,
    caplog: pytest.LogCaptureFixture,
    status: str,
) -> None:
    caplog.set_level(logging.WARNING)
    signup, token = _signup(client)
    headers = _headers(token)
    bar_id = signup["bar"]["id"]
    created = client.post(
        "/api/admin/tables", json={"label": "Patio 4"}, headers=headers
    ).json()["table"]
    table_id = created["id"]
    _insert_table_order(db, f"order-{status}", bar_id, table_id, status)
    before = asyncio.run(
        db.fetch_one("SELECT * FROM tables WHERE id = ?", (table_id,))
    )
    assert before is not None

    responses = [
        client.post(f"/api/admin/tables/{table_id}/qr/rotate", headers=headers),
        client.delete(f"/api/admin/tables/{table_id}", headers=headers),
        client.patch(
            f"/api/admin/tables/{table_id}",
            json={"is_active": False},
            headers=headers,
        ),
        client.patch(
            f"/api/admin/tables/{table_id}",
            json={"label": "Should Not Apply", "is_active": False},
            headers=headers,
        ),
    ]
    for response in responses:
        assert response.status_code == 409
        assert response.json() == {"detail": "Table has active orders"}

    after = asyncio.run(
        db.fetch_one("SELECT * FROM tables WHERE id = ?", (table_id,))
    )
    assert after == before
    assert _audit_logs(caplog) == []


def test_admin_table_lifecycle_allows_served_cancelled_and_other_table_orders(
    client: TestClient, db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    signup, token = _signup(client)
    headers = _headers(token)
    bar_id = signup["bar"]["id"]
    target = client.post(
        "/api/admin/tables", json={"label": "Target"}, headers=headers
    ).json()["table"]
    other = client.post(
        "/api/admin/tables", json={"label": "Other"}, headers=headers
    ).json()["table"]
    _insert_bar(db, "bar-2", "other-bar")
    _insert_table(db, "table-other-bar", "bar-2", "1", "qr-other-bar")
    _insert_table_order(db, "order-served", bar_id, target["id"], "served")
    _insert_table_order(db, "order-cancelled", bar_id, target["id"], "cancelled")
    _insert_table_order(db, "order-other-table", bar_id, other["id"], "pending")
    _insert_table_order(
        db, "order-other-bar", "bar-2", "table-other-bar", "pending"
    )

    rotated = client.post(
        f"/api/admin/tables/{target['id']}/qr/rotate", headers=headers
    )
    assert rotated.status_code == 200
    assert rotated.json()["table"]["qr_token"] != target["qr_token"]
    assert (
        client.delete(
            f"/api/admin/tables/{target['id']}", headers=headers
        ).status_code
        == 204
    )
    assert (
        client.patch(
            f"/api/admin/tables/{target['id']}",
            json={"is_active": True},
            headers=headers,
        ).status_code
        == 200
    )
    deactivated = client.patch(
        f"/api/admin/tables/{target['id']}",
        json={"is_active": False},
        headers=headers,
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["table"]["is_active"] is False


def test_admin_table_patch_rename_and_reactivation_allowed_with_active_orders(
    client: TestClient, db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    signup, token = _signup(client)
    headers = _headers(token)
    bar_id = signup["bar"]["id"]
    active = client.post(
        "/api/admin/tables", json={"label": "Rename Me"}, headers=headers
    ).json()["table"]
    _insert_table_order(db, "order-rename", bar_id, active["id"], "pending")
    renamed = client.patch(
        f"/api/admin/tables/{active['id']}",
        json={"label": "Renamed"},
        headers=headers,
    )
    assert renamed.status_code == 200
    assert renamed.json()["table"]["label"] == "Renamed"
    assert renamed.json()["table"]["is_active"] is True

    inactive = client.post(
        "/api/admin/tables", json={"label": "Reactivate Me"}, headers=headers
    ).json()["table"]
    asyncio.run(
        db.execute(
            "UPDATE tables SET is_active = 0 WHERE id = ?", (inactive["id"],)
        )
    )
    _insert_table_order(db, "order-reactivate", bar_id, inactive["id"], "pending")
    activatable = client.patch(
        f"/api/admin/tables/{inactive['id']}",
        json={"is_active": True},
        headers=headers,
    )
    assert activatable.status_code == 200
    assert activatable.json()["table"]["is_active"] is True

    legacy = client.post(
        "/api/admin/tables", json={"label": "Legacy Inactive"}, headers=headers
    ).json()["table"]
    asyncio.run(
        db.execute("UPDATE tables SET is_active = 0 WHERE id = ?", (legacy["id"],))
    )
    _insert_table_order(db, "order-legacy", bar_id, legacy["id"], "pending")
    caplog.clear()
    combined = client.patch(
        f"/api/admin/tables/{legacy['id']}",
        json={"label": "Legacy Renamed", "is_active": False},
        headers=headers,
    )
    assert combined.status_code == 200
    assert combined.json()["table"]["label"] == "Legacy Renamed"
    assert combined.json()["table"]["is_active"] is False
    assert _audit_logs(caplog) == []


def test_admin_table_active_order_guard_is_atomic_under_race(
    client: TestClient,
    db: LocalDatabase,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.WARNING)
    _, token = _signup(client)
    headers = _headers(token)
    created_tables = [
        client.post(
            "/api/admin/tables", json={"label": label}, headers=headers
        ).json()["table"]
        for label in ("Rotate", "Delete", "Patch")
    ]
    real_check = routes_admin._table_has_active_orders
    race_state = {"insert": False, "counter": 0}

    async def racing_check(db_arg, bar_id_arg, table_id_arg):
        if race_state["insert"]:
            race_state["insert"] = False
            race_state["counter"] += 1
            await db_arg.execute(
                "INSERT INTO orders (id, bar_id, guest_token, status, payment_status, "
                "total_cents, table_id, created_at, updated_at) "
                "VALUES (?, ?, 'guest-race', 'pending', 'not_required', 0, ?, ?, ?)",
                (
                    f"race-order-{race_state['counter']}",
                    bar_id_arg,
                    table_id_arg,
                    NOW,
                    NOW,
                ),
            )
            return False
        return await real_check(db_arg, bar_id_arg, table_id_arg)

    monkeypatch.setattr(routes_admin, "_table_has_active_orders", racing_check)
    before = {
        table["id"]: asyncio.run(
            db.fetch_one("SELECT * FROM tables WHERE id = ?", (table["id"],))
        )
        for table in created_tables
    }
    operations = [
        (
            created_tables[0],
            "post",
            f"/api/admin/tables/{created_tables[0]['id']}/qr/rotate",
            None,
        ),
        (
            created_tables[1],
            "delete",
            f"/api/admin/tables/{created_tables[1]['id']}",
            None,
        ),
        (
            created_tables[2],
            "patch",
            f"/api/admin/tables/{created_tables[2]['id']}",
            {"is_active": False},
        ),
    ]
    for table, method, path, payload in operations:
        race_state["insert"] = True
        if method == "post":
            response = client.post(path, headers=headers)
        elif method == "delete":
            response = client.delete(path, headers=headers)
        else:
            response = client.patch(path, json=payload, headers=headers)
        assert response.status_code == 409
        assert response.json() == {"detail": "Table has active orders"}
        after = asyncio.run(
            db.fetch_one("SELECT * FROM tables WHERE id = ?", (table["id"],))
        )
        assert after == before[table["id"]]
    assert _audit_logs(caplog) == []


def test_admin_table_race_with_stale_inactive_read_returns_conflict(
    client: TestClient,
    db: LocalDatabase,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.WARNING)
    signup, token = _signup(client)
    headers = _headers(token)
    bar_id = signup["bar"]["id"]
    tables = [
        client.post(
            "/api/admin/tables", json={"label": label}, headers=headers
        ).json()["table"]
        for label in ("Delete", "Patch", "PatchLabel")
    ]
    for index, table in enumerate(tables):
        _insert_table_order(
            db, f"stale-inactive-order-{index}", bar_id, table["id"], "pending"
        )
    real_fetch = routes_admin._fetch_admin_table
    stale_ids = {table["id"] for table in tables}

    async def stale_inactive_fetch(db_arg, bar_id_arg, table_id_arg):
        row = await real_fetch(db_arg, bar_id_arg, table_id_arg)
        assert row is not None
        return {**row, "is_active": 0} if table_id_arg in stale_ids else row

    monkeypatch.setattr(routes_admin, "_fetch_admin_table", stale_inactive_fetch)
    before = {
        table["id"]: asyncio.run(
            db.fetch_one("SELECT * FROM tables WHERE id = ?", (table["id"],))
        )
        for table in tables
    }

    responses = [
        client.delete(f"/api/admin/tables/{tables[0]['id']}", headers=headers),
        client.patch(
            f"/api/admin/tables/{tables[1]['id']}",
            json={"is_active": False},
            headers=headers,
        ),
        client.patch(
            f"/api/admin/tables/{tables[2]['id']}",
            json={"label": "Should Not Apply", "is_active": False},
            headers=headers,
        ),
    ]
    for table, response in zip(tables, responses, strict=True):
        assert response.status_code == 409
        assert response.json() == {"detail": "Table has active orders"}
        after = asyncio.run(
            db.fetch_one("SELECT * FROM tables WHERE id = ?", (table["id"],))
        )
        assert after == before[table["id"]]
    assert _audit_logs(caplog) == []


def test_table_audit_ignores_stale_reads_when_row_unchanged(
    client: TestClient,
    db: LocalDatabase,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.INFO)
    _, token = _signup(client)
    headers = _headers(token)
    created = client.post(
        "/api/admin/tables", json={"label": "Patio 4"}, headers=headers
    ).json()["table"]
    table_id = created["id"]
    asyncio.run(
        db.execute("UPDATE tables SET is_active = 0 WHERE id = ?", (table_id,))
    )
    real_fetch = routes_admin._fetch_admin_table

    async def stale_fetch(db_arg, bar_id, tid):
        row = await real_fetch(db_arg, bar_id, tid)
        assert row is not None
        return {**row, "is_active": 1} if tid == table_id else row

    monkeypatch.setattr(routes_admin, "_fetch_admin_table", stale_fetch)
    # Racing DELETE/PATCH calls that read stale active=1 but update 0 rows do not audit.
    assert (
        client.delete(f"/api/admin/tables/{table_id}", headers=headers).status_code
        == 204
    )
    assert (
        client.patch(
            f"/api/admin/tables/{table_id}",
            json={"is_active": False},
            headers=headers,
        ).status_code
        == 200
    )
    # A racing rotation that reads stale active=1 must not mint a token or audit.
    old_qr_token = created["qr_token"]
    rotated = client.post(
        f"/api/admin/tables/{table_id}/qr/rotate", headers=headers
    )
    assert rotated.status_code == 409
    assert rotated.json() == {"detail": "Table is inactive"}
    row = asyncio.run(
        db.fetch_one("SELECT qr_token FROM tables WHERE id = ?", (table_id,))
    )
    assert row == {"qr_token": old_qr_token}
    assert _audit_logs(caplog) == []


def test_public_table_token_lookups_are_rate_limited_and_store_only_hashes(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_small_table_rate_limits(monkeypatch)
    ip = "203.0.113.5"
    token = "valid-table-token-for-rate-limit"
    _insert_bar(db, "bar-1", "my-bar")
    _insert_table(db, "table-a", "bar-1", "4", token)
    headers = {"CF-Connecting-IP": ip}
    path = f"/api/bars/_tables/{token}"
    for _ in range(routes_public.TABLE_TOKEN_RATE_MAX_PER_IP):
        response = client.get(path, headers=headers)
        assert response.status_code == 200
        assert token not in response.text

    blocked = client.get(path, headers=headers)
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": "Too many requests"}
    assert blocked.headers["Retry-After"] == "60"

    rows = asyncio.run(
        db.fetch_all("SELECT key, count, expires_at FROM public_event_rate_limits")
    )
    assert len(rows) == 2
    serialized = json.dumps(rows)
    assert token not in serialized
    assert ip not in serialized
    for row in rows:
        assert HEX64.match(row["key"])
    assert all(row["count"] >= 1 for row in rows)

    # Unknown tokens are bounded by the per-IP cap only and add no token bucket row.
    unknown = client.get("/api/bars/_tables/unknown-token-probe", headers=headers)
    assert unknown.status_code == 404
    rows_after = asyncio.run(
        db.fetch_all("SELECT key, count FROM public_event_rate_limits")
    )
    assert len(rows_after) == 2


def test_table_token_probe_ip_cap_resists_token_rotation(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_small_table_rate_limits(monkeypatch)
    ip = "198.51.100.20"
    headers = {"CF-Connecting-IP": ip}
    for index in range(routes_public.TABLE_ACCESS_RATE_MAX_PER_IP):
        response = client.get(
            f"/api/bars/_tables/rotating-probe-token-{index}", headers=headers
        )
        assert response.status_code == 404
    blocked = client.get("/api/bars/_tables/rotating-probe-token-final", headers=headers)
    assert blocked.status_code == 429
    assert blocked.json() == {"detail": "Too many requests"}
    rows = asyncio.run(
        db.fetch_all("SELECT key, count FROM public_event_rate_limits")
    )
    assert len(rows) == 1
    assert rows[0]["count"] == routes_public.TABLE_ACCESS_RATE_MAX_PER_IP + 1


def test_whitespace_padded_tokens_share_the_normalized_token_bucket(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_small_table_rate_limits(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar")
    _insert_table(db, "table-a", "bar-1", "4", "padded-table-token")
    headers = {"CF-Connecting-IP": "203.0.113.44"}
    padded = "/api/bars/_tables/%20padded-table-token%20"
    exact = "/api/bars/_tables/padded-table-token"
    half = routes_public.TABLE_TOKEN_RATE_MAX_PER_IP // 2
    for _ in range(half):
        assert client.get(padded, headers=headers).status_code == 200
        assert client.get(exact, headers=headers).status_code == 200
    assert client.get(padded, headers=headers).status_code == 429
    assert client.get(exact, headers=headers).status_code == 429


def test_unknown_token_churn_does_not_evict_active_rate_limit_buckets(
    client: TestClient, db: LocalDatabase
) -> None:
    assert asyncio.run(
        allow_public_event_write(
            db,
            scope="feedback",
            bar_id="bar-sentinel",
            event="feedback",
            client_ip="203.0.113.99",
            limit=1000,
            window_seconds=600,
        )
    )
    sentinel = asyncio.run(
        db.fetch_one(
            "SELECT key, count FROM public_event_rate_limits ORDER BY rowid ASC LIMIT 1"
        )
    )
    assert sentinel is not None
    prefill = [
        (f"{index:064x}", 1, "2099-01-01T00:00:00Z")
        for index in range(PUBLIC_EVENT_RATE_LIMIT_MAX_ROWS - 3)
    ]
    asyncio.run(
        db.batch_changes(
            [
                (
                    "INSERT INTO public_event_rate_limits (key, count, expires_at) "
                    "VALUES (?, ?, ?)",
                    row,
                )
                for row in prefill
            ]
        )
    )
    headers = {"CF-Connecting-IP": "198.51.100.88"}
    for index in range(10):
        response = client.get(
            f"/api/bars/_tables/churn-unknown-token-{index}", headers=headers
        )
        assert response.status_code == 404
    rows = asyncio.run(
        db.fetch_all("SELECT key, count FROM public_event_rate_limits")
    )
    assert len(rows) == PUBLIC_EVENT_RATE_LIMIT_MAX_ROWS - 1
    assert any(
        row["key"] == sentinel["key"] and row["count"] == sentinel["count"]
        for row in rows
    )


def test_blocked_ip_does_not_create_new_token_buckets(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_small_table_rate_limits(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar")
    ip_cap = routes_public.TABLE_ACCESS_RATE_MAX_PER_IP
    per_token = routes_public.TABLE_TOKEN_RATE_MAX_PER_IP
    bucket_count = (ip_cap + per_token - 1) // per_token
    tokens = [f"existing-table-token-{index}" for index in range(bucket_count + 1)]
    for index, token in enumerate(tokens):
        _insert_table(db, f"table-{index}", "bar-1", str(index + 1), token)
    headers = {"CF-Connecting-IP": "198.51.100.33"}
    remaining = ip_cap
    for token in tokens[:bucket_count]:
        calls = min(per_token, remaining)
        for _ in range(calls):
            assert (
                client.get(f"/api/bars/_tables/{token}", headers=headers).status_code
                == 200
            )
        remaining -= calls
    # The per-IP cap is reached before the final per-token bucket is created.
    blocked = client.get(
        f"/api/bars/_tables/{tokens[bucket_count]}", headers=headers
    )
    assert blocked.status_code == 429
    rows = asyncio.run(
        db.fetch_all("SELECT key, count FROM public_event_rate_limits")
    )
    # Only the per-IP row plus the already-accessed token buckets exist.
    assert len(rows) == bucket_count + 1


def test_table_rate_limits_allow_normal_guest_polling() -> None:
    # GuestOrdersPage polls every 3 s (20 requests/min per active device).
    poll_per_device_per_minute = 60_000 // 3000
    assert poll_per_device_per_minute * 30 < routes_public.TABLE_TOKEN_RATE_MAX_PER_IP
    assert poll_per_device_per_minute * 180 < routes_public.TABLE_ACCESS_RATE_MAX_PER_IP


def test_table_tokens_are_redacted_from_error_reports_and_logs(
    client: TestClient, db: LocalDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    _insert_bar(db, "bar-1", "my-bar")
    secret_token = "super-secret-table-token-1234567890"
    caplog.set_level(logging.WARNING)

    response = client.post(
        "/api/bars/client-errors",
        json={
            "route": f"/t/{secret_token}",
            "error_name": "Error",
            "error_message": (
                f"boom /t/{secret_token} and /api/bars/_tables/{secret_token}"
            ),
            "bar_slug": "my-bar",
        },
    )
    assert response.status_code == 202
    row = asyncio.run(
        db.fetch_one(
            "SELECT route, error_message FROM client_errors WHERE id = ?",
            (response.json()["id"],),
        )
    )
    assert row == {
        "route": "/t/[redacted]",
        "error_message": (
            "boom /t/[redacted] and /api/bars/_tables/[redacted]"
        ),
    }
    serialized_logs = "\n".join(record.getMessage() for record in caplog.records)
    assert secret_token not in serialized_logs
    assert secret_token not in json.dumps(row)

    assert (
        error_logging.sanitize_path(f"/api/bars/_tables/{secret_token}")
        == "/api/bars/_tables/[redacted]"
    )
    assert error_logging.sanitize_path(f"/t/{secret_token}") == "/t/[redacted]"
    assert secret_token not in error_logging.redact(
        f"failed at /api/bars/_tables/{secret_token}"
    )
    keyed = error_logging.redact(
        f'qr_token={secret_token} table_token: "{secret_token}"'
    )
    assert secret_token not in keyed
    assert "qr_token=[redacted]" in keyed and "table_token" in keyed
    for padded in (
        f"/api/bars/_tables/ {secret_token}",
        f"/api/bars/_tables/%20{secret_token}%20",
        f"/t/ {secret_token}",
        f"/T/ {secret_token}",
    ):
        assert secret_token not in error_logging.sanitize_path(padded)
        assert secret_token not in error_logging.redact(f"boom {padded}")

    upper = client.post(
        "/api/bars/client-errors",
        json={
            "route": f"/T/{secret_token}",
            "error_name": "Error",
            "error_message": f"boom /API/BARS/_TABLES/{secret_token}",
            "bar_slug": "my-bar",
        },
    )
    assert upper.status_code == 202
    upper_row = asyncio.run(
        db.fetch_one(
            "SELECT route, error_message FROM client_errors WHERE id = ?",
            (upper.json()["id"],),
        )
    )
    assert upper_row == {
        "route": "/T/[redacted]",
        "error_message": "boom /API/BARS/_TABLES/[redacted]",
    }
    padded = client.post(
        "/api/bars/client-errors",
        json={
            "route": f"/t/%20{secret_token}%20",
            "error_name": "Error",
            "error_message": f"boom /api/bars/_tables/ {secret_token}",
            "bar_slug": "my-bar",
        },
    )
    assert padded.status_code == 202
    padded_row = asyncio.run(
        db.fetch_one(
            "SELECT route, error_message FROM client_errors WHERE id = ?",
            (padded.json()["id"],),
        )
    )
    assert padded_row == {
        "route": "/t/[redacted]",
        "error_message": "boom /api/bars/_tables/[redacted]",
    }
    assert secret_token not in "\n".join(record.getMessage() for record in caplog.records)


def test_table_scoped_checkout_is_bound_to_table_guest_bar_and_snapshot(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://app.example/")
    checkout_calls: list[dict] = []
    original_create = StubPaymentProvider.create_checkout

    def recording_create(self, **kwargs):
        checkout_calls.append(dict(kwargs))
        return original_create(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_create)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1, currency="USD")
    _insert_bar(db, "bar-2", "other-bar", payments_enabled=1, currency="USD")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_drink(db, "drink-2", "bar-2", "Other Drink", price_cents=500)
    _insert_table(db, "table-a", "bar-1", "4", "qr-table-a")
    _insert_table(db, "table-b", "bar-1", "5", "qr-table-b")
    _insert_table(db, "table-c", "bar-2", "1", "qr-table-c")

    order_a = client.post(
        "/api/bars/_tables/qr-table-a/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 2}],
        },
    )
    assert order_a.status_code == 201
    order_a_id = order_a.json()["id"]
    assert order_a.json()["payment_status"] == "unpaid"
    order_b = client.post(
        "/api/bars/_tables/qr-table-b/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    ).json()
    order_c = client.post(
        "/api/bars/_tables/qr-table-c/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-2", "quantity": 1}],
        },
    ).json()

    # The order's currency snapshot is authoritative even if the bar currency changes.
    asyncio.run(
        db.execute("UPDATE bars SET currency = 'CAD' WHERE id = 'bar-1'")
    )
    checkout = client.post(
        f"/api/bars/_tables/qr-table-a/orders/{order_a_id}/checkout-session",
        json={
            "guest_token": "guest-1",
            "amount_cents": 1,
            "total_cents": 0,
            "currency": "JPY",
            "status": "paid",
            "table_id": "table-b",
            "bar_id": "bar-2",
        },
    )
    assert checkout.status_code == 200
    session = checkout.json()
    assert set(session) == {
        "payment_session_id",
        "provider",
        "checkout_url",
        "expires_at",
        "amount_cents",
        "currency",
    }
    assert session["amount_cents"] == 2400
    assert session["currency"] == "USD"
    assert session["provider"] == "stub"
    assert session["checkout_url"].startswith("stub://checkout/")
    assert checkout_calls
    assert checkout_calls[0]["success_url"] == "https://app.example/t/qr-table-a/orders"
    assert checkout_calls[0]["cancel_url"] == "https://app.example/t/qr-table-a/orders"
    ledger = asyncio.run(
        db.fetch_one(
            "SELECT currency, amount_cents FROM payments WHERE order_id = ?",
            (order_a_id,),
        )
    )
    assert ledger == {"currency": "USD", "amount_cents": 2400}

    probes = [
        ("qr-table-b", order_a_id, "guest-1"),
        ("qr-table-a", order_b["id"], "guest-1"),
        ("qr-table-a", order_a_id, "guest-2"),
        ("qr-table-c", order_a_id, "guest-1"),
        ("qr-table-a", order_c["id"], "guest-1"),
        ("qr-missing", order_a_id, "guest-1"),
    ]
    for token, order_id, guest_token in probes:
        response = client.post(
            f"/api/bars/_tables/{token}/orders/{order_id}/checkout-session",
            json={"guest_token": guest_token},
        )
        assert response.status_code in (404, 410), (token, order_id, guest_token)
    invalid = client.post(
        f"/api/bars/_tables/qr-table-a/orders/{order_a_id}/checkout-session",
        json={"guest_token": "   "},
    )
    assert invalid.status_code == 422
    assert _count(db, "payment_sessions") == 1


def test_table_checkout_rejects_orders_from_closed_session(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1, currency="USD")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_table(db, "table-a", "bar-1", "4", "qr-table-a")

    def place_order() -> str:
        response = client.post(
            "/api/bars/_tables/qr-table-a/orders",
            json={
                "guest_token": "guest-1",
                "items": [{"drink_id": "drink-1", "quantity": 1}],
            },
        )
        assert response.status_code == 201
        return response.json()["id"]

    old_order_id = place_order()
    asyncio.run(
        db.execute(
            "UPDATE tables SET session_epoch = session_epoch + 1 WHERE id = 'table-a'"
        )
    )
    closed = client.post(
        f"/api/bars/_tables/qr-table-a/orders/{old_order_id}/checkout-session",
        json={"guest_token": "guest-1"},
    )
    assert closed.status_code == 404
    assert closed.json() == {"detail": "Order not found"}
    assert _count(db, "payment_sessions") == 0
    old_read = client.get(
        f"/api/bars/_tables/qr-table-a/orders/{old_order_id}",
        params={"guest_token": "guest-1"},
    )
    assert old_read.status_code == 404
    old_list = client.get(
        "/api/bars/_tables/qr-table-a/orders", params={"guest_token": "guest-1"}
    )
    assert old_list.status_code == 200
    assert old_list.json() == {"orders": []}

    new_order_id = place_order()
    checkout = client.post(
        f"/api/bars/_tables/qr-table-a/orders/{new_order_id}/checkout-session",
        json={"guest_token": "guest-1"},
    )
    assert checkout.status_code == 200
    assert checkout.json()["amount_cents"] == 1200
    assert _count(db, "payment_sessions") == 1
    new_list = client.get(
        "/api/bars/_tables/qr-table-a/orders", params={"guest_token": "guest-1"}
    )
    assert new_list.status_code == 200
    assert [order["id"] for order in new_list.json()["orders"]] == [new_order_id]
    new_read = client.get(
        f"/api/bars/_tables/qr-table-a/orders/{new_order_id}",
        params={"guest_token": "guest-1"},
    )
    assert new_read.status_code == 200
    assert new_read.json()["id"] == new_order_id


def test_table_orders_follow_payment_acceptance_comp_void_rules(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1, currency="USD")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_table(db, "table-a", "bar-1", "4", "qr-table-a")
    _insert_shift_code(db, "bar-1", "ABCD-EFGH-JKLM")
    staff = _staff_client(db, "ABCD-EFGH-JKLM")

    def place(guest_token: str) -> dict:
        response = client.post(
            "/api/bars/_tables/qr-table-a/orders",
            json={
                "guest_token": guest_token,
                "items": [{"drink_id": "drink-1", "quantity": 1}],
            },
        )
        assert response.status_code == 201
        body = response.json()
        assert body["table_id"] == "table-a"
        assert body["table_label"] == "4"
        assert body["payment_status"] == "unpaid"
        assert body["total_cents"] == 1200
        return body

    order_comp = place("guest-comp")
    assert _count(db, "payments") == 0
    assert _count(db, "payment_sessions") == 0
    assert _count(db, "payment_action_events") == 0
    blocked = staff.patch(
        f"/api/staff/orders/{order_comp['id']}", json={"status": "accepted"}
    )
    assert blocked.status_code == 409
    assert blocked.json() == {"detail": "Order must be paid before acceptance"}

    comped = staff.post(
        f"/api/staff/orders/{order_comp['id']}/payment",
        json={"action": "comp", "reason": "on the house"},
    )
    assert comped.status_code == 200
    assert comped.json()["payment_status"] == "comped"
    assert comped.json()["table_id"] == "table-a"
    accepted = staff.patch(
        f"/api/staff/orders/{order_comp['id']}", json={"status": "accepted"}
    )
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "accepted"
    assert accepted.json()["table_id"] == "table-a"

    order_void = place("guest-void")
    voided = staff.post(
        f"/api/staff/orders/{order_void['id']}/payment",
        json={"action": "void", "reason": "cancelled"},
    )
    assert voided.status_code == 200
    assert voided.json()["payment_status"] == "void"
    assert voided.json()["status"] == "cancelled"
    assert voided.json()["table_id"] == "table-a"
    events = asyncio.run(
        db.fetch_all(
            "SELECT status FROM order_events WHERE order_id = ? ORDER BY rowid ASC",
            (order_void["id"],),
        )
    )
    assert [event["status"] for event in events] == ["pending", "cancelled"]
    actions = asyncio.run(
        db.fetch_all(
            "SELECT action, to_status FROM payment_action_events ORDER BY rowid ASC"
        )
    )
    assert actions == [
        {"action": "comp", "to_status": "comped"},
        {"action": "void", "to_status": "void"},
    ]


def test_table_checkout_rejects_ineligible_state_scope_and_cross_ids(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1, currency="USD")
    _insert_bar(db, "bar-2", "other-bar", payments_enabled=1, currency="USD")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_table(db, "table-a", "bar-1", "4", "qr-table-a")
    _insert_table(db, "table-b", "bar-1", "5", "qr-table-b")
    _insert_table(db, "table-c", "bar-2", "1", "qr-table-c")
    calls: list[str] = []
    monkeypatch.setattr(StubPaymentProvider, "create_checkout",
        lambda self, **kw: calls.append("create_checkout") or (_ for _ in ()).throw(
            AssertionError("provider must not be called")))
    created = client.post("/api/bars/_tables/qr-table-a/orders", json={
        "guest_token": "guest-1", "items": [{"drink_id": "drink-1", "quantity": 1}]})
    assert created.status_code == 201
    order_id = created.json()["id"]
    assert (_count(db, "payments"), _count(db, "payment_sessions")) == (0, 0)
    asyncio.run(db.execute("UPDATE orders SET payment_status='comped' WHERE id=?",
        (order_id,)))
    blocked = client.post(
        f"/api/bars/_tables/qr-table-a/orders/{order_id}/checkout-session",
        json={"guest_token": "guest-1"})
    assert (blocked.status_code, blocked.json()) == (409, {"detail": "Order is not unpaid"})
    asyncio.run(db.execute("UPDATE orders SET status='cancelled', payment_status='unpaid' "
        "WHERE id=?", (order_id,)))
    blocked = client.post(
        f"/api/bars/_tables/qr-table-a/orders/{order_id}/checkout-session",
        json={"guest_token": "guest-1"})
    assert (blocked.status_code, blocked.json()) == (409, {"detail": "Order is not payable"})
    asyncio.run(db.execute("UPDATE orders SET status='pending' WHERE id=?", (order_id,)))
    for guest, token in (("wrong-guest", "qr-table-a"), ("guest-1", "qr-table-b"),
                         ("guest-1", "qr-table-c")):
        response = client.post(
            f"/api/bars/_tables/{token}/orders/{order_id}/checkout-session",
            json={"guest_token": guest})
        assert (response.status_code, response.json()) == (404, {"detail": "Order not found"})
    assert calls == [] and _count(db, "payment_sessions") == 0 and _count(db, "payments") == 0


def test_create_payment_uses_order_currency_snapshot(
    db: LocalDatabase,
) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1, currency="USD")
    asyncio.run(
        db.execute(
            "INSERT INTO orders (id, bar_id, guest_token, status, payment_status, "
            "total_cents, currency, price_exponent_mode, created_at, updated_at) "
            "VALUES ('order-snap', 'bar-1', 'guest-1', 'pending', 'unpaid', 1200, "
            "'EUR', 'legacy_100', ?, ?)",
            (NOW, NOW),
        )
    )
    payment = asyncio.run(
        create_payment(
            db, "bar-1", "order-snap", idempotency_key="key-snap", now=NOW
        )
    )
    assert payment["currency"] == "EUR"
    assert payment["amount_cents"] == 1200


def test_forged_table_order_fields_and_cross_ids_fail_closed(
    client: TestClient, db: LocalDatabase
) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=0, currency="USD")
    _insert_bar(db, "bar-2", "other-bar", payments_enabled=0, currency="USD")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_drink(db, "drink-2", "bar-2", "Other Drink", price_cents=100)
    _insert_table(db, "table-a", "bar-1", "4", "qr-table-a")
    _insert_table(db, "table-b", "bar-1", "5", "qr-table-b")
    _insert_table(db, "table-c", "bar-2", "1", "qr-table-c")
    _insert_table(db, "table-off", "bar-1", "6", "qr-table-off", is_active=0)

    created = client.post(
        "/api/bars/_tables/qr-table-a/orders",
        json={
            "guest_token": "guest-1",
            "bar_id": "bar-2",
            "table_id": "table-b",
            "slug": "other-bar",
            "status": "served",
            "payment_status": "paid",
            "total_cents": 1,
            "currency": "JPY",
            "price_exponent_mode": "minor_units",
            "items": [{"drink_id": "drink-1", "quantity": 3, "price_cents": 1}],
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "pending"
    assert body["payment_status"] == "not_required"
    assert body["total_cents"] == 3600
    assert body["currency"] == "USD"
    assert body["price_exponent_mode"] == "legacy_100"
    assert body["table_id"] == "table-a"
    assert body["table_label"] == "4"
    assert "bar_id" not in body

    order_id = body["id"]
    other = client.post(
        "/api/bars/_tables/qr-table-b/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-1", "quantity": 1}],
        },
    ).json()
    other_bar_order = client.post(
        "/api/bars/_tables/qr-table-c/orders",
        json={
            "guest_token": "guest-1",
            "items": [{"drink_id": "drink-2", "quantity": 1}],
        },
    ).json()

    # All cross-table/cross-bar/cross-guest probes fail closed identically.
    for path in (
        f"/api/bars/_tables/qr-table-a/orders/{other['id']}?guest_token=guest-1",
        f"/api/bars/_tables/qr-table-b/orders/{order_id}?guest_token=guest-1",
        f"/api/bars/_tables/qr-table-a/orders/{other_bar_order['id']}?guest_token=guest-1",
        f"/api/bars/_tables/qr-table-c/orders/{order_id}?guest_token=guest-1",
        f"/api/bars/_tables/qr-table-a/orders/{order_id}?guest_token=guest-2",
        "/api/bars/_tables/qr-table-a/orders/missing-forged-id?guest_token=guest-1",
    ):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json() == {"detail": "Order not found"}

    for token in ("qr-table-off", "qr-table-missing"):
        response = client.get(f"/api/bars/_tables/{token}")
        assert response.status_code in (404, 410)
        assert "qr_token" not in response.text
        response = client.post(
            f"/api/bars/_tables/{token}/orders",
            json={
                "guest_token": "guest-1",
                "items": [{"drink_id": "drink-1", "quantity": 1}],
            },
        )
        assert response.status_code in (404, 410)
        assert "qr_token" not in response.text

    # No table token is returned anywhere in guest order or menu serialization.
    assert "qr-table-a" not in created.text
    menu = client.get("/api/bars/_tables/qr-table-a")
    assert menu.status_code == 200
    assert "qr-table-a" not in menu.text


def test_legacy_slug_checkout_cannot_checkout_table_order(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1, currency="USD")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_table(db, "table-a", "bar-1", "4", "qr-table-a")
    created = client.post(
        "/api/bars/_tables/qr-table-a/orders",
        json={"guest_token": "guest-1", "items": [{"drink_id": "drink-1", "quantity": 1}]},
    )
    assert created.status_code == 201
    order_id = created.json()["id"]

    legacy = client.post(
        f"/api/bars/my-bar/orders/{order_id}/checkout-session",
        json={"guest_token": "guest-1"},
    )
    assert legacy.status_code == 404
    assert legacy.json() == {"detail": "Order not found"}
    assert _count(db, "payment_sessions") == 0
    assert _count(db, "payments") == 0

    scoped = client.post(
        f"/api/bars/_tables/qr-table-a/orders/{order_id}/checkout-session",
        json={"guest_token": "guest-1"},
    )
    assert scoped.status_code == 200
    assert _count(db, "payment_sessions") == 1


@pytest.mark.parametrize(
    "mutation",
    [
        None,
        "UPDATE tables SET is_active = 0 WHERE id = 'table-a'",
        "UPDATE tables SET qr_token = 'rotated-token' WHERE id = 'table-a'",
        "UPDATE tables SET session_epoch = session_epoch + 1 WHERE id = 'table-a'",
    ],
)
def test_legacy_slug_reads_cannot_access_table_orders(
    client: TestClient, db: LocalDatabase, mutation: str | None
) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=0, currency="USD")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_table(db, "table-a", "bar-1", "4", "qr-table-a")
    created = client.post(
        "/api/bars/_tables/qr-table-a/orders",
        json={"guest_token": "guest-1", "items": [{"drink_id": "drink-1", "quantity": 1}]},
    )
    assert created.status_code == 201
    order_id = created.json()["id"]
    if mutation is not None:
        asyncio.run(db.execute(mutation))

    legacy_order = client.get(
        f"/api/bars/my-bar/orders/{order_id}", params={"guest_token": "guest-1"}
    )
    assert legacy_order.status_code == 404
    assert legacy_order.json() == {"detail": "Order not found"}
    legacy_list = client.get(
        "/api/bars/my-bar/orders", params={"guest_token": "guest-1"}
    )
    assert legacy_list.status_code == 200
    assert legacy_list.json() == {"orders": []}


def test_staff_checkout_session_allows_table_orders(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_stub_provider(monkeypatch)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://app.example/")
    checkout_calls: list[dict] = []
    original_create = StubPaymentProvider.create_checkout

    def recording_create(self, **kwargs):
        checkout_calls.append(dict(kwargs))
        return original_create(self, **kwargs)

    monkeypatch.setattr(StubPaymentProvider, "create_checkout", recording_create)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1, currency="USD")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_table(db, "table-a", "bar-1", "4", "qr-table-a")
    _insert_shift_code(db, "bar-1", "ABCD-EFGH-JKLM")
    created = client.post(
        "/api/bars/_tables/qr-table-a/orders",
        json={"guest_token": "guest-1", "items": [{"drink_id": "drink-1", "quantity": 1}]},
    )
    assert created.status_code == 201
    order_id = created.json()["id"]
    staff = _staff_client(db, "ABCD-EFGH-JKLM")

    response = staff.post(f"/api/staff/orders/{order_id}/checkout-session")

    assert response.status_code == 200
    body = response.json()
    assert body["amount_cents"] == 1200
    assert body["currency"] == "USD"
    assert body["provider"] == "stub"
    assert checkout_calls
    assert checkout_calls[0]["success_url"] == "https://app.example/t/qr-table-a/orders"
    assert checkout_calls[0]["cancel_url"] == "https://app.example/t/qr-table-a/orders"
    assert _count(db, "payment_sessions") == 1
    assert _count(db, "payments") == 1


@pytest.mark.parametrize(
    "mutation",
    [
        "UPDATE tables SET is_active = 0 WHERE id = 'table-a'",
        "UPDATE tables SET qr_token = 'rotated-token' WHERE id = 'table-a'",
    ],
)
def test_table_order_insert_revalidates_active_token(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch, mutation: str
) -> None:
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=0, currency="USD")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_table(db, "table-a", "bar-1", "4", "qr-table-a")
    original_resolve = routes_public._resolve_table

    async def stale_resolve(db_arg, request, qr_token):
        table, error = await original_resolve(db_arg, request, qr_token)
        if table is not None and error is None:
            await db_arg.execute(mutation)
        return table, error

    monkeypatch.setattr(routes_public, "_resolve_table", stale_resolve)
    response = client.post(
        "/api/bars/_tables/qr-table-a/orders",
        json={"guest_token": "guest-1", "items": [{"drink_id": "drink-1", "quantity": 1}]},
    )
    assert response.status_code == 410
    assert response.json() == {"detail": "Table is unavailable"}
    assert _count(db, "orders") == 0
    assert _count(db, "order_items") == 0
    assert _count(db, "order_events") == 0


@pytest.mark.parametrize(
    "mutation",
    [
        "UPDATE tables SET session_epoch = session_epoch + 1 WHERE id = 'table-a'",
        "UPDATE tables SET is_active = 0 WHERE id = 'table-a'",
        "UPDATE tables SET qr_token = 'rotated-token' WHERE id = 'table-a'",
    ],
)
def test_table_checkout_revalidates_binding_in_shared_write(
    client: TestClient, db: LocalDatabase, monkeypatch: pytest.MonkeyPatch, mutation: str
) -> None:
    _configure_stub_provider(monkeypatch)
    _insert_bar(db, "bar-1", "my-bar", payments_enabled=1, currency="USD")
    _insert_drink(db, "drink-1", "bar-1", "Negroni", price_cents=1200)
    _insert_table(db, "table-a", "bar-1", "4", "qr-table-a")
    created = client.post(
        "/api/bars/_tables/qr-table-a/orders",
        json={"guest_token": "guest-1", "items": [{"drink_id": "drink-1", "quantity": 1}]},
    )
    assert created.status_code == 201
    order_id = created.json()["id"]
    original_fetch_order = checkout._fetch_order
    mutated = {"done": False}

    async def stale_fetch_order(
        db_arg, bar_id, fetched_order_id, guest_token, *, table_binding=None,
        allow_table_orders=False,
    ):
        order = await original_fetch_order(
            db_arg,
            bar_id,
            fetched_order_id,
            guest_token,
            table_binding=table_binding,
            allow_table_orders=allow_table_orders,
        )
        if order is not None and not mutated["done"]:
            mutated["done"] = True
            await db_arg.execute(mutation)
        return order

    provider_calls: list[dict] = []
    monkeypatch.setattr(checkout, "_fetch_order", stale_fetch_order)
    monkeypatch.setattr(
        checkout,
        "_invoke_provider",
        lambda *args, **kwargs: provider_calls.append(kwargs) or {},
    )
    response = client.post(
        f"/api/bars/_tables/qr-table-a/orders/{order_id}/checkout-session",
        json={"guest_token": "guest-1"},
    )
    assert mutated["done"] is True
    assert response.status_code == 404
    assert response.json() == {"detail": "Order not found"}
    assert provider_calls == []
    assert _count(db, "payment_sessions") == 0
    assert _count(db, "payments") == 0
