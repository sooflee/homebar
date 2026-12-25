"""Tests for scripts/check_d1_backup_env.py (D1 backup secret preflight, #181)."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_d1_backup_env.py"

REQUIRED = (
    "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID",
    "D1_BACKUP_PASSPHRASE",
)


def _load_prereqs() -> ModuleType:
    assert SCRIPT.is_file(), "scripts/check_d1_backup_env.py must exist"
    spec = importlib.util.spec_from_file_location("check_d1_backup_env", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_cli(env_overrides: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in (*REQUIRED, "GITHUB_REPOSITORY")
    }
    env.update(env_overrides)
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_missing_prerequisites_reports_only_missing_names() -> None:
    module = _load_prereqs()
    assert module.missing_prerequisites({}) == list(REQUIRED)
    assert module.missing_prerequisites(
        {
            "CLOUDFLARE_API_TOKEN": "token-value",
            "D1_BACKUP_PASSPHRASE": "pass-value",
        }
    ) == ["CLOUDFLARE_ACCOUNT_ID"]
    assert module.missing_prerequisites(
        {
            "CLOUDFLARE_API_TOKEN": "token-value",
            "CLOUDFLARE_ACCOUNT_ID": "account-value",
            "D1_BACKUP_PASSPHRASE": "pass-value",
        }
    ) == []


def test_blank_values_count_as_missing() -> None:
    module = _load_prereqs()
    env = {
        "CLOUDFLARE_API_TOKEN": "token-value",
        "CLOUDFLARE_ACCOUNT_ID": "   ",
        "D1_BACKUP_PASSPHRASE": "\t\n",
    }
    assert module.missing_prerequisites(env) == [
        "CLOUDFLARE_ACCOUNT_ID",
        "D1_BACKUP_PASSPHRASE",
    ]


def test_all_present_exits_zero_and_never_prints_values() -> None:
    proc = _run_cli(
        {
            "CLOUDFLARE_API_TOKEN": "SUPER_SECRET_TOKEN_VALUE",
            "CLOUDFLARE_ACCOUNT_ID": "SUPER_SECRET_ACCOUNT_VALUE",
            "D1_BACKUP_PASSPHRASE": "SUPER_SECRET_PASSPHRASE_VALUE",
            "GITHUB_REPOSITORY": "sooflee/homebar",
        }
    )
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    assert lines == [
        "OK: D1 backup prerequisites present "
        f"({', '.join(REQUIRED)})"
    ]
    combined = proc.stdout + proc.stderr
    for value in (
        "SUPER_SECRET_TOKEN_VALUE",
        "SUPER_SECRET_ACCOUNT_VALUE",
        "SUPER_SECRET_PASSPHRASE_VALUE",
    ):
        assert value not in combined


def test_cli_exit_codes_and_gh_secret_hint() -> None:
    proc = _run_cli(
        {
            "CLOUDFLARE_API_TOKEN": "SUPER_SECRET_TOKEN_VALUE",
            "GITHUB_REPOSITORY": "sooflee/homebar",
        }
    )
    assert proc.returncode == 1
    assert proc.stdout == ""
    stderr = proc.stderr
    assert (
        "ERROR: missing required repository secret(s): "
        "CLOUDFLARE_ACCOUNT_ID, D1_BACKUP_PASSPHRASE"
    ) in stderr
    assert "gh secret set CLOUDFLARE_ACCOUNT_ID -R sooflee/homebar" in stderr
    assert "gh secret set D1_BACKUP_PASSPHRASE -R sooflee/homebar" in stderr
    assert "gh secret set CLOUDFLARE_API_TOKEN" not in stderr
    assert "docs/RUNBOOK.md" in stderr
    assert "SUPER_SECRET_TOKEN_VALUE" not in proc.stdout + proc.stderr

    # Without GITHUB_REPOSITORY, the hint omits -R.
    proc_no_repo = _run_cli({})
    assert proc_no_repo.returncode == 1
    assert "gh secret set CLOUDFLARE_API_TOKEN\n" in proc_no_repo.stderr
    assert "-R" not in proc_no_repo.stderr
