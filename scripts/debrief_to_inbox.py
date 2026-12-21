"""Convert a filled post-party debrief into a dated docs/inbox/ note for the Idea Scout.

Usage:
    uv run python scripts/debrief_to_inbox.py docs/debriefs/2026-12-21-demo-bar.md \
        [--inbox-dir docs/inbox] [--dry-run] [--force]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

EXPORT_HEADINGS = (
    "What worked",
    "What broke or slowed us down",
    "Guest & staff observations",
    "Follow-up ideas",
)
PRIVATE_HEADING = "Private notes (never exported)"
HEADINGS_BY_KEY = {h.casefold(): h for h in EXPORT_HEADINGS}
PRIVATE_KEY = PRIVATE_HEADING.casefold()
FILENAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-([a-z0-9][a-z0-9-]*)\.md$")
HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PLACEHOLDERS = {"nothing to report", "none", "n/a", "-", "nothing"}
PRIVATE_PREFIXES = ("private:", "[private]")


def _split_stem(filename: str) -> tuple[str, str, str] | None:
    match = FILENAME_RE.match(filename)
    if not match:
        return None
    return filename[: -len(".md")], match.group(1), match.group(2)


def _clean_bullet(text: str) -> str | None:
    text = text.strip()
    if not text or text.casefold() in PLACEHOLDERS:
        return None
    if text.casefold().startswith(PRIVATE_PREFIXES):
        return None
    return EMAIL_RE.sub("[redacted-email]", text)


def parse_debrief(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        heading_match = HEADING_RE.match(line.strip())
        if heading_match:
            raw = heading_match.group(1).strip()
            key = raw.casefold()
            if key == PRIVATE_KEY:
                current = None
            elif key in HEADINGS_BY_KEY:
                current = HEADINGS_BY_KEY[key]
                sections.setdefault(current, [])
            else:
                current = None
            continue
        if current is None:
            continue
        if not (line.startswith("- ") or line.startswith("* ")):
            continue
        cleaned = _clean_bullet(line[2:])
        if cleaned is not None:
            sections[current].append(cleaned)
    return {heading: bullets for heading, bullets in sections.items() if bullets}


def render_note(stem: str, sections: dict[str, list[str]]) -> str:
    parts = _split_stem(f"{stem}.md")
    if parts is None:
        raise ValueError(f"Invalid debrief filename: {stem}.md")
    _, date, bar_slug = parts
    lines = [
        f"<!-- debrief-source: {stem} -->",
        "",
        f"# Party debrief — {date} — {bar_slug}",
        "",
        f"Source: docs/debriefs/{stem}.md · source:party-debrief · goal: G8",
    ]
    for heading, bullets in sections.items():
        lines.extend(["", f"## {heading}", ""])
        lines.extend(f"- {bullet}" for bullet in bullets)
    return "\n".join(lines) + "\n"


def convert(
    source: Path, inbox_dir: Path, *, force: bool = False, dry_run: bool = False
) -> str | None:
    parts = _split_stem(source.name)
    if parts is None:
        raise ValueError(
            f"Invalid debrief filename: {source.name!r} "
            "(expected YYYY-MM-DD-<bar-slug>.md)"
        )
    stem, _, _ = parts
    sections = parse_debrief(source.read_text(encoding="utf-8"))
    if not sections:
        print(f"Nothing to export: {stem}")
        return None

    note = render_note(stem, sections)
    if dry_run:
        return note

    marker = f"<!-- debrief-source: {stem} -->"
    if inbox_dir.is_dir():
        for existing in sorted(inbox_dir.glob("*.md")):
            if marker in existing.read_text(encoding="utf-8"):
                if not force:
                    print(f"Skipped duplicate: {existing}")
                    return None
                break

    inbox_dir.mkdir(parents=True, exist_ok=True)
    destination = inbox_dir / f"{stem}-debrief.md"
    destination.write_text(note, encoding="utf-8")
    return note


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert a post-party debrief into a dated docs/inbox/ note."
    )
    parser.add_argument("source", type=Path, help="docs/debriefs/YYYY-MM-DD-<bar>.md")
    parser.add_argument("--inbox-dir", type=Path, default=Path("docs/inbox"))
    parser.add_argument("--dry-run", action="store_true", help="Print the note, write nothing")
    parser.add_argument("--force", action="store_true", help="Overwrite an existing note")
    args = parser.parse_args(argv)

    try:
        note = convert(
            args.source,
            args.inbox_dir,
            force=args.force,
            dry_run=args.dry_run,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.dry_run and note is not None:
        sys.stdout.write(note)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
