"""D1 backup workflow must encrypt dumps before uploading on a public repo (#168)."""

from __future__ import annotations

from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "d1-backup.yml"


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
