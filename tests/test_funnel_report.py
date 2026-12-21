from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from local_db import LocalDatabase

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "migrations"
SCRIPT = ROOT / "scripts" / "funnel_report.py"
NOW = "2026-12-21T00:00:00Z"


def _insert_bar(db: LocalDatabase, bar_id: str, slug: str) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO bars (id, slug, name, tagline, currency, payments_enabled, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bar_id, slug, "Bar", "", "USD", 0, NOW, NOW),
        )
    )


def _insert_event(
    db: LocalDatabase, event_id: str, bar_id: str | None, event: str, created_at: str
) -> None:
    asyncio.run(
        db.execute(
            "INSERT INTO funnel_events (id, bar_id, event, created_at) VALUES (?, ?, ?, ?)",
            (event_id, bar_id, event, created_at),
        )
    )


def _seeded_db(path: Path) -> Path:
    database = LocalDatabase(str(path), MIGRATIONS_DIR)
    try:
        _insert_bar(database, "bar-demo", "demo-bar")
        _insert_bar(database, "bar-other", "other-bar")
        events = [
            ("e1", "bar-demo", "menu_viewed", "2026-12-21T10:00:00Z"),
            ("e2", "bar-demo", "menu_viewed", "2026-12-21T10:01:00Z"),
            ("e3", "bar-demo", "menu_viewed", "2026-12-21T10:02:00Z"),
            ("e4", "bar-demo", "menu_viewed", "2026-12-21T10:03:00Z"),
            ("e5", "bar-demo", "cart_opened", "2026-12-21T10:04:00Z"),
            ("e6", "bar-demo", "cart_opened", "2026-12-21T10:05:00Z"),
            ("e7", "bar-demo", "order_placed", "2026-12-21T10:06:00Z"),
            ("e8", "bar-demo", "orders_viewed", "2026-12-21T10:07:00Z"),
            ("e9", "bar-other", "menu_viewed", "2026-12-21T11:00:00Z"),
            ("e10", "bar-other", "menu_viewed", "2026-12-21T11:01:00Z"),
            ("e11", None, "menu_viewed", "2026-12-21T12:00:00Z"),
            ("e12", None, "cart_opened", "2026-12-21T12:01:00Z"),
            ("e13", None, "cart_opened", "2026-12-21T12:02:00Z"),
            ("e14", "bar-demo", "menu_viewed", "2026-12-22T09:00:00Z"),
            ("e15", "bar-demo", "cart_opened", "2026-12-22T09:01:00Z"),
            ("e16", "bar-demo", "order_placed", "2026-12-22T09:02:00Z"),
            ("e17", "bar-demo", "orders_viewed", "2026-12-22T09:03:00Z"),
        ]
        for event in events:
            _insert_event(database, *event)
    finally:
        database.close()
    return path


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_funnel_report_aggregates_stages_and_conversions_json(tmp_path: Path) -> None:
    db_path = _seeded_db(tmp_path / "funnel.db")

    result = _run("--db", str(db_path), "--date", "2026-12-21", "--json")

    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert [entry["bar"] for entry in data] == ["(unknown)", "demo-bar", "other-bar"]
    assert all(entry["date"] == "2026-12-21" for entry in data)

    by_bar = {entry["bar"]: entry for entry in data}
    assert by_bar["demo-bar"] == {
        "date": "2026-12-21",
        "bar": "demo-bar",
        "counts": {
            "menu_viewed": 4,
            "cart_opened": 2,
            "order_placed": 1,
            "orders_viewed": 1,
        },
        "conversion": {
            "menu_to_cart": 0.5,
            "cart_to_order": 0.5,
            "order_to_orders": 1.0,
        },
    }
    assert by_bar["other-bar"]["counts"] == {
        "menu_viewed": 2,
        "cart_opened": 0,
        "order_placed": 0,
        "orders_viewed": 0,
    }
    assert by_bar["other-bar"]["conversion"] == {
        "menu_to_cart": 0.0,
        "cart_to_order": None,
        "order_to_orders": None,
    }
    assert by_bar["(unknown)"]["counts"] == {
        "menu_viewed": 1,
        "cart_opened": 2,
        "order_placed": 0,
        "orders_viewed": 0,
    }


def test_funnel_report_filters_by_date_and_text_output(tmp_path: Path) -> None:
    db_path = _seeded_db(tmp_path / "funnel.db")

    filtered = _run("--db", str(db_path), "--date", "2026-12-22", "--json")
    assert filtered.returncode == 0, filtered.stderr
    filtered_data = json.loads(filtered.stdout)
    assert len(filtered_data) == 1
    assert filtered_data[0]["date"] == "2026-12-22"
    assert filtered_data[0]["bar"] == "demo-bar"
    assert filtered_data[0]["counts"] == {
        "menu_viewed": 1,
        "cart_opened": 1,
        "order_placed": 1,
        "orders_viewed": 1,
    }
    assert filtered_data[0]["conversion"] == {
        "menu_to_cart": 1.0,
        "cart_to_order": 1.0,
        "order_to_orders": 1.0,
    }

    result = _run("--db", str(db_path))
    assert result.returncode == 0, result.stderr
    lines = result.stdout.strip().splitlines()
    assert len(lines) == 5
    header = lines[0].split("\t")
    assert header[:6] == [
        "date",
        "bar",
        "menu_viewed",
        "cart_opened",
        "order_placed",
        "orders_viewed",
    ]
    assert header[6:] == ["menu_to_cart", "cart_to_order", "order_to_orders"]

    rows = {tuple(line.split("\t")[:2]): line.split("\t") for line in lines[1:]}
    demo = rows[("2026-12-21", "demo-bar")]
    assert demo[2:8] == ["4", "2", "1", "1", "50.0%", "50.0%"]
    assert demo[8] == "100.0%"
    unknown = rows[("2026-12-21", "(unknown)")]
    assert unknown[6:] == ["200.0%", "0.0%", "-"]
    assert ("2026-12-22", "demo-bar") in rows


def test_funnel_report_missing_db_and_query_error_exit_nonzero(tmp_path: Path) -> None:
    missing = _run("--db", str(tmp_path / "missing.db"))
    assert missing.returncode != 0
    assert missing.stderr.strip() != ""

    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    broken = _run("--db", str(empty))
    assert broken.returncode != 0
    assert broken.stderr.strip() != ""
