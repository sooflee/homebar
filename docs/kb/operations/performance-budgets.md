# Performance budgets (CI gate)

**Status:** Current (issue #42, serves G8 + G7).

Two dependency-free gates keep landing (`/`) and guest menu (`/b/demo-bar`) fast enough for
guests on phones. Both run in CI and fail the build on regression.

## Budgets

| Budget | Threshold | Target | Measured by |
|---|---|---|---|
| Bundle size (JS + CSS) | **250 KB (256,000 bytes) gzip total** | production build (`frontend/dist`) | `frontend/scripts/check-bundle-budget.mjs` |
| Largest Contentful Paint (LCP) | **≤ 2500 ms** | `/` and `/b/demo-bar` at `390×844` Chromium | `frontend/perf/performance.spec.ts` |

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

## Local commands

```sh
cd frontend && npm run build && npm run budget   # bundle-size gate only
cd frontend && npm test                          # includes scripts/check-bundle-budget.test.ts
cd frontend && npm run test:perf                 # LCP gate (starts seeded API + vite preview)
make perf-budget                                 # build + bundle budget + LCP perf tests
```

## CI wiring

- `.github/workflows/ci.yml` `web` job: `npm run budget` runs **after** `npm run build`.
- `.github/workflows/ci.yml` `e2e` job: `npm run test:perf` runs after the e2e suite
  (Chromium, uv, and frontend deps are already installed there).

Either failure turns CI red.

## Changing thresholds

Thresholds live in code: `BUDGET_GZIP_KB` in `frontend/scripts/check-bundle-budget.mjs` and
`LCP_BUDGET_MS` in `frontend/perf/performance.spec.ts`. Any change is a human decision and must
update this document and the constants together in the same PR.
