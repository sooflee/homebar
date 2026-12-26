"""Retention/pruning tests for client_errors and server_errors (issue #68)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

import error_store
from error_store import allow_public_event_write, prune_bar_scoped_table, prune_error_table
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


def test_prune_bar_scoped_table_keeps_other_bars_rows(db: LocalDatabase) -> None:
    _insert_bar_for_feedback(db, "bar-a")
    _insert_bar_for_feedback(db, "bar-b")
    _insert_feedback(db, "a-old", "bar-a", _ts(4))
    _insert_feedback(db, "a-new", "bar-a", _ts(3))
    _insert_feedback(db, "b-old", "bar-b", _ts(2))
    _insert_feedback(db, "b-new", "bar-b", _ts(1))

    asyncio.run(
        prune_bar_scoped_table(
            db, "feedback", bar_id="bar-b", days=90, max_rows_per_bar=1, now=NOW
        )
    )

    rows = asyncio.run(db.fetch_all("SELECT id FROM feedback ORDER BY id"))
    assert [row["id"] for row in rows] == ["a-new", "a-old", "b-new"]


def test_prune_bar_scoped_table_does_not_delete_other_bars_old_rows(
    db: LocalDatabase,
) -> None:
    _insert_bar_for_feedback(db, "bar-a")
    _insert_bar_for_feedback(db, "bar-b")
    _insert_feedback(db, "a-old", "bar-a", _ts(120))
    _insert_feedback(db, "b-old", "bar-b", _ts(120))

    asyncio.run(prune_bar_scoped_table(db, "feedback", bar_id="bar-b", now=NOW))

    rows = asyncio.run(db.fetch_all("SELECT id FROM feedback ORDER BY id"))
    assert [row["id"] for row in rows] == ["a-old"]


def test_prune_bar_scoped_table_deletes_old_rows_for_written_bar(
    db: LocalDatabase,
) -> None:
    _insert_bar_for_feedback(db, "bar-a")
    _insert_feedback(db, "a-old", "bar-a", _ts(91))
    _insert_feedback(db, "a-recent", "bar-a", _ts(1))

    asyncio.run(prune_bar_scoped_table(db, "feedback", bar_id="bar-a", now=NOW))

    rows = asyncio.run(db.fetch_all("SELECT id FROM feedback ORDER BY id"))
    assert [row["id"] for row in rows] == ["a-recent"]


def test_prune_bar_scoped_table_handles_null_funnel_bar(db: LocalDatabase) -> None:
    _insert_bar_for_feedback(db, "bar-a")
    asyncio.run(
        db.execute(
            "INSERT INTO funnel_events (id, bar_id, event, created_at) VALUES (?, ?, ?, ?)",
            ("bar-a-old", "bar-a", "menu_viewed", _ts(5)),
        )
    )
    asyncio.run(
        db.execute(
            "INSERT INTO funnel_events (id, bar_id, event, created_at) VALUES (?, ?, ?, ?)",
            ("bar-a-new", "bar-a", "menu_viewed", _ts(1)),
        )
    )
    _insert_funnel(db, "null-old", _ts(4))
    _insert_funnel(db, "null-new", _ts(2))

    asyncio.run(
        prune_bar_scoped_table(
            db, "funnel_events", bar_id=None, days=90, max_rows_per_bar=1, now=NOW
        )
    )

    rows = asyncio.run(db.fetch_all("SELECT id FROM funnel_events ORDER BY id"))
    assert [row["id"] for row in rows] == ["bar-a-new", "bar-a-old", "null-new"]


def test_prune_bar_scoped_table_rejects_unknown_table(db: LocalDatabase) -> None:
    with pytest.raises(ValueError, match="unsupported bar-scoped table"):
        asyncio.run(prune_bar_scoped_table(db, "bars", bar_id="bar-a"))


def test_public_event_rate_limit_prunes_expired_buckets(db: LocalDatabase) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO public_event_rate_limits (key, count, expires_at) "
            "VALUES (?, ?, ?)",
            ("expired", 5, "2026-01-01T00:00:00Z"),
        )
    )
    allowed = asyncio.run(
        allow_public_event_write(
            db,
            scope="funnel",
            bar_id="bar-a",
            event="menu_viewed",
            client_ip="203.0.113.1",
            limit=1,
            window_seconds=60,
            now=NOW,
        )
    )
    assert allowed is True
    rows = asyncio.run(db.fetch_all("SELECT key FROM public_event_rate_limits"))
    assert "expired" not in [row["key"] for row in rows]


def test_public_event_rate_limit_prunes_to_max_rows(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(error_store, "PUBLIC_EVENT_RATE_LIMIT_MAX_ROWS", 2)
    for index in range(4):
        assert asyncio.run(
            allow_public_event_write(
                db,
                scope="funnel",
                bar_id="bar-a",
                event="menu_viewed",
                client_ip=f"203.0.113.{index}",
                limit=10,
                window_seconds=60,
                now=NOW,
            )
        )
    rows = asyncio.run(db.fetch_all("SELECT key FROM public_event_rate_limits"))
    assert len(rows) == 2


def test_public_event_rate_limit_skips_writes_when_e2e_disabled(
    db: LocalDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOMEBAR_E2E_DISABLE_RATE_LIMITS", "1")
    monkeypatch.setenv("HOMEBAR_LOCAL_DB", ":memory:")
    assert asyncio.run(
        allow_public_event_write(
            db,
            scope="feedback",
            bar_id="bar-a",
            event="feedback",
            client_ip="203.0.113.1",
            limit=1,
            window_seconds=600,
            now=NOW,
        )
    )
    row = asyncio.run(
        db.fetch_one("SELECT COUNT(*) AS count FROM public_event_rate_limits")
    )
    assert row is not None and row["count"] == 0
