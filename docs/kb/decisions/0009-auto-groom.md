# 0009 — Auto-groom: scheduler dispatches Groom spec for approved issues without one

**Status:** Accepted (2026-12-21)

## Context

The owner bulk-approved all 11 open ideas with `spec:approved` while none had been groomed.
Before the first guard the Scheduler dispatched #1 with no spec; the build agent had no
contract, produced nothing, and failed at "Open pull request"; a queued duplicate run had to
be cancelled. A `needs-spec` guard was added (skip + label) and the owner then asked for
"autogroom to create spec": approval should automatically produce the spec rather than
require a manual `groom` label first.

## Decision

1. **Approved-without-spec auto-groom:** the Scheduler dispatches `groom.yml` for candidates
   with `spec:approved` and no `<!-- homebar-agent:spec -->` comment, up to
   `groom_wip_limit` (2) concurrent grooms, marking the issue `agent:grooming`. When the
   Groom run finishes, `post-spec.sh` posts the spec, adds `spec:ready-for-review`, and
   removes `agent:grooming`; because `spec:approved` is already present, the Scheduler (now
   also triggered by `Groom spec` completion via `workflow_run`) proceeds to build under the
   normal WIP/conflict/hot-path rules.
   - Trade-off accepted: approval before the spec exists means no separate human spec-review
     stop (auto-groom → auto-build). To keep a spec-review gate, humans add `groom` first and
     review before `spec:approved`; removing `spec:approved` after the draft also stops the
     build.
2. **Raw idea pre-grooming:** when `auto_groom_ideas` is true, the Scheduler also dispatches
   Groom spec for raw `idea` issues, but only while fewer than `spec_review_buffer` (3) specs
   are waiting in `spec:ready-for-review` (not yet approved) and groom slots are free. Those
   specs wait for human `spec:approved`; they are not auto-approved.
3. **Config** in `docs/kb/concurrency.json`: `groom_wip_limit: 2`, `auto_groom_ideas: true`,
   `spec_review_buffer: 3`; optional `SCHEDULER_GROOM_WIP_LIMIT` env override.
4. **Guards:** Scheduler still never dispatches a build without a spec; `build.yml` has a
   "Require groomed spec" step; `groom.yml` removes `agent:grooming` on failure and adds
   `agent:needs-human`; `needs-spec` now means "approved, waiting for a groom slot".
5. **Observability:** the dashboard shows a `grooming…` chip on issues in `agent:grooming`;
   `scheduler.py` summary prints `auto_groomed`, `idea_groomed`, `grooming`, `missing_spec`.

## Alternatives considered

- Removing `spec:approved` after auto-groom to force re-approval — safer gate but the owner
  explicitly asked for approve → spec; keeping `groom` as the pre-review path covers that.
- Auto-approving raw ideas — rejected: keeps the human approval gate for background-groomed
  specs.
- Grooming everything unbounded — rejected: two grooms at a time, three specs max waiting for
  review.

## Consequences

- Human approval of an un-specced issue produces a spec and a build automatically; the spec
  is visible on the issue before/while the build runs and alignment/review gates still apply.
- Extra groom runs cost tokens when many issues are approved at once (bounded by 2 at a
  time); failed grooms surface as `agent:needs-human` instead of looping.
- `Groom spec` completions now trigger the Scheduler, slightly increasing scheduler runs.
