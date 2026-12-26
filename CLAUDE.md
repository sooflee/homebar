# CLAUDE.md

The canonical agent rules for this repo live in `AGENTS.md` (imported below). Read it before
changing code.

Quick reminders:
- Read `ARCHITECTURE.md` and `docs/PRD.md` first; the GitHub issue/spec is the source of truth.
- Run `make check` before finishing; frontend changes need Playwright e2e coverage and
  `screenshot()` capture.
- Never edit `docs/GOALS.md` or goal nodes in `docs/kb/graph.json`; never touch secrets; never
  push to `main` directly or edit `.github/workflows`/scripts unless the spec says so.
- Keep `docs/kb/` and `docs/kb/graph.json` current when behavior/workflow/operations change.

@AGENTS.md
