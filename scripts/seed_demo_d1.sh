#!/usr/bin/env bash
# Seed the demo bar ("demo-bar") into the production D1 database for live smoke tests and
# safe persona runs. Idempotent (deletes + re-inserts the demo bar; cascades its menu/orders).
#
# Requires a logged-in wrangler (`npx wrangler login`) with D1 write access.
set -euo pipefail
cd "$(dirname "$0")/.."

sql_file="$(mktemp)"
trap 'rm -f "$sql_file"' EXIT
PYTHONPATH=src uv run python scripts/seed_demo.py --emit-sql > "$sql_file"
npx --yes wrangler d1 execute homebar-db --remote --file "$sql_file"
echo "Seeded demo bar 'demo-bar' (shift code DEMO-2345-6789) into remote D1."
