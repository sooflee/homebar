"""Tests for scripts/idea_signals.py (deterministic signals for the Idea Scout)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "idea_signals.py"


def _load_signals() -> ModuleType:
    spec = importlib.util.spec_from_file_location("idea_signals", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_extract_out_of_scope_reads_bullets_and_stops_at_next_section() -> None:
    signals = _load_signals()
    text = "\n".join(
        [
            "# Spec: example",
            "",
            "Out of scope:",
            "- Auto-filing deduped issues from error records",
            "- Capturing stack traces",
            "  or source maps",
            "- Analytics dashboards",
            "",
            "## Open questions / assumptions",
            "- This is not an out-of-scope item",
        ]
    )
    assert signals.extract_out_of_scope(text) == [
        "Auto-filing deduped issues from error records",
        "Capturing stack traces or source maps",
        "Analytics dashboards",
    ]
    assert signals.extract_out_of_scope("**Out of scope:**\n- One item") == ["One item"]
    assert signals.extract_out_of_scope("No section here") == []


def test_capability_gaps_flags_untracked_and_closed_only() -> None:
    signals = _load_signals()
    graph = {
        "nodes": [
            {"id": "cap:untracked", "type": "capability", "status": "backlog", "label": "U"},
            {
                "id": "cap:closed-only",
                "type": "capability",
                "status": "in_progress",
                "label": "C",
            },
            {"id": "cap:open-tracked", "type": "capability", "status": "in_progress"},
            {"id": "cap:shipped", "type": "capability", "status": "done"},
            {"id": "issue:1", "type": "issue", "status": "done"},
            {"id": "issue:2", "type": "issue", "status": "backlog"},
        ],
        "edges": [
            {"from": "cap:closed-only", "to": "issue:1", "rel": "tracked_by"},
            {"from": "cap:open-tracked", "to": "issue:2", "rel": "tracked_by"},
        ],
    }
    gaps = signals.capability_gaps(graph)
    assert {gap["id"] for gap in gaps} == {"cap:untracked", "cap:closed-only"}
    by_id = {gap["id"]: gap for gap in gaps}
    assert by_id["cap:untracked"]["tracked"] == []
    assert by_id["cap:closed-only"]["tracked"] == ["issue:1 (done)"]


def test_render_markdown_includes_gap_ledger_and_offline_notes(tmp_path: Path) -> None:
    signals = _load_signals()
    (tmp_path / "docs" / "kb").mkdir(parents=True)
    (tmp_path / "docs" / "kb" / "graph.json").write_text(
        json.dumps(
            {
                "nodes": [
                    {
                        "id": "cap:analytics-funnel",
                        "type": "capability",
                        "status": "backlog",
                        "label": "Privacy-friendly analytics",
                    }
                ],
                "edges": [],
            }
        ),
        encoding="utf-8",
    )
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("x = 1\n# TODO: wire funnel events\n", encoding="utf-8")
    report = signals.render_markdown(tmp_path, "sooflee/homebar", use_github=False)
    assert "### Goal / capability gap audit" in report
    assert "cap:analytics-funnel" in report
    assert "Privacy-friendly analytics" in report
    assert "`src/app.py:2: # TODO: wire funnel events`" in report
    assert "No out-of-scope bullets found" in report
    assert "No recent failed runs" in report
