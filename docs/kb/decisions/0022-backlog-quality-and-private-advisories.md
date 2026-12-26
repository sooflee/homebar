# 0022 — Backlog capacity/quality guard + private security advisories

**Status:** Accepted (2026-12-26)

## Context

Backlog generators (Idea Scout, UX/user simulation, production audit, security audit) filed
findings independently with hand-rolled validation and no shared cap. As more generators ran,
they could flood the human-review queue, emit thin evidence, or file exploitable security
findings as public issues. The daily ops digest also lacked visibility into backlog pressure,
generator health, and which sources produced actionable work.

## Decision

1. **Shared capacity/quality guard** (`.github/scripts/backlog_quality.py`,
   `docs/kb/concurrency.json` `backlog_max_pending: 15`, env `BACKLOG_MAX_PENDING`):
   pending human-review issues (`idea` or `spec:ready-for-review`, excluding `spec:approved`
   and `idea:declined`) cap generator output. Generators log the backlog snapshot and stop
   filing once the cap is reached; the ops digest alerts at cap.
2. **Evidence gates**: generated findings require evidence, goal ids, dedupe check, and
   confidence; UX/prod findings also require route, viewport, and reproduction steps;
   security findings require confidence and a disclosure classification.
3. **Private security findings**: the security audit prompt classifies each finding as
   `disclosure: private` (exploitable/sensitive; default) or `public` (non-exploitable
   hardening). Private findings are filed as draft repository security advisories via
   `POST /repos/{owner}/{repo}/security-advisories` with details withheld from public logs
   and summaries; public findings remain `idea` + `security` + `source:security-audit`
   issues subject to the backlog cap. The security-audit workflow grants
   `security-events: write` for advisory filing.
4. **Richer ops digest**: daily digest includes backlog pending/cap/oldest age, generator
   yield by `source:*` (total/open/approved/closed-after-approval/declined), generator
   health (last conclusion + 7d failures/runs), and top failing workflows (7d), alongside
   existing run/rate/budget/stale-work metrics.

## Consequences

- Human triage stays bounded; generators pause rather than flooding when the review queue
  reaches 15 pending ideas/specs.
- Exploitable security findings never appear in public issues or public workflow logs;
  public hardening work remains visible in the backlog.
- The digest tracks whether generators produce approved/merged work and flags unhealthy
  generators early.
