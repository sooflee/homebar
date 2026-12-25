"""D1 backup workflow must encrypt dumps before uploading on a public repo (#168)."""

from __future__ import annotations

import re
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "d1-backup.yml"
REQUIRED_SECRETS = {
    "CLOUDFLARE_API_TOKEN": "${{ secrets.CLOUDFLARE_API_TOKEN }}",
    "CLOUDFLARE_ACCOUNT_ID": "${{ secrets.CLOUDFLARE_ACCOUNT_ID }}",
    "D1_BACKUP_PASSPHRASE": "${{ secrets.D1_BACKUP_PASSPHRASE }}",
}


def _steps(text: str) -> list[list[str]]:
    """Split the workflow into top-level job step blocks (indent 6 ``- ``)."""
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for line in text.splitlines():
        if re.match(r"^ {6}- ", line):
            if current is not None:
                blocks.append(current)
            current = [line]
        elif current is not None:
            if line.strip() and len(line) - len(line.lstrip()) < 6:
                blocks.append(current)
                current = None
            else:
                current.append(line)
    if current is not None:
        blocks.append(current)
    return blocks


def _step(blocks: list[list[str]], name: str) -> list[str]:
    for block in blocks:
        if any(
            re.match(rf"^\s*(?:-\s+)?name:\s*{re.escape(name)}\s*$", line)
            for line in block
        ):
            return block
    raise AssertionError(f"workflow step {name!r} not found")


def _step_env(block: list[str]) -> dict[str, str]:
    env: dict[str, str] = {}
    for index, line in enumerate(block):
        header = re.match(r"^(\s*)env:\s*$", line)
        if not header:
            continue
        env_indent = len(header.group(1))
        for entry in block[index + 1 :]:
            if not entry.strip():
                continue
            entry_indent = len(entry) - len(entry.lstrip())
            if entry_indent <= env_indent:
                break
            key_val = re.match(r"^\s*([A-Z][A-Z0-9_]*):\s*(.*?)\s*$", entry)
            if key_val:
                env[key_val.group(1)] = key_val.group(2)
    return env


def test_backup_encrypts_before_uploading_and_never_uploads_plaintext() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "D1_BACKUP_PASSPHRASE" in text
    assert "openssl enc -aes-256-cbc -pbkdf2 -salt" in text
    assert 'rm -f "$file"' in text
    assert "path: ${{ steps.encrypt.outputs.enc_file }}" in text
    assert "path: ${{ steps.export.outputs.file }}" not in text
    assert "Encrypt backup artifact" in text
    assert "Upload encrypted backup artifact" in text
    # Failure path ensures the dedupe label exists before filing (#164).
    assert "gh label create source:d1-backup" in text


def test_backup_preflight_runs_before_install_and_export() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    preflight = text.index("Check backup prerequisites")
    for later in (
        "actions/setup-node",
        "Install dependencies",
        "Export D1 database",
        "Verify dry-run restore",
        "Encrypt backup artifact",
    ):
        assert preflight < text.index(later), (
            f"Check backup prerequisites must run before {later}"
        )
    assert text.index("actions/checkout") < preflight


def test_backup_preflight_receives_required_secrets_and_captures_log() -> None:
    blocks = _steps(WORKFLOW.read_text(encoding="utf-8"))
    block = _step(blocks, "Check backup prerequisites")
    env = _step_env(block)
    assert env == REQUIRED_SECRETS
    run = "\n".join(block)
    assert "set -euo pipefail" in run
    assert "python3 scripts/check_d1_backup_env.py" in run
    assert "2>&1 | tee /tmp/d1-backup.log" in run
