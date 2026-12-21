# 0003 — Frontend user validation with Playwright + PR screenshots

**Status:** Accepted (2026-12-21)

## Context

Agent-written frontend code needs proof it works for a real user, and reviewers need to see
the result without checking out the branch. The repo is private, so PR images must be
published somewhere GitHub can serve to collaborators without committing binaries to `main`.

## Decision

- Use **Playwright** (`@playwright/test`) for user-level validation: headless Chromium at a
  mobile viewport (390×844), tests in `frontend/e2e/`.
- Playwright's `webServer` starts a **seeded demo backend** (`scripts/e2e-backend.sh` →
  `scripts/seed_demo.py` into `/tmp/homebar-e2e.db`, uvicorn on :8100) and Vite (:4173).
- Screenshots are taken via `screenshot(page, name)` helper, which only writes files when
  `SHOT_DIR` is set — normal local and CI runs stay clean.
- The build workflow sets `SHOT_DIR=/tmp/ui-shots`, requires frontend specs to add/update a
  Playwright test, and runs the e2e suite as a harness gate.
- `.github/scripts/open-pr.sh` uploads PNGs to the orphan **`pr-assets`** branch under
  `issue-<N>/` (preserving earlier folders) and embeds them in the PR body using
  `https://github.com/<repo>/blob/pr-assets/issue-<N>/<file>?raw=true`, with full-size links
  as a fallback. Captions come from `screenshots[]` in the agent result JSON.
- CI runs `npm run test:e2e` as its own `e2e` job on every PR and push to main.

## Alternatives considered

- Commit screenshots into the PR branch/material into `main` — pollutes the repo and history.
- GitHub attachment upload endpoint — unofficial/fragile.
- Host screenshots on the public site — leaks test artifacts into production.

## Consequences

- Any UI change now has an executable user journey plus visual evidence on the PR.
- Adding Playwright added a dev dependency and ~1 min to CI.
- `pr-assets` grows over time; it can be pruned periodically without affecting code.
- Private-repo inline rendering of `blob/...?raw=true` images can vary; the "Open full size"
  link is always included so reviewers can view the screenshot in GitHub's file viewer.
