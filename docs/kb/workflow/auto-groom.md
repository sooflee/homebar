# Auto-groom: approve → spec is created for you

**Status:** Current

Approving an issue (`spec:approved`) should not fail just because nobody remembered to add
`groom` first. The Scheduler now auto-grooms in two conservative situations.

## 1. Approved issue without a spec (urgent)

Candidate = open issue with `spec:approved`, no `<!-- homebar-agent:spec -->` comment yet, not
`agent:grooming`, not `agent:needs-human`.

- Scheduler dispatches **Groom spec** (`gh workflow run groom.yml -f issue_number=N`) up to
  `groom_wip_limit` at a time (default **2**, `docs/kb/concurrency.json`), and labels the
  issue **`agent:grooming`**.
- `groom.yml` drafts the spec, `post-spec.sh` posts/updates the spec comment,
  `spec:ready-for-review` is added, `agent:grooming`/`groom` are removed.
- Because `spec:approved` is **already on the issue**, once the spec exists the Scheduler's
  next run (triggered by `Groom spec` completing) builds it under the normal WIP/conflict
  rules. Approval-before-spec therefore means: auto-groom → auto-build (no separate spec
  review stop). If you want to review the spec before any build, add `groom` first, review,
  then `spec:approved` — or remove `spec:approved` after seeing the draft.
- If there are no groom slots free, the issue gets **`needs-spec`** ("waiting for groom
  capacity") and keeps its place; it is never dispatched to the builder without a spec
  (builder also has its own "Require groomed spec" guard in `build.yml`).
- If grooming fails, `groom.yml`'s failure handler removes `agent:grooming` and adds
  `agent:needs-human` (so the scheduler stops retrying until a human clears it).

## 2. Raw ideas (background, conservative buffer)

When `auto_groom_ideas` is true (default), the Scheduler may pre-groom raw `idea` issues
(no `spec:ready-for-review` / `spec:approved` / `agent:grooming` / `agent:needs-human` /
`agent:running` / `agent:queued`, no open agent PR) into specs — but only while fewer than
`spec_review_buffer` (default **3**) specs are awaiting human review
(`spec:ready-for-review` without `spec:approved`), and only up to the free groom slots.

This means new template ideas and Idea Scout issues get a drafted spec waiting for your
review: you just skim and add `spec:approved` (no need to add `groom`). It will never flood
you: the ready-for-review buffer is capped at 3.

## Config (`docs/kb/concurrency.json`)

| Key | Default | Meaning |
|---|---|---|
| `groom_wip_limit` | 2 | Max concurrent auto-grooms (`agent:grooming`) |
| `auto_groom_ideas` | true | Pre-groom raw `idea` issues while review buffer is low |
| `spec_review_buffer` | 3 | Max `spec:ready-for-review` (not yet approved) specs to fill before pausing idea pre-grooming |

Env overrides for experiments: `SCHEDULER_GROOM_WIP_LIMIT`.

## Triggers

`scheduler.yml` now also runs when a **Groom spec** run completes (alongside `Build spec`
completion, label events, PR close, 30-min cron, manual dispatch), so a finished spec or an
unblocked capacity slot is picked up immediately.

## Labels

| Label | Meaning |
|---|---|
| `agent:grooming` | Scheduler dispatched Groom spec; spec comment is being drafted (removed on completion/failure) |
| `needs-spec` | Approved issue waiting for a free groom slot (no spec yet) |
| `spec:ready-for-review` | Spec exists, waiting for a human to `spec:approved` (raw-idea auto-groom path) |

## Guardrails

- No build ever runs without a spec comment (scheduler check + `build.yml` guard).
- Max 2 concurrent grooms; max 3 specs awaiting human review from background idea grooming.
- Groom failures surface as `agent:needs-human` instead of silent retry loops.
- Auto-groom never touches `docs/GOALS.md` / goal nodes; specs still go through alignment
  review at PR time.
