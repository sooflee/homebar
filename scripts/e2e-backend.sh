#!/usr/bin/env bash
# Start a seeded local API for Playwright e2e tests (backend half of playwright webServer).
set -euo pipefail
cd "$(dirname "$0")/.."

rm -f /tmp/homebar-e2e.db
PYTHONPATH=src uv run python scripts/seed_demo.py --db /tmp/homebar-e2e.db --with-e2e-fixtures

export PYTHONPATH=src
export HOMEBAR_LOCAL_DB=/tmp/homebar-e2e.db
# Local Playwright-only: the repeated parallel suite shares one client IP; production
# never sets this flag or HOMEBAR_LOCAL_DB, so real throttles stay enabled there.
export HOMEBAR_E2E_DISABLE_RATE_LIMITS=1
# Local demo-only signing secret for the seeded e2e server; never used in production.
export SESSION_SECRET="${SESSION_SECRET:-homebar-e2e-local-secret}"
exec uv run uvicorn main:app --host 127.0.0.1 --port 8100
