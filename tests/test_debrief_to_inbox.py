"""Tests for scripts/debrief_to_inbox.py (post-party debrief -> docs/inbox note)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

CONVERTER = Path(__file__).resolve().parents[1] / "scripts" / "debrief_to_inbox.py"


def _load_converter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("debrief_to_inbox", CONVERTER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_debrief(directory: Path, name: str, text: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def test_parse_extracts_export_bullets_and_drops_empty_or_nothing_to_report_sections() -> None:
    mod = _load_converter()
    text = """# Party debrief — 2026-12-21 — demo-bar

## what WORKED

-  QR scan was instant
* Guests liked the menu

## What broke or slowed us down

- nothing to report

## Guest & staff observations

- N/A
- -

## Follow-up ideas

- Add a clearer empty-cart hint
- Nothing

## Funnel & timings

- ignored unknown section bullet

## Private notes (never exported)

- secret private note
"""
    sections = mod.parse_debrief(text)
    assert list(sections) == ["What worked", "Follow-up ideas"]
    assert sections["What worked"] == ["QR scan was instant", "Guests liked the menu"]
    assert sections["Follow-up ideas"] == ["Add a clearer empty-cart hint"]


def test_privacy_strips_private_section_private_bullets_and_redacts_emails() -> None:
    mod = _load_converter()
    text = """## What worked

- Host reached alice@example.com for setup
- Private: guest Bob called from 555-0100
- [PRIVATE] do not export this
- Normal observation

## Private notes (never exported)

- Guest name: Carol
"""
    sections = mod.parse_debrief(text)
    assert sections == {
        "What worked": ["Host reached [redacted-email] for setup", "Normal observation"]
    }


def test_convert_writes_dated_inbox_note_with_dedupe_marker(tmp_path: Path) -> None:
    mod = _load_converter()
    source = _write_debrief(
        tmp_path / "debriefs",
        "2026-12-21-demo-bar.md",
        """## What worked

- QR code worked

## Follow-up ideas

- Bigger drink cards
""",
    )
    inbox = tmp_path / "inbox"
    note = mod.convert(source, inbox)
    output = inbox / "2026-12-21-demo-bar-debrief.md"
    assert note is not None
    assert output.read_text(encoding="utf-8") == note
    lines = note.splitlines()
    assert lines[0] == "<!-- debrief-source: 2026-12-21-demo-bar -->"
    assert "# Party debrief — 2026-12-21 — demo-bar" in lines
    assert (
        "Source: docs/debriefs/2026-12-21-demo-bar.md · source:party-debrief · goal: G8"
        in lines
    )
    assert "## What worked" in lines
    assert "- QR code worked" in lines
    assert "## Follow-up ideas" in lines
    assert "- Bigger drink cards" in lines


def test_convert_dedupes_by_marker_and_force_overwrites(
    tmp_path: Path, capsys
) -> None:
    mod = _load_converter()
    source = _write_debrief(
        tmp_path / "debriefs",
        "2026-12-21-demo-bar.md",
        "## What worked\n\n- First take\n",
    )
    inbox = tmp_path / "inbox"
    assert mod.main([str(source), "--inbox-dir", str(inbox)]) == 0
    output = inbox / "2026-12-21-demo-bar-debrief.md"
    original = output.read_text(encoding="utf-8")

    source.write_text("## What worked\n\n- Updated take\n", encoding="utf-8")
    capsys.readouterr()
    assert mod.main([str(source), "--inbox-dir", str(inbox)]) == 0
    assert "Skipped duplicate:" in capsys.readouterr().out
    assert output.read_text(encoding="utf-8") == original

    assert mod.main([str(source), "--inbox-dir", str(inbox), "--force"]) == 0
    updated = output.read_text(encoding="utf-8")
    assert "Updated take" in updated
    assert "First take" not in updated

    # Dedupe scans all inbox notes for the exact marker, not just the target name.
    output.unlink()
    other = inbox / "renamed-note.md"
    other.write_text(original, encoding="utf-8")
    other_source = "## What worked\n\n- Another take\n"
    source.write_text(other_source, encoding="utf-8")
    capsys.readouterr()
    assert mod.main([str(source), "--inbox-dir", str(inbox)]) == 0
    assert f"Skipped duplicate: {other}" in capsys.readouterr().out


def test_empty_debrief_writes_nothing_and_exits_zero(tmp_path: Path, capsys) -> None:
    mod = _load_converter()
    source = _write_debrief(
        tmp_path / "debriefs",
        "2026-12-21-demo-bar.md",
        """## What worked

- nothing to report

## What broke or slowed us down

## Private notes (never exported)

- Private: hidden
""",
    )
    inbox = tmp_path / "inbox"
    assert mod.main([str(source), "--inbox-dir", str(inbox)]) == 0
    assert "Nothing to export: 2026-12-21-demo-bar" in capsys.readouterr().out
    assert not inbox.exists()


def test_invalid_filename_returns_exit_code_2(tmp_path: Path, capsys) -> None:
    mod = _load_converter()
    source = _write_debrief(tmp_path, "debrief.md", "## What worked\n\n- Something\n")
    inbox = tmp_path / "inbox"
    assert mod.main([str(source), "--inbox-dir", str(inbox)]) == 2
    assert capsys.readouterr().err.strip()
    assert not inbox.exists()


def test_dry_run_prints_note_without_writing(tmp_path: Path, capsys) -> None:
    mod = _load_converter()
    source = _write_debrief(
        tmp_path / "debriefs",
        "2026-12-21-demo-bar.md",
        "## What worked\n\n- Dry run check\n",
    )
    inbox = tmp_path / "inbox"
    # Even with an existing marker, dry-run still renders and touches nothing.
    inbox.mkdir()
    existing = inbox / "existing.md"
    existing.write_text("<!-- debrief-source: 2026-12-21-demo-bar -->\nold\n", encoding="utf-8")

    assert mod.main([str(source), "--inbox-dir", str(inbox), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "<!-- debrief-source: 2026-12-21-demo-bar -->" in out
    assert "- Dry run check" in out
    assert not (inbox / "2026-12-21-demo-bar-debrief.md").exists()
    assert existing.read_text(encoding="utf-8") == (
        "<!-- debrief-source: 2026-12-21-demo-bar -->\nold\n"
    )
