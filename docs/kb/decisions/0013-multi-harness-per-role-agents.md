# 0013 — Multiple agent harnesses (Claude Code / OpenCode / Codex / Aider) and per-role selection

**Status:** Accepted (2026-12-21)

## Context

Claude Code driven through DeepSeek's Anthropic-compatible shim is serviceable but fragile
(model-name warnings, occasional malformed JSON/tool-call quirks). DeepSeek's native API is
OpenAI-compatible, so OpenAI-format harnesses can be more reliable. The owner asked which
other harnesses are usable and how to switch per role.

## Decision

1. **Harnesses in the adapter** (`.github/scripts/agent-run.sh`):
   - `deepseek` — Claude Code CLI → DeepSeek Anthropic-compatible endpoint (existing).
   - `claude` — Claude Code CLI → Anthropic (for when Claude is available).
   - `opencode` — OpenCode CLI (`opencode run --standalone --auto --model
     deepseek/deepseek-v4-pro`), DeepSeek via OpenCode's provider (key from
     `DEEPSEEK_API_KEY`). `--auto` approves non-denied tool permissions on the ephemeral
     runner; model default `deepseek/deepseek-v4-pro`, override with `AGENT_MODEL`.
   - `codex` — OpenAI Codex CLI (`codex exec`) pointed at DeepSeek's OpenAI-compatible API
     (`https://api.deepseek.com/v1`, provider block written to `$CODEX_HOME/config.toml`,
     `model = deepseek-chat` default). Runs with approvals off + full access on the ephemeral
     runner (network is needed for `gh`). Final message captured via `--output-last-message`.
   - **Aider / Goose / OpenHands** are not wired as adapter branches yet; Aider is a good
     fallback for pure code-edit roles (native `--model deepseek/deepseek-chat`).
2. **Per-role harness selection via repo variables** (each falls back to `AGENT`, then
   `deepseek`; model falls back to `AGENT_MODEL`):
   - `AGENT_BUILD` / `AGENT_MODEL_BUILD` — `build.yml` (implement + verify + review loop)
   - `AGENT_FIX` / `AGENT_MODEL_FIX` — `fix.yml` (PR check repair)
   - `AGENT_REVIEW` / `AGENT_MODEL_REVIEW` — `review.yml` (standalone fresh review)
   - `AGENT_ALIGNMENT` / `AGENT_MODEL_ALIGNMENT` — `alignment.yml`
   - `AGENT_GROOM` / `AGENT_MODEL_GROOM` — `groom.yml`
   - `AGENT_IDEAS` / `AGENT_MODEL_IDEAS` — `idea-scout.yml`
   - `AGENT_UX` / `AGENT_MODEL_UX` — `ux-sim.yml`
   Workflows install only the CLI for the role's harness (`claude`/`deepseek` → Claude Code,
   `codex` → `@openai/codex`, `opencode` → official OpenCode v2 release tarball with a pinned
   SHA-256 checksum; see decision 0021).
3. **`review.yml` dispatch overrides**: manual runs accept optional `agent` and `agent_model`
   inputs (e.g. `gh workflow run review.yml -f pr_number=26 -f agent=opencode`), so a role can
   be tried with another harness without changing repo variables.
4. **Recommended split**: read-only JSON roles (groom, alignment, review, ideas, UX critic)
   → OpenCode + DeepSeek; write roles (build/fix/revision) → Codex or OpenCode (or Claude
   Code + real Claude later); fall back to anything if a harness misbehaves.

## Alternatives considered

- One global harness only — loses per-role flexibility and makes A/B tests hard.
- Driving all roles with a custom hand-rolled tool loop — most control but more maintenance;
  keep as a future option if CLI JSON flakiness persists.
- Aider for every role — great for code edits, weaker for read-only JSON outputs.

## Consequences

- Switching a role is one repo variable (or a dispatch input); no workflow edits.
- Codex/OpenCode run with relaxed approvals on ephemeral CI runners; prompts still restrict
  tools and the harness/parser validates outputs.
- Codex config assumes the `@openai/codex` CLI flag names (`exec`, `-a never`, `-s
  danger-full-access`, `-m`, `--output-last-message`); adjust the adapter if a future CLI
  changes them. OpenCode 2.x flags verified locally (`--standalone`, `--auto`, `--model`).
- Docs (`HUMAN.md`, `operations/environments.md`, primer) list the variables and how to test.
