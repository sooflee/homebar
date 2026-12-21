# Focus note for Idea Scout / UX simulation (2026-12-21)

Phase 2 (G8 — Party-proof reliability & observability) is now in progress. Please prioritize
ideas that close these open G8 capability gaps (see `docs/GOALS.md` and `docs/kb/graph.json`):

- **Error monitoring** — frontend + Worker errors captured (Sentry or Cloudflare logs) and
  auto-filed as deduped bug issues with stack/frequency; no new heavy dependency unless clearly
  needed.
- **Analytics / funnel** — privacy-friendly, cookie-free page/event counters (e.g. Cloudflare
  Web Analytics or a tiny Worker endpoint + D1 table) showing guest drop-off (menu → cart →
  order placed → status viewed) without tracking individuals.
- **In-app feedback channel** — a lightweight "Report a problem / suggest an idea" link or
  form on guest/staff pages that opens a GitHub issue (or writes to a feedback table the
  Scout/PM can read), low-friction on mobile.
- **Performance budgets** — LCP / bundle-size / API-latency budget in CI for landing and guest
  menu (Lighthouse CI or Playwright timing asserts + size check).
- Also welcome: accessibility fixes found by axe/WebKit personas, and small polish ideas from
  the staff queue / admin pages now shipped.

Keep ideas small (one PR), evidence-backed and linked to goal ids (prefer G8/G7/G1). Do not
re-file already-shipped or open-issue work (#7/#8/#12, #36–#40).
