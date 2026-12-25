"""Regression tests for failure-issue label self-healing in workflows (issue #130).

Reads workflow files as text (stdlib only, no PyYAML) and checks that each failure step
creates its source label before using it in ``gh issue list``/``gh issue create`` and that
both workflows support a manual ``force_failure`` dispatch guard.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

CASES = [
    ("live-smoke.yml", "source:live-smoke"),
    ("flake-check.yml", "source:flake-check"),
]


def _label_create_pos(text: str, label: str) -> int:
    pattern = rf"gh\s+label\s+create\s+{re.escape(label)}\b[^\n]*--force[^\n]*\|\|\s*true"
    match = re.search(pattern, text)
    assert match, f"missing idempotent 'gh label create {label} ... --force ... || true'"
    return match.start()


def _first_label_use_pos(text: str, label: str) -> int:
    positions = [
        m.start()
        for m in re.finditer(r"gh\s+issue\s+(?:list|create)\b[^\n]*", text)
        if label in m.group(0)
    ]
    assert positions, f"no gh issue list/create using {label}"
    return min(positions)


def test_live_smoke_ensures_source_label_before_dedupe() -> None:
    text = (WORKFLOWS / "live-smoke.yml").read_text(encoding="utf-8")
    assert _label_create_pos(text, "source:live-smoke") < _first_label_use_pos(
        text, "source:live-smoke"
    )


def test_flake_check_ensures_source_label_before_dedupe() -> None:
    text = (WORKFLOWS / "flake-check.yml").read_text(encoding="utf-8")
    assert _label_create_pos(text, "source:flake-check") < _first_label_use_pos(
        text, "source:flake-check"
    )


def test_security_scan_ensures_source_label_before_dedupe() -> None:
    text = (WORKFLOWS / "security.yml").read_text(encoding="utf-8")
    assert _label_create_pos(text, "source:security") < _first_label_use_pos(
        text, "source:security"
    )


def test_flake_check_runs_e2e_and_unit_suites_twice() -> None:
    import json

    text = (WORKFLOWS / "flake-check.yml").read_text(encoding="utf-8")
    assert "npm run test:e2e:flake" in text
    assert "npm run test:flake" in text
    package = json.loads(
        (ROOT / "frontend" / "package.json").read_text(encoding="utf-8")
    )
    script = package["scripts"]["test:flake"]
    assert "vitest run" in script and "--repeats 2" in script


def test_workflows_support_forced_failure_dispatch() -> None:
    for filename, _label in CASES:
        text = (WORKFLOWS / filename).read_text(encoding="utf-8")
        assert re.search(
            r"^\s*workflow_dispatch:\s*\n\s*inputs:\s*\n\s*force_failure:",
            text,
            re.MULTILINE,
        ), f"{filename}: missing workflow_dispatch force_failure input"
        assert re.search(
            r"force_failure:[\s\S]{0,400}?type:\s*boolean", text
        ), f"{filename}: force_failure input must be a boolean"
        assert re.search(
            r"force_failure:[\s\S]{0,400}?default:\s*false", text
        ), f"{filename}: force_failure input must default to false"
        assert "FORCE_FAILURE" in text, f"{filename}: missing FORCE_FAILURE guard env/check"
        assert re.search(
            r"FORCE_FAILURE:\s*\$\{\{\s*inputs\.force_failure\s*\|\|\s*'false'\s*\}\}",
            text,
        ), f"{filename}: FORCE_FAILURE must be wired to inputs.force_failure with default 'false'"
        assert re.search(
            r'\[ "\$FORCE_FAILURE" = "true" \][\s\S]{0,300}?exit 1',
            text,
        ), f"{filename}: FORCE_FAILURE guard must exit 1"
