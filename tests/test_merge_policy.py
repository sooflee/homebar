"""Tests for risk-tier merge policy (risk:low / small safe risk:med / protected paths)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "merge_policy.py"
GATE = ROOT / ".github" / "scripts" / "merge-gate.sh"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("merge_policy", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_risk_low_allows_auto_merge_only_for_small_safe_changes() -> None:
    mp = _load()
    mode, _ = mp.evaluate({"risk:low", "goal:aligned"}, ["frontend/src/money.ts"], 120, 30)
    assert mode == "low"
    # Agent-declared risk:low cannot bypass protected paths or size limits (#171).
    for path in ("src/auth.py", "migrations/202612231200_x.sql", ".github/workflows/ci.yml"):
        mode, why = mp.evaluate({"risk:low"}, ["frontend/src/money.ts", path], 10, 5)
        assert mode is None and "protected path" in why
    mode, why = mp.evaluate({"risk:low"}, ["frontend/src/money.ts"], 301, 0)
    assert mode is None and "301" in why


def test_small_safe_risk_med_allows_auto_merge() -> None:
    mp = _load()
    mode, reason = mp.evaluate(
        {"risk:med", "goal:aligned"},
        ["frontend/src/pages/AdminOrdersPage.tsx", "frontend/e2e/admin-orders.spec.ts"],
        200,
        100,
    )
    assert mode == "med"
    assert "under budget" in reason
    # boundary exactly 300 is allowed; 301 requires a human
    assert mp.evaluate({"risk:med"}, ["frontend/src/money.ts"], 300, 0)[0] == "med"
    mode, why = mp.evaluate({"risk:med"}, ["frontend/src/money.ts"], 300, 1)
    assert mode is None and "301" in why


def test_risk_med_protected_paths_and_high_stay_human() -> None:
    mp = _load()
    for path in (
        ".github/workflows/ci.yml",
        ".github/scripts/merge-gate.sh",
        "migrations/202612231200_x.sql",
        "src/auth.py",
        "src/routes_auth.py",
        "src/db.py",
        "wrangler.jsonc",
        "docs/GOALS.md",
        "frontend/package.json",
        "pyproject.toml",
        "scripts/deploy_gate.py",
    ):
        mode, why = mp.evaluate({"risk:med"}, ["frontend/src/money.ts", path], 10, 5)
        assert mode is None, f"{path} must stay human-merged"
        assert "protected path" in why
    mode, why = mp.evaluate({"risk:high"}, ["frontend/src/money.ts"], 10, 5)
    assert mode is None and "human" in why
    mode, why = mp.evaluate({"goal:aligned"}, ["frontend/src/money.ts"], 10, 5)
    assert mode is None and "missing risk" in why
    mode, why = mp.evaluate({"risk:low", "risk:med"}, ["frontend/src/money.ts"], 10, 5)
    assert mode is None and "ambiguous" in why


def test_dependabot_requires_risk_low_and_respects_protected_and_size() -> None:
    mp = _load()
    # Real dependency manifests/lockfiles are protected, so grouped bumps stay human (#170).
    lock = mp.evaluate(
        {"risk:low"}, ["frontend/package-lock.json"], 50, 50, dependabot=True
    )
    assert lock[0] is None and "protected path" in lock[1]
    med = mp.evaluate({"risk:med"}, ["frontend/package-lock.json"], 50, 50, dependabot=True)
    assert med[0] is None
    protected = mp.evaluate(
        {"risk:low"}, [".github/workflows/ci.yml"], 10, 5, dependabot=True
    )
    assert protected[0] is None and "protected path" in protected[1]
    large = mp.evaluate({"risk:low"}, ["frontend/src/x.ts"], 5000, 5000, dependabot=True)
    assert large[0] is None and "budget" in large[1]


def test_effective_risk_escalates_protected_paths_and_large_low_diffs() -> None:
    mp = _load()
    assert mp.effective_risk("low", ["frontend/src/money.ts"], 100, 50) == "low"
    assert mp.effective_risk("low", ["src/auth.py"], 1, 1) == "high"
    assert mp.effective_risk("med", [".github/workflows/ci.yml"], 1, 1) == "high"
    assert mp.effective_risk("low", ["frontend/src/money.ts"], 200, 101) == "med"
    assert mp.effective_risk("high", ["frontend/src/money.ts"], 1, 1) == "high"
    assert mp.effective_risk("bogus", ["frontend/src/money.ts"], 1, 1) == "med"


def test_security_boundary_paths_are_protected() -> None:
    mp = _load()
    paths = (
        "src/routes_public.py",
        "src/routes_staff.py",
        "src/routes_admin.py",
        "src/routes_internal.py",
        "src/error_logging.py",
        "src/error_store.py",
        "src/menu.py",
        "functions/_lib/security-headers.js",
        "functions/[[path]].js",
        "functions/api/[[path]].js",
        "frontend/public/_headers",
    )
    for path in paths:
        assert mp.is_protected_path(path), f"{path} must be protected"
        for labels in ({"risk:low"}, {"risk:med"}):
            mode, why = mp.evaluate(labels, [path], 10, 5)
            assert mode is None, f"{path} must require a human merge"
            assert "protected path" in why
        assert mp.evaluate({"risk:low"}, [path], 10, 5, dependabot=True)[0] is None
        assert mp.effective_risk("low", [path], 10, 5) == "high"
        assert mp.effective_risk("med", [path], 10, 5) == "high"


def test_merge_gate_retries_when_base_branch_moves() -> None:
    text = GATE.read_text(encoding="utf-8")
    assert "for attempt in 1 2 3; do" in text
    assert "merge attempt $attempt failed" in text
    assert "could not merge PR #$PR_NUMBER after 3 attempts" in text


def test_merge_gate_requires_web_kit_e2e_check() -> None:
    gate = GATE.read_text(encoding="utf-8")
    assert 'REQUIRED_CHECKS="${REQUIRED_CHECKS:-api web e2e e2e-webkit review alignment}"' in gate
    assert 'REQUIRED_CHECKS="api web e2e e2e-webkit"' in gate
    workflow = (ROOT / ".github" / "workflows" / "merge-gate.yml").read_text(encoding="utf-8")
    assert 'REQUIRED_CHECKS: "api web e2e e2e-webkit review alignment"' in workflow


def test_merge_gate_and_open_pr_use_merge_policy() -> None:
    text = GATE.read_text(encoding="utf-8")
    assert "../../scripts/merge_policy.py" in text
    assert "--additions" in text and "--deletions" in text and "--files-file" in text
    assert "additions,deletions,files" in text
    assert "risk:med goal:aligned agent:reviewed" in text
    open_pr = (ROOT / ".github" / "scripts" / "open-pr.sh").read_text(encoding="utf-8")
    assert "--effective-risk --declared-risk" in open_pr
    assert 'git diff --name-only "origin/${BASE_BRANCH}...HEAD"' in open_pr


def _run_merge_gate_check(tmp_path: Path, rows: list[tuple[str, str, str]]) -> str:
    text = GATE.read_text(encoding="utf-8")
    snippet = text.split("<<'PYCHECK'\n", 1)[1].split("\nPYCHECK", 1)[0]
    checks = tmp_path / "checks.tsv"
    checks.write_text(
        "\n".join(f"{name}\t{status}\t{conclusion}" for name, status, conclusion in rows),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-c", snippet, "api", str(checks)],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def test_merge_gate_ignores_draft_skipped_duplicate_check_runs(tmp_path: Path) -> None:
    rows = [
        ("api", "completed", "skipped"),
        ("api", "completed", "success"),
        ("api", "completed", "success"),
    ]
    assert _run_merge_gate_check(tmp_path, rows) == "success"
    assert _run_merge_gate_check(tmp_path, [("api", "completed", "skipped")]) == "skipped"
    assert _run_merge_gate_check(
        tmp_path, [("api", "completed", "skipped"), ("api", "completed", "failure")]
    ) == "completed/failure"
