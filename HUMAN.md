# HUMAN.md — the Human Ops Manager role

You are the **human ops manager** for Opentap's agent pipeline. Agents draft specs, write
code, run checks, review each other, and keep documentation current. You own **direction,
approval gates, and the final calls** — and nothing else. The job is ~10–15 minutes a day:
keep the queue healthy, confirm what is worth building, answer goal questions, and merge
clean PRs.

- Local mission control: `make dashboard` → **http://127.0.0.1:4310** (Agent Ops)
- Repo: https://github.com/sooflee/opentap · Live app: https://homebar-8d5.pages.dev
- Goals: [`docs/GOALS.md`](docs/GOALS.md) (Phase 1 exit review: `docs/kb/decisions/0017`; Phase 2 DoD in GOALS) · System map: [`docs/kb/README.md`](docs/kb/README.md)

## 1. What only you can do (human-only gates)

| Responsibility | Where / how | Why human-only |
|---|---|---|
| **Set goals, phases, non-goals** | Edit `docs/GOALS.md` + `goal:*` nodes/edges in `docs/kb/graph.json`; run `make graph-check` | Agents must never invent or rewrite goals |
| **Approve specs** | Add **`spec:approved`** (Agent Ops **Backlog → ✓ Approve spec & build**, or `gh issue edit N --add-label spec:approved`) **after reading the spec** | This is where scope/value judgment lives |
| **Backlog decisions** | Agent Ops **Backlog — do we need it?** → `✓ Yes — draft spec` / `✓ Approve spec & build` / `↻ Regenerate` / `✕ Not now`, or labels/comments | Yes/no on Scout + UX-sim + template ideas |
| **Answer goal questions** | Reply on the PR, then re-run **Goal alignment** (`gh workflow run alignment.yml -f pr_number=N`) | `needs-goal-confirmation` needs a human decision |
| **Merge PRs (risk med/high)** | GitHub UI or `gh pr merge N -R sooflee/opentap --squash --delete-branch` | Small, non-protected `risk:low` and `risk:med` PRs (≤300 changed lines, no protected paths) with `agent:reviewed` + `goal:aligned` + all checks green auto-merge via the **Merge gate**; high, oversized, protected-path, or blocking-label PRs stay for you. Conflicts are auto-repaired by **Conflict repair** (bounded; flags `agent:needs-human` if it can’t resolve) |
| **Resolve failures** | `agent:needs-human` issues / `needs-revision` PRs, then clear the label | Human decides retry, fix, or close |
| **Prioritize / order** | `priority:p0` / `priority:p1` labels, `depends_on` edges in `graph.json` | Ordering is a product call |
| **Secrets, keys, budgets, settings** | GitHub secrets/variables, Cloudflare secrets, Actions minutes, API spend | Security / money |
| **Change pipeline config** | `docs/kb/concurrency.json` via PR (`wip_limit`, `groom_wip_limit`, `spec_review_buffer`, …) | Capacity/policy call |

Everything else — drafting specs, scheduling, coding, tests, screenshots, review, alignment,
idea generation, UX simulation, KB updates, deploys — is automated. Stay out of it unless
something breaks.

## 2. What agents own (hands-off)

- **Auto-groom**: raw ideas become `spec:ready-for-review` while fewer than
  `spec_review_buffer` (5) specs await review; up to `groom_wip_limit` (3) auto-grooms run
  concurrently. Approved-but-un-specced issues are auto-groomed **and the
  inherited `spec:approved` is cleared** — specs always come back for your confirmation.
- **Scheduler**: dispatches builds within WIP 8, file-conflict locks, per-hot-path/group exclusivity,
  `depends_on` order (`blocked:dependency`), priorities (`priority:p0` > `p1` > default).
- **Build spec**: implements the approved spec, runs `make check`, the **repro gate** (new
  tests fail on `main`, pass on the branch), **Playwright user validation + screenshots**
  (with bounded auto-fix: up to 2 fixer passes on failures), opens the PR, runs the **review
  loop** (fresh reviewer, inline comments, up to 2 revision rounds), then **Goal alignment**.
- **Fix checks** (`.github/workflows/fix.yml`): when CI or Review fails on an open PR, a
  write-mode fixer agent repairs it (up to 2 attempts per PR; pushes only when `make check` +
  e2e pass locally; then checks re-run). If it can't, the PR gets `agent:needs-human` +
  `Auto-fix attempt` / `Auto-fix stopped` comments. Goal-alignment failures are never
  auto-fixed.
- **Conflict repair** (`.github/workflows/conflict-repair.yml`): when an open PR conflicts
  with `main` (on main push, every 4h, or manual `pr_number`), a write-mode agent merges
  main into the branch, resolves conflict markers keeping both sides, verifies `make check`
  + Playwright e2e, and pushes the merge commit with `AGENT_PUSH_TOKEN` (max 2 attempts/PR;
  else comments + `agent:needs-human`). No human rebase needed for normal conflicts.
- **Idea Scout** (daily 13:00 UTC): read-only → `idea` + `source:scout` issues from
  goals/graph/backlog/`docs/inbox/`/code plus deterministic signals appended by
  `scripts/idea_signals.py` (capability gap audit, out-of-scope harvest from closed specs/PRs,
  TODO/FIXME ledger, recent failed runs).
- **UX simulation** (daily 15:00 UTC): 9 personas (incl. host setup, bartender rush,
  guest group order) act as users in Chromium + WebKit → transcripts/screenshots → read-only
  critic → `idea` + `source:ux-sim` findings.
- **Error monitor** (every 6h + manual): fetches the bearer-protected production error digest
  (`client_errors` + `server_errors`, release-tagged, retention-pruned) and opens/updates one
  deduped `bug` + `lane:bug` + `source:error-monitor` issue per fingerprint (assigned to you).
- **Security audit** (weekly Mon 05:00 UTC + manual): read-only security agent reviews code,
  auth, isolation, headers, secrets and CI; files up to 4 evidence-backed findings — private draft security advisories for exploitable/sensitive issues, or `idea` issues labeled `lane:*`, `security`, `source:security-audit` for public hardening (zero findings allowed; deduped).
- **Quality/telemetry issues**: live smoke (now also checks release drift vs `main`), flake
  check and security scan (non-PR failures) open/comment deduped bug issues
  (`source:live-smoke`, `source:flake-check`, `source:security`). G8 gap issues are filed
  with `source:goal-gap` until tracked.
- **CI / Deploy / KB**: checks on PRs, batched human-approved CD via `deploy-candidate.yml`
  (`deploy:ready` issue → your `deploy:approved` label → `Deploy`), KB/graph updates inside PRs
  and by the KB rule (see rule 12 in `AGENTS.md`).

## 3. The pipeline at a glance

```
idea ──auto-groom──► spec:ready-for-review ──HUMAN spec:approved──► agent:queued
     ──► agent:running ──► PR (agent:reviewed + goal:aligned) ──HUMAN merge──► done
                                             │
                      needs-goal-confirmation / needs-revision / agent:needs-human
                                    └── HUMAN resolves ──► continues
```

Labels you will see: `idea`, `source:scout`, `source:ux-sim`, `source:goal-gap`, `source:security`, `source:error-monitor`, `source:security-audit`, `security`, `idea:declined`,
`agent:grooming`, `spec:ready-for-review`, `spec:approved`, `needs-spec`,
`blocked:conflict`, `blocked:dependency`, `agent:queued`, `agent:running`,
`agent:reviewed`, `needs-revision`, `goal:aligned`, `needs-goal-confirmation`,
`agent:needs-human`, `priority:p0`/`p1`, `lane:*`, `risk:*` (`automerge` is not used yet).

## 4. Daily playbooks

### A. Open Agent Ops (http://127.0.0.1:4310)

**Triage discipline:** decide every raw idea within ~2–3 days (yes/no, don't let it linger);
approve specs only after reading them against the five gates in §4B; keep the rolling window
bounded (2–5 specs ready, ≤4–5 approved in flight); use `priority:p0/p1` and `depends_on`
only to reflect a real ordering call; prune stale/duplicate ideas weekly with `idea:declined`.

1. **Backlog — do we need it?** — the queue asking you questions. For each card:
   - Raw idea → **"Do we need this feature?"** → `✓ Yes — draft spec` (adds `groom`) or
     `✕ Not now` (adds `idea:declined`, comments, closes as not planned).
   - Spec ready → **"Do we need this feature? Approve its spec to start the build."** →
     `✓ Approve spec & build` (`spec:approved`), `↻ Regenerate` (re-groom), `✕ Not now`.
2. **Needs you** — PRs with `needs-goal-confirmation` (read the quoted question), and
   PR/issue `agent:needs-human`. Resolve per §4D/§4E.
3. **Open pull requests** — check gates and merge (§4C).
4. **Agents working now / WIP slots** — is anything stuck or is the queue empty?
   Keep 1–3 approved specs waiting; don't approve the whole backlog.
5. **Backlog calls** stat — aim for zero items older than a few days.

> Agent Ops is local and reads GitHub through your `gh` login. Its buttons only perform the
> validated backlog actions (approve / groom / decline). Everything else is still `gh`/UI.

### B. Review and approve a spec (2–4 minutes)

Read the spec comment (`### Drafted spec (agent)` on the issue; `gh issue view N --comments`).
Check the five gates:

1. **Goals & phase** — `Goals:` line names the right G-id for the current phase; no MVP
   non-goals (real payments/Stripe, tips, inventory, guest accounts, docs busywork).
2. **Scope** — one small PR (< ~300 lines), In scope / Out of scope explicit, `Touches:` lists
   exact files (drives conflict locks and parallel safety).
3. **Acceptance criteria** — each observable by a command or test.
4. **Test plan** — fail-before/pass-after test; frontend specs include Playwright UI
   validation with screenshot names.
5. **Assumptions** — reasonable defaults; reuse-first ladder (no new dependency/abstraction
   unless needed).

Then:
- **Good** → add `spec:approved` (**Approve spec & build**). That's it — Scheduler takes over.
- **Fixable** → edit the spec comment directly (pencil) or re-add `groom` to regenerate; only
  approve afterwards.
- **Wrong / too big / out of order** → comment why; don't approve; optionally close, or add
  `priority:*` to defer. Never approve a spec you haven't read.

**Ordering & rolling window:** approve **2–4 at most** in flight, in dependency order
(`docs/kb/graph.json` `depends_on` edges: `#5→#1`, `#7→#5`, `#4→#3`, `#6→#3+#5`, `#9→#5`,
`#10→#1+#3`, `#8→#1`, `#12→#3+#6`). The Scheduler holds unmet dependencies as
`blocked:dependency`; keep `priority:p0`/`priority:p1` for urgent reordering.

Approving an issue that has **no spec yet** is allowed but auto-groom runs first and clears
the approval, so the spec always waits for your review anyway — prefer approving after review.

### C. Review and merge a PR

Each agent PR (`Implement #N: …`, branch `agent/issue-N`) includes: summary, verification
(`make check`, repro-gate log, Playwright e2e), UI validation notes + screenshots, reviewer
verdict, alignment verdict.

Before merging:
- **Gates green:** `agent:reviewed` (no `must_fix` findings), `goal:aligned`, no
  `needs-revision`, no `needs-goal-confirmation`, CI green if checks ran (agent PRs built by
  `GITHUB_TOKEN` often show no separate CI checks — the build workflow already ran the same
  gates; run `make check` + `npm --prefix frontend run test:e2e` locally if unsure).
- **Risk tier:** `risk:low` → skim diff + screenshots; `risk:med` → read the diff; `risk:high`
  → check out and test locally (`gh pr checkout N -R sooflee/opentap`).
- **Screenshots:** compare before/after expectations on the PR body.
- **Merge:** `gh pr merge N -R sooflee/opentap --squash --delete-branch` (or GitHub UI).
  `Closes #N` closes the issue; Scheduler picks up next work when a PR closes.

Do **not** merge PRs carrying `needs-goal-confirmation` or `needs-revision`, or anything red.

### D. Answer a goal question (`needs-goal-confirmation`)

1. Open the PR's **Goal alignment check (agent)** comment → read the **🖐 Human intervention
   needed** question.
2. Answer it on the PR as a comment (confirm the goal, reject, or decide the goal is changing).
3. Then:
   - **Existing goal stands / PR is on goal** → re-run:
     `gh workflow run alignment.yml -R sooflee/opentap -f pr_number=<N>`; it re-reviews and
     flips to `goal:aligned` (label removed automatically) if satisfied.
   - **Goal is changing** → edit `docs/GOALS.md` and the `goal:*` nodes/edges in
     `docs/kb/graph.json` (human-approved PR, `make graph-check`), then re-run alignment.
   - **Declined** → close the PR (and issue if needed; remove `agent:running` etc.).
4. A PR stays blocked until a human resolves this. Never "just remove the label".

### E. Unblock failures (`agent:needs-human`, `needs-revision`)

> **First, check whether the fixer already handled it.** Build-phase check failures are
> auto-repaired by `verify-with-fix.sh` (up to 2 fixer passes before `agent:needs-human` on
> the issue). Open-PR CI / `needs-revision` Review failures are auto-repaired by the **Fix
> checks** workflow: watch for an `Auto-fix attempt N` comment with a pushed commit (checks
> re-run automatically), or an `Auto-fix stopped` / failed-attempt comment + PR label
> `agent:needs-human`. You only act when the fixer stops or the cap (2 attempts/PR) is reached.

- **Conflicts / `agent:needs-human` on a PR**: the **Conflict repair** workflow should have
  attempted an automated merge+resolution on the last main push (comment `### Auto conflict
  repair — resolved` with a pushed merge commit, or an attempt comment + `agent:needs-human`).
  If it stopped or you want to force another try:
  `gh workflow run conflict-repair.yml -R sooflee/opentap -f pr_number=<N> -f force=true`.
  Otherwise rebase/merge locally and push, or re-run the build.
- **`agent:needs-human` on an issue** → a workflow step failed. Each failed run now posts
  (and updates) an **"⚠️ Agent run failed — needs a human"** comment on the issue with the
  failed step(s), a run link, and the specific fix it needs from you. Read that first, then
  the failed step log:
  - missing spec → spec guard worked; add `groom`, review spec, then `spec:approved`;
  - agent/checks/repro/e2e failed → fix the cause (comment, regenerate spec with `groom`,
    adjust scope) then **remove the `agent:needs-human` label** — removing it triggers the
    Scheduler again;
  - `groom.yml` failed → removes `agent:grooming` + adds `agent:needs-human`; re-add `groom`
    after removing `agent:needs-human`.
- **`needs-revision` / red CI on a PR** → the Fix checks workflow normally picks it up from
  the failed CI/Review run, attempts repair up to 2 times, and pushes a fix as you
  (`AGENT_PUSH_TOKEN`) if `make check` + e2e pass locally. When it stops (`agent:needs-human`
  on the PR, or you want to force another pass): read the inline review comments / attempt
  comments and the failed run logs, then either fix locally/push, or run:
  `gh workflow run fix.yml -R sooflee/opentap -f pr_number=<N> -f force=true`; or close the
  PR. A human push or a fixer push makes `Review` re-run and set `agent:reviewed` when clean.
  If you need a full rebuild instead: `gh workflow run build.yml -R sooflee/opentap -f
  issue_number=N`.
- **Stuck/cancel**: `gh run list -R sooflee/opentap --status in_progress` then
  `gh run cancel <id> -R sooflee/opentap`; clear stale `agent:running`/`agent:queued` labels
  (`gh issue edit N -R sooflee/opentap --remove-label agent:running --remove-label agent:queued`).
- **"Workflows will not run until approved by a user with write permissions"** — PRs opened
  by `github-actions[bot]` (GITHUB_TOKEN) have their pull-request runs held as
  `action_required`. Click **Approve and run workflows** on the PR's Checks tab, or approve
  via API:
  ```sh
  gh run list -R sooflee/opentap --event pull_request --branch agent/issue-N --json databaseId,workflowName,conclusion \
    -q '.[] | select(.conclusion=="action_required") | .databaseId' \
    | xargs -I{} gh api --method POST repos/sooflee/opentap/actions/runs/{}/approve
  ```
  Permanent fix: add an `AGENT_PUSH_TOKEN` secret (see §4G) so agent PRs are authored with
  write access and those runs start automatically.
- **Runaway or budget alarm**: disable the offending workflow in the Actions tab (or cancel
  runs), lower `wip_limit`/`groom_wip_limit` in `docs/kb/concurrency.json`.

### F. Keep the queue & goals healthy

- **Rolling window / triage discipline**: aim for 2–5 specs in `spec:ready-for-review` and
  ≤ 4–5 approved specs waiting. Approve as you merge; don't bulk-approve the backlog.
  Raw ideas: answer **Yes — draft spec** or **Not now** (`idea:declined` + close) within a
  few days; don't leave them undecided. Weekly: prune stale/duplicate ideas, check
  `uv run python scripts/idea_signals.py --no-github` for untracked capability gaps, and
  keep `priority:*` / `depends_on` accurate.
- **Post-party feedback**: after a real party, run the **After a real party** ritual below
  (§4H). Debriefs are the highest-value source of real-user feedback for G8.
- **Dependencies / order**: if work should wait for another issue, add
  `{"from":"issue:A","to":"issue:B","rel":"depends_on"}` to `docs/kb/graph.json` (acyclic,
  validated by `make graph-check`). The Scheduler then holds A until B is closed.
- **Priorities**: `gh issue edit N -R sooflee/opentap --add-label priority:p0` (or `p1`).
  Scheduler order: p0 → p1 → default, by issue number, conflict/dependency gates first.
- **Plans change**: edit `docs/GOALS.md` (north star, phase, goals, non-goals) + matching
  `goal:*` nodes/edges in `graph.json`; run `make graph-check`; if direction shifts
  meaningfully add a decision record in `docs/kb/decisions/`.
- **Dry-run the planner** anytime:
  `GITHUB_REPOSITORY=sooflee/opentap python3 .github/scripts/scheduler.py --dry-run`.
  If many issues show `blocked:conflict`, the dry-run prints the exact overlapping files/PRs.
  Real overlaps clear as the blocking PR merges (Scheduler is triggered on PR close and by
  the `Nudge scheduler` step at the end of every build/groom run). `docs/kb/` edits never
  block each other; only hot paths / real source overlaps do. To force a re-plan immediately:
  `gh workflow run scheduler.yml -R sooflee/opentap`.
- **Config** (`docs/kb/concurrency.json`): `wip_limit` (8 builds), `groom_wip_limit` (3),
  `auto_groom_ideas` (true), `spec_review_buffer` (5), `serialize_paths` (hot files),
  `hot_path_groups` (coupled hot files e.g. package.json↔lock, App/main/routes↔App.css,
  pyproject↔uv.lock), `shared_overlap_paths` (docs/kb/). Hot paths conflict only with builds/
  open PRs touching the same hot path or group; Playwright browsers are cached in workflows;
  review/alignment default to OpenCode + `deepseek/deepseek-flash` (repo variables).

### G. Ops: secrets, agents, deploys, budgets

- **Secrets/variables** (`gh secret set … -R sooflee/opentap`, `gh variable set …`):
  - `DEEPSEEK_API_KEY` (current runner), optional `ANTHROPIC_API_KEY` /
    `CLAUDE_CODE_OAUTH_TOKEN`; vars `AGENT=deepseek|claude|opencode|codex`, `AGENT_MODEL`,
    and per-role overrides `AGENT_BUILD`, `AGENT_FIX`, `AGENT_REVIEW`, `AGENT_ALIGNMENT`,
    `AGENT_GROOM`, `AGENT_IDEAS`, `AGENT_UX` (with matching `AGENT_MODEL_<ROLE>`), e.g.
    `gh variable set AGENT_REVIEW -b opencode -R sooflee/opentap` +
    `AGENT_MODEL_REVIEW=deepseek/deepseek-flash`. One-off test:
    `gh workflow run review.yml -R sooflee/opentap -f pr_number=N -f agent=opencode`.
    Harnesses: `deepseek`/`claude` = Claude Code; `opencode` = OpenCode CLI (DeepSeek
    provider, model default `deepseek/deepseek-flash`); `codex` = Codex CLI on DeepSeek's
    OpenAI-compatible API (model default `deepseek-chat`).
  - `AGENT_PUSH_TOKEN` (optional recommended): a fine-grained PAT with **Contents R/W,
    Pull requests R/W, Issues R/W, Workflows R/W, Metadata read**. (**Workflows: Read and
    write** is required whenever a PR touches `.github/workflows/*` — e.g. #11 frontend test
    setup edits `ci.yml`; without it the push is rejected with "refusing to allow a Personal
    Access Token to create or update workflow".) When set, agent branches/PRs are pushed
    and opened as that identity (not `github-actions[bot]`), so pull-request workflows (CI,
    Review, Goal alignment) run automatically instead of waiting for approval.
    Create at https://github.com/settings/personal-access-tokens/new → set with
    `gh secret set AGENT_PUSH_TOKEN -R sooflee/opentap`.
  - `CLOUDFLARE_API_TOKEN` (Workers Scripts + Pages + D1 edit), `CLOUDFLARE_ACCOUNT_ID` —
    needed for approval-triggered/manual Actions deploys and scheduled D1 backups;
    `D1_BACKUP_PASSPHRASE` encrypts the daily D1 backup. Deploys are batched and human-approved
    (`deploy:approved` on the `deploy:ready` candidate issue, or manual `workflow_dispatch` of
    `Deploy`).
  - Worker secret `SESSION_SECRET`: `npx wrangler secret put SESSION_SECRET`.
- **Rotate any key that was ever pasted in chat/logs** at the provider, then update the GitHub
  secret: `gh secret set DEEPSEEK_API_KEY -R sooflee/opentap`.
- **Switch agent**: set repo variable `AGENT=claude` (+ secret); no workflow edits needed.
- **Deploy**: `make db-migrate-remote` then `make deploy` (Worker + Pages) locally, or approve
  the `deploy:ready` issue with `deploy:approved` / manually `workflow_dispatch` `Deploy`. After
  a local manual deploy, live smoke's baseline comes first from the latest successful Actions
  `Deploy` artifact (`deploy-release`); only if none exists does it fall back to `DEPLOYED_SHA`
  (`gh variable set DEPLOYED_SHA --body <sha> -R sooflee/opentap`). After an Actions deploy has
  recorded an artifact, use `workflow_dispatch` on `Deploy` to update it. Live URL
  https://homebar-8d5.pages.dev.
- **Budgets**: watch GitHub Actions minutes (private repo ~2,000/mo free) and DeepSeek spend.
  Levers: `wip_limit`, `groom_wip_limit`, scout/UX cron cadence, workflow disable.
- **Repo settings**: Actions allowed to create PRs must stay enabled; later enable branch
  protection with required checks + merge queue + auto-merge for `risk:low`.
- **Do not** hand-edit migrations already applied to D1, commit `.env`/`.dev.vars`, or paste
  secrets in issues/PRs/chat.

### H. After a real party (10 min)

- [ ] Copy `docs/debriefs/TEMPLATE.md` to `docs/debriefs/YYYY-MM-DD-<bar>.md` (e.g.
  `docs/debriefs/2026-12-21-demo-bar.md`).
- [ ] Fill it out right after the party: one bullet per observation, and put anything
  sensitive (guest names, order notes, tokens, contact details) under
  `## Private notes (never exported)` — never in the shared sections.
- [ ] Run the converter:
  `uv run python scripts/debrief_to_inbox.py docs/debriefs/YYYY-MM-DD-<bar>.md`
  (`--dry-run` previews, `--force` overwrites an existing note with the same source marker).
- [ ] Review the resulting `docs/inbox/YYYY-MM-DD-<bar>-debrief.md` note; the Idea Scout
  reads `docs/inbox/` on its next run and turns concrete items into triageable `idea`
  issues. See [`docs/kb/workflow/party-debrief.md`](docs/kb/workflow/party-debrief.md).

## 5. Cadence

| When | What (time) |
|---|---|
| **Daily** (10–15 min) | Agent Ops: clear **Backlog** calls; skim specs and approve 1–3; follow the **PM plan**; resolve **Needs you** (goal questions / failures); review & merge `risk:med/high` PRs (low-risk merges automatically); check **Throughput & run time** and any live-smoke/flake issues; confirm agents are running or the queue is intentionally idle |
| **Weekly** (20–30 min) | Review Goals/graph statuses + open issues; check Actions minutes & API spend; skim Scout/UX findings + dependabot/security/flake issues for quality; prune stale ideas (`idea:declined`); adjust priorities/dependencies; run `scripts/idea_signals.py` to catch untracked capability gaps; confirm KB matches reality |
| **After every real party** (10 min) | Copy and fill `docs/debriefs/TEMPLATE.md` as `docs/debriefs/YYYY-MM-DD-<bar>.md`, run `scripts/debrief_to_inbox.py`, review the `docs/inbox/` note (Idea Scout reads it); check funnel/order timings if analytics is live |
| **As needed** | Goal-change PRs (`GOALS.md` + graph), secret rotation, incident handling (§4E), capacity changes (`concurrency.json`), enabling auto-merge after branch protection |

## 6. Command cheat sheet

```sh
make dashboard                                   # Agent Ops at http://127.0.0.1:4310
gh issue view N -R sooflee/opentap --comments    # read drafted spec / discussion
gh issue edit N -R sooflee/opentap --add-label groom         # draft/regenerate spec
gh issue edit N -R sooflee/opentap --add-label spec:approved # approve spec (after reading!)
gh issue edit N -R sooflee/opentap --add-label priority:p0   # prioritize
gh issue edit N -R sooflee/opentap --remove-label agent:needs-human  # retry an issue
gh workflow run alignment.yml -R sooflee/opentap -f pr_number=N      # re-check goals
gh workflow run review.yml -R sooflee/opentap -f pr_number=N         # fresh review
gh workflow run build.yml -R sooflee/opentap -f issue_number=N       # manual rebuild
gh workflow run idea-scout.yml -R sooflee/opentap -f max_ideas=2     # run the Scout now
gh workflow run ux-sim.yml -R sooflee/opentap -f max_findings=2      # run UX personas now
gh pr merge N -R sooflee/opentap --squash --delete-branch            # merge a clean PR (med/high risk)
gh workflow run live-smoke.yml -R sooflee/opentap                    # smoke-test production now
bash scripts/seed_demo_d1.sh                                         # re-seed the production demo bar
npm --prefix frontend run test:live                                  # local run of live smoke
npm --prefix frontend run test:e2e:flake                             # e2e suite twice, no retries
gh workflow run merge-gate.yml -R sooflee/opentap -f pr_number=N     # re-check low-risk merge gate
gh workflow run conflict-repair.yml -R sooflee/opentap -f pr_number=N -f force=true # retry auto conflict repair
gh workflow run error-monitor.yml -R sooflee/opentap -f threshold=1 -f window_hours=24 # pull error digest
gh workflow run security-audit.yml -R sooflee/opentap -f max_findings=4 # run security audit agent now
GITHUB_REPOSITORY=sooflee/opentap python3 .github/scripts/scheduler.py --dry-run
uv run python scripts/idea_signals.py --no-github            # capability gaps + TODO/failure signals
make check && make graph-check && npm --prefix frontend run test:e2e # local verification
make deploy                                      # deploy Worker + Pages
```

## 7. Do / Don't

**Do:** read the spec before approving · approve a rolling window (2–4) in dependency order ·
answer goal questions on the PR and re-run alignment · keep `GOALS.md` + graph goal nodes
human-owned · rotate exposed keys · clear `agent:needs-human` only after fixing the cause ·
respect red checks and review/alignment labels.

**Don't:** bulk-approve un-groomed ideas and walk away · edit `GOALS.md` without updating
`graph.json` (and `make graph-check`) · merge `needs-goal-confirmation` / `needs-revision` /
red PRs · let agents invent goals · paste secrets in chat or issues · change
migrations already applied to D1 · tune WIP above what you can review/merge.

## 8. "Done for today" checklist

- [ ] Agent Ops Backlog: no item awaiting my yes/no that I meant to decide today (and no raw idea older than ~3 days)
- [ ] `Needs you`: empty (or each item intentionally waiting on someone/something)
- [ ] Every merged PR was clean (`agent:reviewed` + `goal:aligned`)
- [ ] 1–3 specs approved and building, or builds running/queue intentionally healthy
- [ ] No unexplained red runs, stale `agent:running`/`agent:grooming` labels, or runaway spend
- [ ] Goals/graph/KB still match what I actually want next; every G8 gap has a tracked issue
- [ ] After a real party: debrief filled and converted to a `docs/inbox/` note (`scripts/debrief_to_inbox.py`)
