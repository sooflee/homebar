# Auth model

**Status:** Planned (no auth code on main yet — specs #1 and #5; see `docs/PRD.md` Roles)

No auth library. Everything uses stdlib crypto so it runs on Pyodide/Workers.

## Sessions

- Signed cookie value: `<base64url(payload)>.<base64url(HMAC-SHA256(payload, SESSION_SECRET))>`.
- Cookies: `HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure` in production. Session cookie names
  separate admin vs staff (e.g. `homebar_admin`, `homebar_staff`).
- `SESSION_SECRET` is a Worker secret (`npx wrangler secret put SESSION_SECRET`) and an env
  value locally/tests. Never commit it.
- In production the SPA and API share the `pages.dev` origin through the Pages `/api` proxy,
  so cookies are first-party with no CORS/SameSite cross-site issues.

## Identities

- **Admin (`users`)** — email (unique, case-insensitive) + password hashed with
  `hashlib.pbkdf2_hmac("sha256", …)` and a per-user random salt. Signup creates the bar + its
  single admin user and starts a session. Session payload carries `user_id`, `bar_id`, `role`.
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
- Rate/abuse hardening (e.g. order spam) is out of scope for the MVP specs; revisit later.
