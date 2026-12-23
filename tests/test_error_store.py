"""Retention/pruning tests for client_errors and server_errors (issue #68)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from error_store import prune_error_table
from local_db import LocalDatabase

NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC)


def _ts(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _insert_client(db: LocalDatabase, row_id: str, created_at: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO client_errors (id, bar_id, route, error_name, error_message, "
            "release, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (row_id, None, "/b/demo-bar", "Error", "boom", "abc1234", created_at),
        )
    )


def _insert_server(db: LocalDatabase, row_id: str, created_at: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO server_errors (id, request_id, bar_id, method, path, status_code, "
            "error_type, error_message, release, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row_id,
                f"req-{row_id}",
                None,
                "GET",
                "/api/boom",
                500,
                "RuntimeError",
                "boom",
                "abc1234",
                created_at,
            ),
        )
    )


def test_prune_error_table_removes_old_rows_and_keeps_newest(db: LocalDatabase) -> None:
    _insert_client(db, "old", _ts(40))
    _insert_client(db, "keep-1", _ts(2))
    _insert_client(db, "keep-2", _ts(1))

    asyncio.run(prune_error_table(db, "client_errors", days=30, max_rows=100, now=NOW))

    rows = asyncio.run(db.fetch_all("SELECT id FROM client_errors ORDER BY id"))
    assert [row["id"] for row in rows] == ["keep-1", "keep-2"]


def test_prune_error_table_caps_row_count_to_newest(db: LocalDatabase) -> None:
    _insert_client(db, "a", _ts(4))
    _insert_client(db, "b", _ts(3))
    _insert_client(db, "c", _ts(2))
    _insert_client(db, "d", _ts(1))

    asyncio.run(prune_error_table(db, "client_errors", days=30, max_rows=2, now=NOW))

    rows = asyncio.run(db.fetch_all("SELECT id FROM client_errors ORDER BY id"))
    assert [row["id"] for row in rows] == ["c", "d"]


def test_prune_error_table_handles_server_errors(db: LocalDatabase) -> None:
    _insert_server(db, "old", _ts(31))
    _insert_server(db, "recent", _ts(1))

    asyncio.run(prune_error_table(db, "server_errors", days=30, max_rows=100, now=NOW))

    rows = asyncio.run(db.fetch_all("SELECT id FROM server_errors"))
    assert [row["id"] for row in rows] == ["recent"]


def test_prune_error_table_rejects_unknown_table(db: LocalDatabase) -> None:
    with pytest.raises(ValueError, match="unsupported error table"):
        asyncio.run(prune_error_table(db, "bars"))


def test_prune_error_table_swallows_database_failures() -> None:
    class BrokenDb:
        def __init__(self) -> None:
            self.calls = 0

        async def execute(self, sql: str, params: tuple[object, ...] = ()) -> int:
            self.calls += 1
            raise RuntimeError("db down")

    broken = BrokenDb()
    asyncio.run(prune_error_table(broken, "client_errors", now=NOW))
    assert broken.calls == 2


def _insert_funnel(db: LocalDatabase, row_id: str, created_at: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO funnel_events (id, bar_id, event, created_at) VALUES (?, ?, ?, ?)",
            (row_id, None, "menu_viewed", created_at),
        )
    )


def _insert_bar_for_feedback(db: LocalDatabase, bar_id: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, f"slug-{bar_id}", "My Bar", "", "USD", 0, _ts(0), _ts(0)),
        )
    )


def _insert_feedback(
    db: LocalDatabase, row_id: str, bar_id: str, created_at: str
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO feedback (id, bar_id, source, kind, message, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (row_id, bar_id, "guest", "bug", "msg", created_at),
        )
    )


def test_prune_error_table_handles_funnel_events(db: LocalDatabase) -> None:
    _insert_funnel(db, "old", _ts(91))
    _insert_funnel(db, "recent", _ts(1))

    asyncio.run(prune_error_table(db, "funnel_events", now=NOW))

    rows = asyncio.run(db.fetch_all("SELECT id FROM funnel_events"))
    assert [row["id"] for row in rows] == ["recent"]


def test_prune_error_table_handles_feedback(db: LocalDatabase) -> None:
    _insert_bar_for_feedback(db, "bar-1")
    _insert_feedback(db, "old", "bar-1", _ts(91))
    _insert_feedback(db, "recent", "bar-1", _ts(1))

    asyncio.run(prune_error_table(db, "feedback", now=NOW))

    rows = asyncio.run(db.fetch_all("SELECT id FROM feedback"))
    assert [row["id"] for row in rows] == ["recent"]


def test_prune_error_table_caps_funnel_events_to_newest(db: LocalDatabase) -> None:
    _insert_funnel(db, "a", _ts(4))
    _insert_funnel(db, "b", _ts(3))
    _insert_funnel(db, "c", _ts(2))
    _insert_funnel(db, "d", _ts(1))

    asyncio.run(prune_error_table(db, "funnel_events", max_rows=2, now=NOW))

    rows = asyncio.run(db.fetch_all("SELECT id FROM funnel_events ORDER BY id"))
    assert [row["id"] for row in rows] == ["c", "d"]
