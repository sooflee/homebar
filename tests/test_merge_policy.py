"""Tests for risk-tier merge policy (risk:low / small safe risk:med / protected paths)."""

from __future__ import annotations

import importlib.util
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


def test_risk_low_allows_auto_merge() -> None:
    mp = _load()
    mode, _ = mp.evaluate({"risk:low", "goal:aligned"}, ["src/menu.py"], 120, 30)
    assert mode == "low"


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
    assert mp.evaluate({"risk:med"}, ["src/menu.py"], 300, 0)[0] == "med"
    mode, why = mp.evaluate({"risk:med"}, ["src/menu.py"], 300, 1)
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
        mode, why = mp.evaluate({"risk:med"}, ["src/menu.py", path], 10, 5)
        assert mode is None, f"{path} must stay human-merged"
        assert "protected path" in why
    mode, why = mp.evaluate({"risk:high"}, ["src/menu.py"], 10, 5)
    assert mode is None and "human" in why
    mode, why = mp.evaluate({"goal:aligned"}, ["src/menu.py"], 10, 5)
    assert mode is None and "missing risk" in why
    mode, why = mp.evaluate({"risk:low", "risk:med"}, ["src/menu.py"], 10, 5)
    assert mode is None and "ambiguous" in why


def test_dependabot_requires_risk_low() -> None:
    mp = _load()
    low = mp.evaluate(
        {"risk:low"}, ["frontend/package-lock.json"], 5000, 5000, dependabot=True
    )
    assert low[0] == "dependabot"
    med = mp.evaluate(
        {"risk:med"}, ["frontend/package-lock.json"], 5000, 5000, dependabot=True
    )
    assert med[0] is None


def test_merge_gate_uses_merge_policy_and_stays_pinned() -> None:
    text = GATE.read_text(encoding="utf-8")
    assert "../../scripts/merge_policy.py" in text
    assert "--additions" in text and "--deletions" in text and "--files-file" in text
    assert "additions,deletions,files" in text
    assert "risk:med goal:aligned agent:reviewed" in text
