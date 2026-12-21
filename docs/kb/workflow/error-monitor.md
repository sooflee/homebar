# Error monitoring & auto-filed issues (issues #54, #68, #75)

**Status:** Current

Frontend and Worker/API errors are captured into D1, bounded by retention caps, exposed in
aggregated form through a bearer-protected digest, and turned into deduped GitHub issues by
the scheduled **Error monitor** workflow.

## Capture → storage → retention

| Piece | Path | Role |
|---|---|---|
| Frontend capture | `frontend/src/errorReporting.ts`, `ErrorBoundary.tsx`, `src/routes_public.py` (`POST /api/bars/client-errors`) | Global `error` / `unhandledrejection` + render errors → bounded, token-redacted reports with `route`, `error_name`, `error_message`, `release`, `bar_slug` → `client_errors` × `release` |
| Worker/API capture | `src/error_logging.py` (`ServerErrorLoggingMiddleware`) | Unhandled `/api/*` exceptions → generic 500 + structured log + `server_errors` row (bounded/redacted, `release`, best-effort bar resolution) |
| Retention | `src/error_store.py` (`prune_error_table`) | Best-effort prune after each insert: delete rows older than **30 days** and cap each table at the newest **1000 rows**; failures never break error capture |
| Release stamp | `vite.config.ts` + `src/release.py` | Build injects `__APP_RELEASE__` + `<meta name="homebar-release">`; Worker exports `RELEASE` in `/api/health`; both normalize full git SHAs to 7-char short SHAs |
| Digest endpoint | `src/routes_internal.py` (`GET /api/internal/error-digest`) | Bearer `ERROR_MONITOR_TOKEN` required; groups within a window (1–168h) by SHA-256 fingerprint over `(source, release, route, error_name, error_message)`, returns count/first/last/sample, supports `min_count`, max 50 groups |

## Error monitor workflow

- Workflow: `.github/workflows/error-monitor.yml` — every 6 hours + manual
  (`window_hours` default 24, `threshold` default 2).
- Script: `.github/scripts/error_monitor.py` — fetches the digest with
  `ERROR_MONITOR_TOKEN`, lists existing `source:error-monitor` issues, and:
  - creates one issue per new fingerprint: `bug`, `lane:bug`, `source:error-monitor`
    (+ `priority:p1` for server errors or count ≥ 5), assigned to `ISSUE_ASSIGNEE` (sooflee);
  - updates the issue body when count/last-seen changes; skips unchanged groups; reopens +
    updates a closed issue only when `last_seen` is after its `closedAt` (or after the old
    `last_seen` when `closedAt` is unavailable), so stale window rows never refile a fixed bug;
  - caps new issues per run (`MAX_NEW_ISSUES`, default 10) and only files groups meeting the
    threshold (`ERROR_ISSUE_THRESHOLD`, default 2);
  - embeds `<!-- homebar-error-fingerprint:<16hex> -->` and
    `<!-- homebar-error-stats:{...} -->` markers for dedupe and avoids PII/tokens. Markers are
    only trusted on the first two lines of a monitor-created issue body; untrusted error
    name/route/message text is rendered as literal code (backticks, HTML comments, and
    `@` mentions neutralized).
- Manual: `gh workflow run error-monitor.yml -R sooflee/homebar -f threshold=1 -f window_hours=24`.

## Release drift detection

`frontend/live/smoke.spec.ts` asserts `/api/health.release` and the SPA
`<meta name="homebar-release">` both equal the live-smoke workflow's expected `main` short SHA
(`EXPECTED_RELEASE`, computed via `gh api .../commits/main`). A stale Worker or Pages deploy
fails live smoke and triggers the deduped `source:live-smoke` issue. Deploy passes
`--var RELEASE:<short-sha>` to the Worker and `VITE_RELEASE` to the Pages build.

## Secrets / migration notes

- `ERROR_MONITOR_TOKEN`: random Worker secret (`wrangler secret put ERROR_MONITOR_TOKEN`)
  and GitHub Actions secret of the same name; the endpoint returns 503 if unset, 401 for
  missing/wrong bearer.
- Migrations `202612211600_issue-43_client_errors.sql` and
  `202612211700_issue-53_server_errors.sql` include the `release` column + release index
  (they were not yet applied to production D1 when #75 shipped; fresh/local D1 gets them).
