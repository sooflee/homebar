# Auth model

**Status:** Current for admin auth (issue #1: `src/auth.py`, `src/routes_auth.py`,
`tests/test_auth.py`); staff shift-code sessions and guest tokens are planned (#3, #4, #5).
See `docs/PRD.md` Roles.

No auth library. Everything uses stdlib crypto so it runs on Pyodide/Workers.

## Admin sessions (implemented)

- Endpoints: `POST /api/auth/signup` (201), `POST /api/auth/login` (200),
  `POST /api/auth/logout` (204, idempotent), `GET /api/auth/me` (200/401). Success responses
  are `{user, bar}` (never `password_hash`); errors use `{"detail": ...}`.
- Cookie: `homebar_admin`, `HttpOnly`, `SameSite=lax`, `Path=/`, `Max-Age=604800` (7 days),
  and `Secure` when the request scheme is `https`. Logout clears it with `Max-Age=0` and the
  same attributes (does not require `SESSION_SECRET`).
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
  chars (not trimmed), bar name 1–80 chars after trim, and slug 2–40 lowercase URL-safe chars
  with single hyphens, not in `{api, staff, admin, b, login, signup}`; all strings must be
  UTF-8 encodable (lone surrogates are rejected). Duplicate email (case-insensitive) or slug
  returns 409, including when a concurrent signup wins the insert race. Bar + admin user are
  inserted atomically via `db.execute_many` (D1 `batch()`, local SQLite transaction).
- Secret: `SESSION_SECRET` comes from the Workers env binding (`request.scope["env"]`) or
  `os.environ`; when unset, signup/login/me fail closed with 500
  `{"detail": "SESSION_SECRET is not configured"}` — there is no default secret.
- Known limitation: sessions are stateless signed cookies. Logout clears the browser cookie,
  but a copied token remains valid until its `exp` (no server-side revocation table in the
  MVP; rate limiting/login lockout is also out of scope).

## Sessions (planned, staff)

- Signed cookie value uses the same `<base64url(payload)>.<base64url(HMAC-SHA256(...))>`
  scheme; separate cookie name (e.g. `homebar_staff`).
- `SESSION_SECRET` is a Worker secret (`npx wrangler secret put SESSION_SECRET`) and an env
  value locally/tests. Never commit it.
- In production the SPA and API share the `pages.dev` origin through the Pages `/api` proxy,
  so cookies are first-party with no CORS/SameSite cross-site issues.

## Identities

- **Admin (`users`)** — email (unique, case-insensitive) + password hashed with
  `hashlib.pbkdf2_hmac("sha256", …)` and a per-user random salt. Signup creates the bar + its
  single admin user and starts a session. Session payload carries `sub`, `bar_id`, `role`.
- **Staff (`shift_codes`)** — admin creates a code (label, role `bartender`|`server`, optional
  expiry). Plaintext code is shown once at creation; only a hash is stored (HMAC/SHA-256 with
  `SESSION_SECRET` or random salt, per spec). Entering a valid, unrevoked, unexpired code
  creates a staff session whose payload carries `bar_id`, `role`, `shift_code_id`. Revoking a
  code or expiring it invalidates new logins (existing sessions checked against the row).
- **Server vs Bartender** — for the MVP both have identical capabilities (work queue + menu
  read/write); the role label is kept for display/future differentiation.
- **Guest** — no login. A client-generated `guest_token` (UUID in `localStorage`) accompanies
  order creation and order reads. Guest endpoints return only orders whose `guest_token`
  matches; mismatches are 404s. Guest menu endpoints expose only public bar/menu fields.

## Authorization rules

- Admin-only: bar settings, shift codes, order history.
- Any staff session or admin: staff queue, status transitions, menu CRUD, availability.
- No session: public menu `GET /api/bars/{slug}`, create order, guest order reads (with token).
- Every bar-scoped query filters by the session's `bar_id`; cross-bar access looks like 404.
  `load_admin_session` in `src/auth.py` is the reusable admin guard for admin endpoints.
- Rate/abuse hardening (e.g. order spam) is out of scope for the MVP specs; revisit later.
