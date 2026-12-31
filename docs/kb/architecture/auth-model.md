# Auth model

**Status:** Current for admin auth (issue #1: `src/auth.py`, `src/routes_auth.py`,
`tests/test_auth.py`), host auth UI (issue #20: `frontend/src/HostAuthForm.tsx`,
`frontend/src/pages/SignupPage.tsx`, `frontend/src/pages/LoginPage.tsx`,
`frontend/src/pages/AdminPage.tsx`), admin bar settings (issue #21: `src/routes_admin.py`,
`src/auth.py`, `tests/test_admin_bar.py`) and staff shift-code sessions (issue #5:
`src/auth.py`, `src/routes_admin.py`, `src/routes_staff.py`, `tests/test_shift_auth.py`,
`frontend/src/pages/StaffLoginPage.tsx`); guest tokens are implemented (`guest_token` in
localStorage, issues #3/#4). See `docs/PRD.md` Roles.

No auth library. Everything uses stdlib crypto so it runs on Pyodide/Workers.

## Admin sessions (implemented)

- Endpoints: `POST /api/auth/signup` (201), `POST /api/auth/login` (200),
  `POST /api/auth/logout` (204, idempotent), `GET /api/auth/me` (200/401). Success responses
  are `{user, bar}` (never `password_hash`); errors use `{"detail": ...}`.
- Cookie: `homebar_admin`, `HttpOnly`, `SameSite=lax`, `Path=/`, `Max-Age=604800` (7 days),
  and `Secure` when the request scheme is `https`. Successful signup/login also clear any
  stale `homebar_staff` cookie (`Max-Age=0`, same attributes) via `clear_cookie` in
  `src/auth.py`. Logout clears both `homebar_admin` and `homebar_staff` with `Max-Age=0` and
  the same attributes (does not require `SESSION_SECRET`, idempotent).
- Token: `<base64url(payload)>.<base64url(HMAC-SHA256(payload_b64, SESSION_SECRET))>`, both
  unpadded; payload is compact sorted-key JSON `{sub, bar_id, role, iat, exp}` with
  `role = "admin"` and a 7-day expiry. `verify_session` rejects malformed (including
  non-ASCII, bad base64/JSON), expired, or wrong-role tokens; `load_admin_session` also
  requires the `users` row to exist with role `admin` and matching `bar_id`.
- Passwords: `hash_password` stores
  `pbkdf2_sha256$600000$<base64url(salt)>$<base64url(hash)>` (16-byte random salt,
  `hashlib.pbkdf2_hmac("sha256", …)`); `verify_password` recomputes with the stored iteration
  count and compares with `hmac.compare_digest`. Unknown-email logins still run one PBKDF2
  computation against a fixed dummy salt before returning the same 401 detail.
- Validation: signup requires a valid email (trimmed, lowercase, ≤254 chars), password 8–128
  chars (not trimmed), bar name 1–80 chars after trim, and slug trimmed via
  `normalize_slug` (leading/trailing whitespace removed) then 2–40 lowercase URL-safe chars
  with single hyphens, not in `{api, staff, admin, b, login, signup}`; all strings must be
  UTF-8 encodable (lone surrogates are rejected). Duplicate email (case-insensitive) or slug
  returns 409, including when a concurrent signup wins the insert race. Bar + admin user are
  inserted atomically via `db.execute_many` (D1 `batch()`, local SQLite transaction).
- Secret: `SESSION_SECRET` comes from the Workers env binding (`request.scope["env"]`) or
  `os.environ`; when unset, signup/login/me fail closed with 500
  `{"detail": "SESSION_SECRET is not configured"}` — there is no default secret.
- Known limitation: sessions are stateless signed cookies. Logout clears the browser cookie,
  but a copied token remains valid until its `exp` (no server-side revocation table in the
  MVP; account lockout is also out of scope). Auth signup/login and staff shift-code sign-in
  are throttled per hashed client IP using fixed windows (`429` + `Retry-After` before any
  PBKDF2 or DB work): login and staff session `30` requests / `60` s, signup `30` requests /
  `600` s (`AUTH_RATE_LIMITS` in `src/error_store.py`, `auth_rate_limits` table from
  migration `202612231200_issue-131_auth_rate_limits.sql`).

## Host auth UI (implemented)

- Auto-routed pages: `/signup` (`frontend/src/pages/SignupPage.tsx`) and `/login`
  (`frontend/src/pages/LoginPage.tsx`) share `frontend/src/HostAuthForm.tsx`; `/admin`
  (`frontend/src/pages/AdminPage.tsx`) is the minimal host entry point.
- Forms use `noValidate` and submit snake_case JSON to `/api/auth/signup` (signup trims the
  slug before submitting) or `/api/auth/login`;
  on success they navigate to `/admin` (or, for login, to a validated `?next=` admin path; see
  below). Any non-OK response shows the server `detail` verbatim
  inline in `role="alert"` (422 validation, 409 conflicts, 401 bad credentials, 500 missing
  `SESSION_SECRET`), falling back to a generic message for non-JSON bodies; network failures
  show `Could not reach the server. Please try again.` without navigating.
- Admin deep links preserve their destination through login (issue #117;
  `frontend/src/adminLoginRedirect.ts`): `safeAdminNext` allowlists same-origin paths matching
  `/^\/admin(?:\/[A-Za-z0-9_-]+)*$/` up to 200 chars (rejecting off-site, protocol-relative,
  query/hash, traversal/encoded/dot, backslash, and non-admin paths), and `adminLoginPath`
  produces `/login?next=<encoded pathname>` for non-default admin paths while keeping `/admin`
  on plain `/login`. Every 401 redirect in `AdminPage`, `AdminSettingsPage`,
  `AdminOrdersPage`, and `AdminShiftCodesPage` (initial load, retry, create/save, revoke,
  load-more, refresh) uses it; explicit logout and non-401 error links still go to `/login`.
  When `GET /api/auth/me` fails transiently on `/admin` (non-401 or network error), the
  page keeps `Could not load admin` + `Back to log in` and adds a `Retry` button that returns
  to `Loading admin…` and re-fetches in place; a 401 on the retry still redirects to `/login`
  (issue #240, `frontend/e2e/admin-dashboard-retry.spec.ts`).
  `HostAuthForm` in login mode shows `<p class="host-auth-hint">Log in to continue</p>` only
  for a valid non-default `next`, returns to that path after a successful login, and ignores
  invalid or unsafe `next` values (falling back to `/admin`). Signup ignores `next` and lands
  on `/admin`. Wrong-password/validation/network errors stay on `/login` with `next` intact.
  Covered by `frontend/src/test/authRedirect.test.tsx` and the e2e deep-link flow in
  `frontend/e2e/admin-shift-codes.spec.ts`.
- `/admin` calls `GET /api/auth/me` on mount: 401 redirects to `/login` (with `next` only for
  other admin paths), other errors show an error state with a link back to `/login`, and
  success renders the bar name, signed-in email, `/b/<slug>` guest link, and a `Log out`
  button (`POST /api/auth/logout`).
- The landing page links to `Sign up`, `Log in`, and `Staff entry`.
- Playwright e2e (`frontend/e2e/host-auth.spec.ts`) runs against `scripts/e2e-backend.sh`,
  which exports a fixed non-production test `SESSION_SECRET` so auth calls work under
  Playwright; no production secret is committed.

## Admin bar settings (implemented, ADR 0025)

- Endpoints: `GET /api/admin/bar` (200) and `PATCH /api/admin/bar` (200) return the session
  bar as `{id, slug, name, tagline, currency, payments_enabled, payments_configured,
  price_exponent_mode, price_reentry_pending, price_reentry_at, menu_version, menu_digest}`.
  `bar_json` provides public/auth fields; the admin-only `_admin_bar_json` helper in
  `src/routes_admin.py` adds provider readiness, persisted price-exponent/reentry state, and
  the canonical menu digest used to build reentry manifests. Auth signup/login/me and public
  menu responses expose `price_exponent_mode` but not `payments_configured` or admin reentry
  fields. Both admin endpoints require an admin session cookie: missing, tampered, expired,
  wrong-role, wrong-bar, or deleted-user sessions return 401
  `{"detail": "Not authenticated"}`; unset `SESSION_SECRET` fails closed with 500
  `{"detail": "SESSION_SECRET is not configured"}`.
- `PATCH /api/admin/bar` accepts any subset of `name`, `tagline`, `slug`, `currency`, and
  `payments_enabled` (unknown fields such as `id` or `confirm_price_reentry` are ignored;
  `{}` returns the current bar without a write; explicit `null` is 422). Validation runs
  before any write: `name` trimmed 1–80 chars; `tagline` trimmed ≤120 chars (empty allowed);
  `slug` trimmed via `normalize_slug` (reserved slugs → 422 `Slug is reserved`, invalid →
  422 `Invalid slug`); `currency` trimmed/uppercased to 3 letters and must be in the ADR 0025
  allowlist (`JPY`/`KRW` zero-decimal; `USD`/`EUR`/`GBP`/`CAD`/`AUD`/`NZD` two-decimal;
  others → 422 `Unsupported currency`); strings must be UTF-8 encodable.
  `payments_enabled` must be a JSON boolean (422 otherwise). Enabling (`true`) requires a
  configured provider (else 409 `Payments provider is not configured`), rejects a pending
  reentry or zero-decimal bar not on `minor_units` (409 `Price re-entry is required before
  enabling payments`), and rejects unsupported stored currencies (422). A cross-exponent
  currency change while `payments_enabled = 1` returns 409; while disabled it atomically
  resets `price_exponent_mode = 'legacy_100'` and sets `price_reentry_pending = 1`.
  Disabling (`false`) is always allowed.
- Writes are **partial and guarded**: only supplied fields plus `updated_at` are updated.
  State-dependent writes (`currency`/`payments_enabled`, plus enabling) include snapshot
  guards on `currency`/`payments_enabled` (and `price_exponent_mode`/
  `price_reentry_pending` for enable); if a concurrent change makes the guarded `UPDATE`
  match 0 rows the endpoint returns 409 `Bar was modified concurrently; refresh and retry`
  with no write. After a successful update the bar row is re-fetched so the response returns
  committed state, not the pre-update snapshot. Slug uniqueness excludes the caller's own bar
  (concurrent takeover returns 409 `Slug is already taken`). Public menu lookups by slug
  reflect the new name/tagline/currency/payments flag, and the old slug returns 404.
- `POST /api/admin/bar/price-reentry` (admin-only, body dependency `reject_non_utf8_json`)
  accepts `{currency, base_menu_version, base_menu_digest, prices: [{drink_id, price_cents}]}`
  and enforces the ADR 0025 full-menu manifest contract: supported target currency,
  cross-exponent change rejected while payments are enabled, current `menu_version`/digest
  match, exact coverage of every bar drink once (409/422 with no writes on stale/incomplete/
  foreign/duplicate input), one atomic batch updating `drinks.price_cents` (menu triggers
  bump `menu_version`), setting `currency`/`price_exponent_mode = 'minor_units'`/
  `price_reentry_pending = 0`/`price_reentry_at`, and inserting a `price_reentry_events`
  audit row with submitted-price SHA-256 digest.
- UI (issue #37): auto-routed `frontend/src/pages/AdminSettingsPage.tsx` (`/admin/settings`,
  styles in `AdminSettingsPage.css`, linked from `/admin`) fetches `GET /api/admin/bar` on
  mount (401 → `/login?next=%2Fadmin%2Fsettings`, other errors show `role="alert"` + Retry),
  submits all four fields (trimming the slug so the saved value matches the previewed guest
  link) via `PATCH /api/admin/bar`, renders server `detail` errors inline in `role="alert"`
  (including 409 slug/concurrency conflicts) while preserving typed values, and updates the
  displayed guest link `/b/<slug>` after a saved slug change. Covered by
  `frontend/e2e/admin-settings.spec.ts`. The admin payments settings/price-reentry/review
  UI shipped in #339 (`/admin/payments`).

## Admin payment reviews (issue #335)

- Endpoints: `GET /api/admin/payment-reviews?status=open|resolved|ignored` (status optional;
  omitted returns all of the bar's review rows newest-first by `created_at DESC, rowid DESC`;
  an unknown status returns 422) returns `{"payment_reviews": [...]}`, and `PATCH
  /api/admin/payment-reviews/{review_id}` with
  `{"resolution_status": "resolved"|"ignored"}` returns the updated review object (other,
  missing, or non-string values return 422
  `{"detail": "resolution_status must be resolved or ignored"}`). Both depend on
  `_require_admin` and `user["bar_id"]`: missing, tampered, expired, staff/non-admin,
  wrong-bar, or deleted-user sessions return 401 `{"detail": "Not authenticated"}`; unset
  `SESSION_SECRET` fails closed with 500; unknown or cross-bar review ids return 404
  `{"detail": "Payment review not found"}` without writes. Staff have no access.
- Review JSON fields: `id`, `order_id`, `payment_session_id`, `source`, `reason`, `detail`
  (bounded to 500 chars), `provider_event_id`, `resolution_status`, `created_at`, and
  `resolved_at` — no `bar_id`, guest tokens/names, or secrets.
- Resolve/ignore is idempotent and auditable: the first resolution sets `resolved_at` (UTC
  `Z`); repeating the same PATCH is a no-op returning the unchanged row, and switching
  resolved↔ignored preserves the original `resolved_at`. `record_payment_review_event` in
  `src/payments.py` mirrors needs-review outcomes with `INSERT ... ON CONFLICT DO NOTHING`
  against the schema's partial unique dedupe indexes, so webhook/reconcile replay after an
  admin resolution/ignore never reopens or duplicates an alert. Every query filters by the
  session `bar_id`.

## Payment provider seam (issues #282/#331, fail closed)

- `src/payments.py` (Worker-safe: stdlib + `FastAPI Request`, no `sqlite3`/`local_db`)
  defines a `PaymentProvider` `Protocol` (`name`, `is_configured()`,
  `create_checkout(*, order_id, payment_session_id, amount_cents, currency,
  idempotency_key, success_url, cancel_url, metadata) -> {provider_session_id,
  checkout_url, expires_at}`, `expire_session(provider_session_id)`, and
  `retrieve_session(provider_session_id)` returning status, payment_status,
  payment_intent_status, amount_cents, currency).
- `StubPaymentProvider` (`name = "stub"`, `secret` stored `repr=False`) is local/test-only:
  it returns deterministic per-`payment_session_id` IDs/URLs (`stub_cs_<session>`,
  `stub://checkout/<session>`), replays idempotent retries, and serves
  retrieve/expire from process-scoped state shared across `resolve_payment_provider`
  calls (no network, filesystem, or logging side effects).
- `StripeProvider` (`name = "stripe"`, secret key and webhook secret `repr=False`) is a
  direct stdlib HTTPS/REST adapter (no Stripe SDK): form-encoded Checkout Session creation
  with `Idempotency-Key`, session retrieve with `expand[]=payment_intent`, and session
  expire. It uses `STRIPE_API_BASE` with an injectable transport for tests, bounded timeouts,
  sanitized errors (never secret/response bodies), and rejects HTTP redirects without
  forwarding `Authorization`. The shared checkout helper (`src/checkout.py`, staff route
  #333) calls it through `resolve_payment_provider`; the guest checkout route (#283) and the
  public webhook route (#334) are now wired, with the webhook verifying
  `Stripe-Signature` using `STRIPE_WEBHOOK_SECRET` only in `stripe` mode.
- Settings resolve from the Worker env binding (`request.scope["env"]`) first, then
  `os.environ`; empty/missing/whitespace values are unset. `resolve_payment_provider`
  normalizes the provider name (strip + lowercase): `stub` requires `HOMEBAR_LOCAL_DB`
  (local dev/test/e2e only; production Workers never set it) plus non-empty
  `PAYMENT_PROVIDER_SECRET`; `stripe` requires non-empty `STRIPE_SECRET_KEY`,
  `STRIPE_WEBHOOK_SECRET`, and a canonical-origin `PUBLIC_BASE_URL` (no path/query/fragment/
  credentials). Everything else returns `None`. `PAYMENTS_KILL_SWITCH` is fail-safe active
  for any value except `0`/`false`/`no`/`off` and forces `payments_configured` false
  (blocking new checkout sessions), while provider resolution for webhook/reconcile paths
  still works. `PAYMENTS_RECONCILE_MINUTES` (default 15, 1–1440) is the reconciliation
  cutoff window only; the Cron Trigger cadence is fixed at `*/15 * * * *`.
- Reconciliation maps provider session/PaymentIntent states to success/failed/expired/
  processing/ambiguous, records idempotent `payment_review_events` for amount/currency
  mismatch, provider ambiguity, or guarded-settlement rejection (`ledger_conflict` when a
  ledger row exists, `late_settlement` otherwise), and applies success only when the session
  is still `processing`, the order is `unpaid`, and any payment ledger row is unpaid with a
  matching amount/currency and no existing `paid` event. Expire maintenance retries
  `provider_expire_pending` sessions with persisted attempts/backoff/first-failure/error
  code, clears on success or provider 404, and records a guarded `expire_failure` review on
  non-retryable errors or the 8-attempt/24-hour cap (never for a concurrently succeeded
  session). `run_scheduled_payments` (called by `src/worker.py`'s `scheduled` handler) fails
  closed when the provider/database/reconcile-minutes config is unavailable.
- Fail-closed guarantees: no secret appears in API responses, error `detail`, logs, or
  provider `repr`; no live charges happen while provider env is unset or `payments_enabled
  = 0` (guest orders get `payment_status = "not_required"` and no provider call). The staff
  walk-up checkout-session route (#333, `src/checkout.py`), guest checkout route (#283), and
  public webhook route (#334) are wired, but production stays fail-closed while provider env
  is unset (webhooks still reconcile existing payments when the kill switch is active).

## Staff sessions (implemented)

- Endpoints: admin `POST /api/admin/shift-codes` (201, returns the plaintext `code` once),
  `GET /api/admin/shift-codes` (list, never plaintext or `code_hash`),
  `DELETE /api/admin/shift-codes/{id}` (204 soft revoke via `revoked_at`, idempotent, 404 when
  missing or another bar's); staff `POST /api/staff/session` (200, sets cookie),
  `DELETE /api/staff/session` (204, clears cookie, no `SESSION_SECRET` needed),
  `GET /api/staff/me` (200 bar + role + label, else 401). All admin and staff queries filter
  by the session's `bar_id`.
- Code format: 12 chars from `ABCDEFGHJKLMNPQRSTUVWXYZ23456789` (no `I/O/0/1`), displayed
  `XXXX-XXXX-XXXX` (60 bits). Input is normalized (whitespace/hyphens removed, uppercased).
  Stored only as `code_hash = "sha256$" + sha256(normalized)` (deterministic plain SHA-256,
  no salt, so login can look up the row and seeded demo codes are secret-independent). Login
  failures all return the same 401 `{"detail": "Invalid or expired code"}` with no cookie.
- Cookie: `homebar_staff`, `HttpOnly`, `SameSite=lax`, `Path=/`, `Max-Age=43200` (12 hours),
  `Secure` when the request scheme is `https`. Token uses the same
  `<base64url(payload)>.<base64url(HMAC-SHA256(...))>` scheme with `SESSION_SECRET`; payload
  is compact JSON `{bar_id, role, shift_code_id, iat, exp}` with `role` in `bartender|server`.
- `verify_session` accepts `role` in `admin|bartender|server` (`admin` requires string `sub`;
  staff roles require string `shift_code_id`); `load_admin_session` still rejects any
  non-admin role.
- Successful `POST /api/staff/session` sets `homebar_staff` and also clears any stale
  `homebar_admin` cookie (`Max-Age=0`, same attributes) via `clear_cookie`, keeping the two
  session cookies mutually exclusive. Failed staff sign-in emits no `Set-Cookie` headers;
  `DELETE /api/staff/session` clears only `homebar_staff` (unchanged).
- `load_staff_session` checks `load_admin_session` **first**: when both cookies are sent, a
  valid admin session wins and returns `{bar_id, role: "admin", shift_code_id: None, label:
  ""}` without consulting `homebar_staff`, so a stale staff cookie for another bar cannot
  shadow the host's own bar. Requests without an admin cookie add no extra DB query (the
  admin loader returns early). Otherwise it validates the staff cookie, then loads the
  `shift_codes` row by `id = shift_code_id AND bar_id` and rejects missing rows, revoked
  codes, role mismatches, or expired codes (`expires_at <= now`). Revoking or expiring a
  code therefore invalidates existing staff sessions.
- Guards for downstream staff endpoints: `require_staff_session` (401 `Not authenticated`) and
  `require_staff_roles(*roles)` (403 `Insufficient role`; role `admin` bypasses the role
  restriction).
- The staff queue (`frontend/src/pages/StaffQueuePage.tsx`) renders a `Sign out` button in its
  header when signed in; it uses the same role-aware sign-out as the menu manager: admin
  sessions (role `admin` from `GET /api/staff/me`) call `POST /api/auth/logout` and land on
  `/login`; staff sessions call `DELETE /api/staff/session` and land on `/staff`. Navigation
  happens regardless of the response/network outcome.
- Any `401` from a staff queue API call (`GET /api/staff/orders` polling/initial load,
  `PATCH /api/staff/orders/{id}`, `POST /api/staff/orders`, `GET /api/staff/me`) clears the
  queue's 3-second poll interval and stops further `GET /api/staff/orders` requests until the
  page is reloaded or the user signs in again; the page stays on the `Staff sign in required`
  state. A revoked or expired shift code therefore stops generating 401 traffic.
- `/staff/queue` and `/staff/menu` cross-link in their signed-in headers (`Menu` ↔ `Order
  queue`) and both expose a `Sign out` control: staff sessions call `DELETE
  /api/staff/session` and land on `/staff`; admin sessions (role `admin` from `GET
  /api/staff/me`) call `POST /api/auth/logout` and land on `/login` (issue #63).
- `SESSION_SECRET` is a Worker secret (`npx wrangler secret put SESSION_SECRET`) and an env
  value locally/tests. Never commit it. In production the SPA and API share the `pages.dev`
  origin through the Pages `/api` proxy, so cookies are first-party with no CORS/SameSite
  cross-site issues. The Playwright e2e backend (`scripts/e2e-backend.sh`) exports a fixed
  local-only test `SESSION_SECRET` default so auth calls work against the seeded demo server.

### Admin shift-code UI (implemented)

`frontend/src/pages/AdminShiftCodesPage.tsx` (auto-routed at `/admin/shift-codes`) lists the
admin's bar shift codes (label, role, created, expires/`Never`, revoked when set, and
`Active`/`Expired`/`Revoked` state; never plaintext or `code_hash`), creates codes with a
label, role, and optional expiry, and revokes codes after a `window.confirm` confirmation.
The plaintext code returned once by `POST /api/admin/shift-codes` is shown in a one-time
`New shift code` panel with a `Copy code` button and is never persisted in storage or the URL.
The panel retains the returned `shift_code` metadata alongside the plaintext and echoes a
`<label> · <Role> · Expires <expiry|Never>` line inside the panel's live status region (label
falls back to `Unlabeled`, roles display as `Bartender`/`Server`, and a set expiry renders as a
`<time>` using the same formatting as the list); `Copy code` copies only the plaintext.
A `401` from any admin call redirects to `adminLoginPath(location.pathname)` (login page with
the current admin path as `next`). See `frontend/e2e/admin-shift-codes.spec.ts`.

## Table QR token lifecycle and table-order isolation (issue #355)

- **Opaque high-entropy tokens.** `POST /api/admin/tables` and
  `POST /api/admin/tables/{id}/qr/rotate` mint `qr_token = secrets.token_urlsafe(24)`
  (192 bits, 32 URL-safe characters) via `_generate_table_qr_token` in
  `src/routes_admin.py`; tokens are never sequential IDs, labels, or slugs. The schema
  enforces global `qr_token` uniqueness (retry up to 3 times on rare collisions) and
  per-bar unique labels. Public lookup (`_resolve_table` in `src/routes_public.py`)
  normalizes/rejects oversized tokens and confirms the stored value with
  `hmac.compare_digest`; unknown or rotated old tokens return 404 `Table not found` and
  inactive tables return 410 `Table is unavailable` (never leaking token/bar data).
- **Rotation and deactivation.** `POST /api/admin/tables/{id}/qr/rotate` atomically
  replaces `qr_token` only while the table is active (`is_active = 1`, else 409 `Table is
  inactive`), so the old printed QR stops resolving immediately; `DELETE
  /api/admin/tables/{id}` (and `PATCH {is_active: false}`) soft-deactivates immediately.
  Rotation and deactivation are rejected with 409 `Table has active orders` (leaving the
  table, token, and audit log unchanged) while the table has any `pending`, `accepted`,
  `preparing`, or `ready` order; `served`/`cancelled` orders and orders on other tables or
  bars do not block. The guard is enforced both as a pre-check and atomically in each
  write via a bar/table-scoped `NOT EXISTS` subquery on `orders`, so a concurrent order
  insert still blocks the update. `PATCH` renames and reactivation remain allowed
  regardless of orders.
  Both paths require an admin session and bar scope (cross-bar/unknown → 404), and emit a
  warning-level structured audit record to the `homebar.table_audit` logger
  (`table_audit {"action": "table_qr_rotated"|"table_deactivated"|"table_activated",
  "bar_id", "table_id", "actor_admin_id", "created_at"}`) containing no token, password,
  session cookie, or other PII. WARNING matches the existing production error loggers so
  the record is emitted under the default root logging configuration. Activation/deactivation
  audit records are emitted only on an actual row transition (guarded UPDATE rowcount), so
  repeated/no-op PATCHes and racing DELETE/PATCH requests audit once.
- **Guest table-order binding.** Public table routes under `/api/bars/_tables/{qr_token}`
  derive `bar_id`, `table_id`, and the table's current `session_epoch` solely from the
  resolved token on the server; client-supplied `bar_id`/`table_id`/`slug`/`status`/
  `payment_status`/`total_cents`/`currency`/`price_exponent_mode` (and per-item prices)
  are ignored. Order reads filter by `bar_id`, `guest_token`, `table_id`, and
  `table_session_epoch`, so cross-table, cross-bar, cross-guest, and forged-order probes
  all fail closed with 404 `Order not found` (or 404/410 for invalid/inactive tokens).
  `POST /api/bars/_tables/{qr_token}/orders/{order_id}/checkout-session` adds the same
  table+guest+epoch binding before delegating to the shared checkout helper; orders keep
  their server-derived bar/table/currency/price-mode snapshots for payment, comp/void,
  and acceptance rules (`src/payments.py` `create_payment` now also uses the order's
  currency snapshot rather than the mutable bar currency).
- **Abuse throttling and secret-free logs.** Every public `/api/bars/_tables/*` token
  access is throttled before lookup via hashed fixed-window counters in
  `public_event_rate_limits`: the shared per-IP cap (7200 requests/60 s per hashed IP) is
  checked and counted first, before any per-token bucket row is created, and rotating
  tokens cannot bypass the IP cap; overflow returns 429 `Too many requests` +
  `Retry-After`. A second 1200 requests/60 s per hashed IP+token bucket is keyed on the
  normalized token and counted only for tokens that resolve to a real table, keeping
  token-keyed row growth bounded by the table inventory so unknown-token churn cannot
  evict other active rate-limit buckets. The caps leave ~2x headroom above the guest orders
  page's 3-second polling (~20 requests/min per active device) for ~30 devices at one table
  and ~180 devices behind restaurant guest Wi-Fi NAT, covering menu/order/checkout requests.
  Table order creation keeps the existing `allow_guest_order` per-guest-token/IP caps.
  Public-table tokens are redacted case-insensitively from client-error routes/messages
  and server-error paths/messages via the shared `error_logging.redact` helper
  (`/t/<token>` and `/api/bars/_tables/<token>` → `[redacted]`); no table token is logged or
  stored as PII.

## Identities

- **Admin (`users`)** — email (unique, case-insensitive) + password hashed with
  `hashlib.pbkdf2_hmac("sha256", …)` and a per-user random salt. Signup creates the bar + its
  single admin user and starts a session. Session payload carries `sub`, `bar_id`, `role`.
- **Staff (`shift_codes`)** — admin creates a code (label, role `bartender`|`server`, optional
  expiry). Plaintext code is shown once at creation; only the deterministic
  `sha256$<hex>` hash of the normalized code is stored. Entering a valid, unrevoked,
  unexpired code creates a staff session whose payload carries `bar_id`, `role`,
  `shift_code_id`. Revoking a code or expiring it invalidates new logins and existing
  sessions (checked against the row on every request).
- **Server vs Bartender** — for the MVP both have identical capabilities (work queue + menu
  read/write); the role label is kept for display/future differentiation.
- **Guest** — no login. A client-generated `guest_token` (UUID in `localStorage`) accompanies
  order creation and order reads. Guest endpoints return only orders whose `guest_token`
  matches; mismatches are 404s. Guest menu endpoints expose only public bar/menu fields.

## Authorization rules

- Admin-only: bar settings (`GET/PATCH /api/admin/bar`), shift codes, order history,
  payment reviews (`GET /api/admin/payment-reviews`, `PATCH /api/admin/payment-reviews/{review_id}`),
  and table/QR management (`/api/admin/tables*`, including rotate/deactivate).
- Any staff session or admin: staff queue, status transitions, menu CRUD, availability,
  table list/session close.
- No session: public menu `GET /api/bars/{slug}`, create order, guest order reads (with token),
  public table routes under `/api/bars/_tables/*` (with guest `guest_token` for orders), and
  the verified payment webhook.
- Every bar-scoped query filters by the session's `bar_id`; cross-bar access looks like 404.
  `load_admin_session` in `src/auth.py` is the reusable admin guard for admin endpoints;
  `require_staff_session` / `require_staff_roles` are the reusable staff guards (admin
  sessions are accepted as staff).
- Rate/abuse throttling covers guest orders (`allow_guest_order`), public table token
  access (hashed per-IP+token and per-IP windows in `public_event_rate_limits`), checkout
  writes, public events/feedback/client errors, and auth/staff sign-in attempts. Other
  bespoke rate hardening can be added per spec.
