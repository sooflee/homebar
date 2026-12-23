# Post-party debrief → inbox loop

**Status:** Current

After a real Homebar party, the host fills a short Markdown debrief and converts it into a
dated `docs/inbox/` note. The Idea Scout reads `docs/inbox/` on its next run, so real-party
friction flows into the idea → spec → issue loop (G8, G1).

## Pieces

| Piece | Path | Purpose |
|---|---|---|
| Template | `docs/debriefs/TEMPLATE.md` | Exact headings to fill: `## What worked`, `## What broke or slowed us down`, `## Guest & staff observations`, `## Follow-up ideas`, `## Private notes (never exported)` |
| Converter | `scripts/debrief_to_inbox.py` | Stdlib-only script that turns a filled debrief into `docs/inbox/<date>-<bar>-debrief.md` |
| Tests | `tests/test_debrief_to_inbox.py` | Bullet extraction, placeholder skipping, privacy stripping, dedupe marker, dry-run, invalid filename |
| Ritual | [`HUMAN.md`](../../../HUMAN.md) §4H | Human steps after every real party |

## Usage

```sh
cp docs/debriefs/TEMPLATE.md docs/debriefs/2026-12-21-demo-bar.md
# fill in the shared sections (bullets with `- ` or `* `)
uv run python scripts/debrief_to_inbox.py docs/debriefs/2026-12-21-demo-bar.md \
  [--inbox-dir docs/inbox] [--dry-run] [--force]
```

- The source filename must match `YYYY-MM-DD-<bar-slug>.md` (lowercase slug); otherwise the
  converter prints an error to stderr, writes nothing, and exits `2`.
- Only the four export sections are read (heading text matched case-insensitively). Empty
  sections, unknown sections, and placeholder bullets (`nothing to report`, `none`, `n/a`,
  `-`, `nothing`) are skipped. If no bullets remain, nothing is written and the script exits
  `0` with `Nothing to export: <stem>`.
- Output note: `docs/inbox/<stem>-debrief.md` with first line
  `<!-- debrief-source: <stem> -->`, a `# Party debrief — <date> — <bar-slug>` heading, and
  `Source: docs/debriefs/<stem>.md · source:party-debrief · goal: G8` so Idea Scout notes are
  attributed to the party debrief. Each non-empty section keeps its heading and cleaned
  `- ` bullets.

## Privacy rules

- `## Private notes (never exported)` is always ignored and never copied.
- Bullets in export sections starting with `Private:` or `[private]` are dropped.
- Email addresses in retained bullets are replaced with `[redacted-email]`.
- The template has no fields for guest names or order notes; instructions tell the host not
  to put guest names, order notes, tokens, or contact details in shared sections — describe
  the behavior instead.

## Dedupe marker

Before writing, the converter scans `*.md` in the inbox directory for the exact marker
`<!-- debrief-source: <stem> -->`. If present and `--force` is not set, it prints
`Skipped duplicate: <path>`, exits `0`, and leaves files unchanged. `--force` overwrites
`docs/inbox/<stem>-debrief.md`. `--dry-run` prints the rendered note to stdout without
reading or writing files (and ignores duplicates).

## Human ritual

See [`HUMAN.md`](../../../HUMAN.md) §4H: after every real party, copy the template to
`docs/debriefs/YYYY-MM-DD-<bar>.md`, fill it, run the converter, and review the resulting
`docs/inbox/` note. Idea Scout picks it up on its next run; nothing becomes an issue until
the human triages it (see `docs/kb/workflow/idea-scout.md`).

## In-app feedback digest

Guest and staff feedback submitted in the app (`POST /api/bars/{slug}/feedback`,
`POST /api/staff/feedback`) is readable by a maintainer or Scout through the bearer-protected
internal endpoint `GET /api/internal/feedback-digest` in `src/routes_internal.py`. It reuses
the existing `ERROR_MONITOR_TOKEN` secret (no new credential) and fails closed: `503` when the
token is unset, `401` for missing/wrong/non-ASCII bearer values (no `server_errors` row).
It is not linked from the SPA and uses no cookie/session auth.

Query parameters (invalid values return `422`):

- `window_hours` — int, default `168` (7 days), `1`–`720` (bounded inside the 90-day retention).
- `limit` — int, default `100`, `1`–`500`.
- `source` — optional `guest` or `staff`.
- `bar_slug` — optional public bar slug (`max_length=64`); unknown slugs return `200` with
  `items: []`.

Response `200` fields: `window_hours`, `since`, `generated_at`, `source`, `bar_slug`, `limit`,
`count`, and `items` newest-first (`created_at DESC, id DESC`). Each item has exactly six
allowlisted keys — `id`, `bar_slug`, `source`, `kind`, `message`, `created_at` — with messages
bounded to 500 characters. No tokens, IPs, headers, raw payloads, or logs of message contents
are exposed; the endpoint is read-only (no writes or pruning).

```sh
curl -H "Authorization: Bearer $ERROR_MONITOR_TOKEN" \
  "https://homebar-8d5.pages.dev/api/internal/feedback-digest?window_hours=168&limit=100"
```

Triage stays human: read the digest (optionally filtered by `source`/`bar_slug`), then write
relevant friction into a `docs/inbox/` note or a backlog issue like any other debrief finding.

## Out of scope

Creating GitHub issues directly from the converter (`gh` calls) is a follow-up; the converter
intentionally stays offline, deterministic, and dependency-free. Automatic export of the
feedback digest into `docs/inbox/` or scheduled fetching is also out of scope.
