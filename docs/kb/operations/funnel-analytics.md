# Guest funnel analytics (privacy-friendly, aggregate-only)

**Status:** Current (issues #52 and #80, serves G8 + G4; constrained by the privacy non-goal).

Cookie-free aggregate counters show where guests drop off during a party:
`menu_viewed → cart_opened → order_placed → orders_viewed`. Counts are raw aggregate
occurrences per bar/day, not unique guests, so no per-person identifier exists anywhere in
the pipeline.

## Event names

Stored in `funnel_events.event` (CHECK-constrained, allowlisted):

- `menu_viewed` — guest menu finished loading for a bar.
- `cart_opened` — guest opened the cart dialog.
- `order_placed` — guest order returned `201` from `POST /api/bars/{slug}/orders`.
- `orders_viewed` — guest `Your orders` page completed its initial load (not each poll tick).

## Endpoint contract

`POST /api/bars/funnel-events` (in `src/routes_public.py`):

- Request JSON: `{"event": "<allowlisted>", "bar_slug": "<optional>"}`.
- Extra fields (for example `guest_token`, `ip`, `user_agent`) are rejected with `422` and
  insert no row (`ConfigDict(extra="forbid")`). Unknown events and over-length slugs are
  also rejected with `422`.
- Missing, blank, or unknown `bar_slug` stores `bar_id = NULL` (reported under the
  `(unknown)` bucket); the endpoint never creates or modifies bars.
- Success: `202` with `{"id": "<uuid4 hex>"}`.
- Rate limit: 60 accepted events per `(bar_id, event)` scope in a rolling 60-second window
  (`FUNNEL_RATE_WINDOW_SECONDS` / `FUNNEL_RATE_MAX_PER_SCOPE_EVENT` in
  `src/routes_public.py`). Missing/unknown `bar_slug` rows share the `(NULL, event)` bucket;
  other event types and bars have independent budgets. Over budget returns `429` with
  `{"detail": "Too many requests"}` and inserts no row. The limiter counts existing indexed
  rows only (best-effort, no IP/token tracking, works on LocalDatabase and D1).
- Retention: accepted writes prune `funnel_events` to 90 days and the newest 20,000 rows
  via `prune_error_table` (`src/error_store.py`, best-effort, inline like `client_errors`).
- The handler never reads request headers, cookies, or query params and never logs the
  payload.

## Privacy guarantees

`funnel_events` stores only `id`, `bar_id` (nullable, `ON DELETE SET NULL`), `event`, and
`created_at` (UTC `YYYY-MM-DDTHH:MM:SSZ`). It never stores guest tokens, IP addresses, user
agents, session IDs, cookies, or free-form metadata. The frontend emitter
(`frontend/src/funnelAnalytics.ts`) sends only `event` and optional `bar_slug` with
`keepalive: true`, never reads `localStorage`/`guest_token`, and swallows failures so
ordering is never blocked or delayed. The write limiter counts existing indexed rows only and
adds no stored identifiers.

## Live smoke guard

Live smoke (`frontend/live/smoke.spec.ts`) runs every browser test under a shared read-only
guard (`frontend/live/readOnly.ts`, `frontend/live/fixtures.ts`) that reuses
`classifyRequest` from `frontend/production/readOnly.ts`. `POST /api/bars/funnel-events` and
`POST /api/bars/client-errors` are stubbed locally with `204` (safe reads pass through, and
any other mutation is blocked and fails the test), so scheduled and post-deploy smoke
traffic never writes `funnel_events` rows or inflates per-bar funnel counts.

## Report command

```sh
uv run python scripts/funnel_report.py --db <sqlite-path> [--date YYYY-MM-DD] [--json]
```

Standard library only (`argparse`, `json`, `sqlite3`, `sys`), opened read-only. Groups by
`date = substr(created_at, 1, 10)` and bar slug (`COALESCE(bars.slug, '(unknown)')`),
sorted by date then bar. Default text output prints stage counts and conversion
percentages (`menu_to_cart`, `cart_to_order`, `order_to_orders`, `-` when the denominator is
0); `--json` prints an array of `{"date", "bar", "counts", "conversion"}` with ratios
rounded to 4 decimals (`null` when the denominator is 0). Missing DB files or query errors
print a short message to stderr and exit non-zero.

Out of scope for now: admin dashboards/charts/CSV export, unique-guest deduplication,
session/campaign attribution, edge/WAF rate limits, per-IP counters, and scheduled retention
jobs (retention is pruned inline on accepted writes).
