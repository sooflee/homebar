# Performance budgets (CI gate)

**Status:** Current (issues #42 and #69, serves G8 + G7).

Dependency-free gates keep landing (`/`), guest menu (`/b/demo-bar`), and the core read-only
API endpoints fast enough for guests on phones. All run in CI and fail the build on regression.

## Budgets

| Budget | Threshold | Target | Measured by |
|---|---|---|---|
| Bundle size (JS + CSS) | **250 KB (256,000 bytes) gzip total** | production build (`frontend/dist`) | `frontend/scripts/check-bundle-budget.mjs` |
| Largest Contentful Paint (LCP) | **≤ 2500 ms** | `/` and `/b/demo-bar` at `390×844` Chromium | `frontend/perf/performance.spec.ts` |
| API latency | **≤ 500 ms median of 5 warm requests per endpoint** | `/api/health`, `/api/bars/demo-bar`, `/api/bars/demo-bar/orders?guest_token=demo-guest-token` on the seeded demo API (`:8100`) | `frontend/perf/api-latency.spec.ts` |

## How it is measured

- **Bundle size:** the Node script recursively scans `frontend/dist`, sums raw and gzipped
  bytes (`zlib.gzipSync(buf, { level: 9 })`) of every `.js` and `.css` file, and ignores HTML,
  images, and source maps. Node stdlib has no Brotli encoder, so gzip level 9 is a conservative
  approximation of transferred JS/CSS size. The script exits `1` when over budget or when
  `frontend/dist` is missing/empty (run `npm run build` first).
- **LCP:** Playwright opens the **production build** served by `vite preview` on `:4174`
  (with `/api` proxied to the seeded demo API on `:8100`, see `frontend/playwright.perf.config.ts`),
  installs a buffered `PerformanceObserver` for `largest-contentful-paint` via
  `page.addInitScript`, waits for the key heading (`Homebar` / `The Home Bar`) to be visible
  plus 500 ms settle, and asserts `0 < LCP ≤ 2500 ms`. Failures print the measured ms and the
  budget.
- **API latency:** Playwright's `request` fixture sends read-only `GET`s directly to the seeded
  local API on `http://127.0.0.1:8100` (started by `scripts/e2e-backend.sh` via
  `frontend/playwright.perf.config.ts`, so no Vite proxy overhead is measured). For each
  endpoint it makes 2 unmeasured warm-up requests to avoid cold-start noise, then 5 timed
  requests using `performance.now()`. The test asserts status `200`, the median is `> 0`, and
  median `≤ API_LATENCY_BUDGET_MS` (500 ms), logging each measured median and the raw samples
  for trend visibility. Failures name the endpoint, median, budget, and all samples. No writes
  or seeded-data changes.

## Local commands

```sh
cd frontend && npm run build && npm run budget   # bundle-size gate only
cd frontend && npm test                          # includes scripts/check-bundle-budget.test.ts
cd frontend && npm run test:perf                 # LCP + API latency gates (starts seeded API + vite preview)
make perf-budget                                 # build + bundle budget + LCP + API latency tests
```

## CI wiring

- `.github/workflows/ci.yml` `web` job: `npm run budget` runs **after** `npm run build`.
- `.github/workflows/ci.yml` `e2e` job: `npm run test:perf` runs after the e2e suite
  (Chromium, uv, and frontend deps are already installed there). It runs both the LCP tests
  and the API latency tests.

Either failure turns CI red.

## Changing thresholds

Thresholds live in code: `BUDGET_GZIP_KB` in `frontend/scripts/check-bundle-budget.mjs`,
`LCP_BUDGET_MS` in `frontend/perf/performance.spec.ts`, and `API_LATENCY_BUDGET_MS` in
`frontend/perf/apiLatency.ts`. Any change is a human decision and must update this document
and the constants together in the same PR.
