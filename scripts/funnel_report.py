"""Aggregate privacy-friendly guest funnel events from a local SQLite database.

Read-only report over ``funnel_events`` joined to ``bars``. Uses only the Python standard
library and never writes to the database.

Usage:
    uv run python scripts/funnel_report.py --db <sqlite-path> [--date YYYY-MM-DD] [--json]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

STAGES = ("menu_viewed", "cart_opened", "order_placed", "orders_viewed")
CONVERSIONS = (
    ("menu_to_cart", "cart_opened", "menu_viewed"),
    ("cart_to_order", "order_placed", "cart_opened"),
    ("order_to_orders", "orders_viewed", "order_placed"),
)

QUERY = """
SELECT
    substr(fe.created_at, 1, 10) AS day,
    COALESCE(b.slug, '(unknown)') AS bar_slug,
    SUM(CASE WHEN fe.event = 'menu_viewed' THEN 1 ELSE 0 END) AS menu_viewed,
    SUM(CASE WHEN fe.event = 'cart_opened' THEN 1 ELSE 0 END) AS cart_opened,
    SUM(CASE WHEN fe.event = 'order_placed' THEN 1 ELSE 0 END) AS order_placed,
    SUM(CASE WHEN fe.event = 'orders_viewed' THEN 1 ELSE 0 END) AS orders_viewed
FROM funnel_events fe
LEFT JOIN bars b ON b.id = fe.bar_id
{where}
GROUP BY day, bar_slug
ORDER BY day, bar_slug
"""


def _ratio(numerator: int, denominator: int) -> float | None:
    return None if denominator == 0 else round(numerator / denominator, 4)


def _rows_to_report(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    report: list[dict[str, Any]] = []
    for row in rows:
        counts = {stage: int(row[stage]) for stage in STAGES}
        report.append(
            {
                "date": row["day"],
                "bar": row["bar_slug"],
                "counts": counts,
                "conversion": {
                    name: _ratio(counts[numerator], counts[denominator])
                    for name, numerator, denominator in CONVERSIONS
                },
            }
        )
    return report


def _format_percent(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.1f}%"


def _format_text(entries: list[dict[str, Any]]) -> str:
    header = ["date", "bar", *STAGES, *(name for name, _, _ in CONVERSIONS)]
    lines = ["\t".join(header)]
    for entry in entries:
        conversion = entry["conversion"]
        cells = [
            entry["date"],
            entry["bar"],
            *(str(entry["counts"][stage]) for stage in STAGES),
            *(_format_percent(conversion[name]) for name, _, _ in CONVERSIONS),
        ]
        lines.append("\t".join(cells))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate guest funnel events (read-only).")
    parser.add_argument("--db", required=True, help="path to a local SQLite database")
    parser.add_argument("--date", help="filter to one UTC day (YYYY-MM-DD)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    if not db_path.is_file():
        print(f"funnel_report: database not found: {db_path}", file=sys.stderr)
        return 1

    where = "WHERE substr(fe.created_at, 1, 10) = ?" if args.date else ""
    params: tuple[Any, ...] = (args.date,) if args.date else ()
    try:
        conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(QUERY.format(where=where), params).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        print(f"funnel_report: query failed: {exc}", file=sys.stderr)
        return 1

    entries = _rows_to_report(rows)
    if args.json:
        print(json.dumps(entries))
    else:
        print(_format_text(entries))
    return 0


if __name__ == "__main__":
    sys.exit(main())
