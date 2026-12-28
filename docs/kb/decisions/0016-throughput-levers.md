# 0016 — Throughput levers: per-hot-path conflicts, WIP 5, caching, lighter review/alignment, daily Scout/UX

**Status:** Accepted (2026-12-21; `wip_limit` raised 5 → 8 on 2026-12-28)

## Context

Measured in Agent Ops: 14 PRs merged, avg PR→merge 1.4h, 60 workflow runs / 70% success /
128m Actions time; Build spec averaged ~11 min, Review ~3.2 min. Bottlenecks: WIP 3, overly
broad hot-path locking (any active build blocked any candidate touching any hot path, e.g.
`#42` on `ci.yml` and `#43` on `main.tsx` while unrelated builds ran), 6 approved issues
blocked by 2 open PRs touching hotspot files (`GuestMenu.tsx`, `AdminPage.tsx`), no browser
cache, heavy models for light JSON roles, and conservative scanner cadence.

## Decision (levers 2, 3, 4, 6)

1. **Conflict rule (lever 2):**
   - `scheduler.py` conflict check now treats **coupled hot-path groups**
     (`hot_path_groups`: pyproject↔uv.lock, package.json↔package-lock.json,
     App/App.css/routes/main, main/deps/worker) as one lock, and removes the global
     "any hot path waits for any active build" rule. A candidate conflicts only when an open
     PR or in-flight/planned build touches the same hot path or a group mate. `shared_overlap_paths`
     (`docs/kb/`) stays exempt unless hot. No more stop-after-hot-dispatch exclusivity.
   - Hotspot refactors (splitting GuestMenu/AdminPage/seed helpers) remain follow-up work;
     the scheduler now dispatches independent hot-path specs immediately.
2. **Concurrency (lever 3):** `docs/kb/concurrency.json`: `wip_limit` 3 → **5**,
   `groom_wip_limit` 2 → **3**, `spec_review_buffer` 3 → **5**.
3. **Speed/minutes (lever 4):**
   - **Playwright browser cache** (`~/.cache/ms-playwright`) via `actions/cache@v4` keyed by
     `frontend/package-lock.json` added to build, fix, UX sim, flake check, live smoke, CI e2e
     workflows.
   - **Lighter review/alignment models:** repo vars `AGENT_REVIEW=opencode`,
     `AGENT_MODEL_REVIEW=deepseek/deepseek-flash`; `AGENT_ALIGNMENT=opencode`,
     `AGENT_MODEL_ALIGNMENT=deepseek/deepseek-flash`; `build.yml` inline review rounds and
     alignment use the same role vars (implement/revision and fix stay on the strong model).
   - **Merge gate event filter:** PR label/unlabel events only trigger the gate for relevant
     labels (`risk:low`, `goal:aligned`, `agent:reviewed`, `needs-*`, `automerge`) to cut
     redundant runs.
4. **Input pipe (lever 6):** Idea Scout runs **daily 13:00 UTC** (was Mon/Wed/Fri) with default
   `max_ideas` 4 (was 3); UX simulation runs **daily 15:00 UTC** (was Tue/Thu/Sat) with
   default `max_findings` 4. Prompt/script defaults updated (zero ideas/findings still fine).
   G8 inbox focus note stays in `docs/inbox/`.

## Consequences

- Expected capacity: WIP 5 at ~8–11 min/build ≈ 27–35 build attempts/day (~20+ merged at
  70–80% success) before accounting for human merges of `risk:med/high`.
- Actions minutes rise with WIP; the 2,000 min/month GitHub Free private cap will bind
  quickly (GitHub Pro or a self-hosted runner on a free always-on VM is the next infra lever).
- Per-hot-path locking means two specs can edit different hot files in parallel; coupled
  files still serialize (package.json/lock; App/main/routes/App.css; main/deps/worker).
- Lighter flash model may occasionally produce more review rework; watch Agent Ops success
  rate and revert that role's model variable if needed.
- More daily scout/UX runs consume modest DeepSeek tokens; findings are deduped and capped.
