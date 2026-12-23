# 0021 — Pin actions, agent CLI installers, and wrangler; scope privileged tokens

**Status:** Accepted (2026-12-21)

## Context

The security audit (#81) found that workflows holding `AGENT_PUSH_TOKEN`, `CLOUDFLARE_API_TOKEN`,
or a write-scoped `GITHUB_TOKEN` executed mutable third-party code: floating action tags
(`actions/checkout@v7`, `astral-sh/setup-uv@v7`, `actions/setup-node@v7`, `actions/cache@v4`,
`actions/upload-artifact@v7`), unpinned agent CLI installs (`npm install -g` without versions and
`curl -fsSL https://opencode.ai/install | bash`), and `npx --yes wrangler` during deploy. Tokens
were also declared in job-level `env`, so dependency and CLI install steps inherited writer or
deploy credentials even though those steps never used them. A compromised upstream tag/package/
installer could therefore push code, merge PRs, or exfiltrate secrets.

## Decision

1. **SHA-pin every workflow action.** Every `uses:` in `.github/workflows/*.yml` references a
   40-character lowercase commit SHA with a trailing version comment (`# vN`). Dependabot's
   existing `github-actions` grouping keeps the pins updated.
2. **One pinned agent-CLI installer.** `.github/scripts/install-agent-cli.sh` installs the CLI
   selected by `AGENT` (default `deepseek`) using exact versions pinned as constants
   (`CLAUDE_CODE_VERSION`, `CODEX_VERSION`, `OPENCODE_VERSION`), with no ranges or `curl | bash`.
   Claude Code and Codex come from exact npm versions. OpenCode's npm `opencode-ai` package
   still ships the v1 CLI without `--standalone`, so OpenCode is installed from the official
   `anomalyco/opencode` v2.6.6 Linux x64 release tarball after verifying its pinned SHA-256
   checksum (`OPENCODE_LINUX_X64_SHA256`). All ten agent workflows call it; the three that
   copy `.github` to `/tmp/harness` (fix, conflict-repair, review) call the trusted copy there.
   Those three check out `main` before copying (review explicitly sets `ref: main` on its
   first checkout) so PR-controlled scripts are never executed with privileged tokens.
   Until the script lands on `main`, `alignment.yml` and `review.yml` bootstrap from the PR
   head's copy when the main copy is absent; that fallback disappears once merged.
3. **Pinned wrangler.** `wrangler` is an exact `devDependencies` entry in
   `frontend/package.json` (locked in `frontend/package-lock.json`), and both
   `.github/workflows/deploy.yml` and `Makefile` invoke `frontend/node_modules/.bin/wrangler`
   instead of `npx wrangler` / `npx --yes wrangler`.
4. **Step-scoped credentials.** No workflow declares `secrets.*` or `github.token` in job-level
   `env`. Each privileged token (`PUSH_TOKEN`, `CLOUDFLARE_*`, `MERGE_TOKEN`,
   `ERROR_MONITOR_TOKEN`, `GH_TOKEN`) is passed only to the specific steps that consume it.
5. **Regression tests.** `tests/test_workflow_supply_chain.py` (stdlib-only regex checks) fails
   on mutable tags, inline/unpinned installers, `npx wrangler`, job-level secrets, and
   over-broad step scoping.

## Consequences

- Install and setup steps no longer inherit writer or deploy credentials; a compromised action
  or package runs with only the credentials its own step needs.
- Workflow actions, agent CLIs, and wrangler move only via reviewed exact pins (Dependabot PRs).
- Local `make db-migrate-local` / `db-migrate-remote` / `deploy-pages` now require
  `npm --prefix frontend ci` (or `npm install`) first so the pinned local wrangler binary exists.
- Out of scope: pinning `uvx bandit` (unprivileged job), tighter `permissions:` blocks, token
  rotation, and release-binary checksums for the npm-installed agent CLIs (Claude Code, Codex).
