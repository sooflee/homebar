from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_knowledge_graph_is_valid() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/check_graph.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Graph check OK" in result.stdout
