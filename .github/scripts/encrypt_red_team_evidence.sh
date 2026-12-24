#!/usr/bin/env bash
# Encrypt the red-team evidence bundle when advisory filing did not complete.
#
# When /tmp/red-team-evidence/needs-private-upload exists, the findings could not be filed as
# private security advisories. On a public repo we must not upload plaintext findings, so
# encrypt evidence.json with RED_TEAM_EVIDENCE_PASSPHRASE and delete the plaintext + marker.
# Fails closed (exit 1) if the passphrase is missing. No marker => no-op exit 0.
set -euo pipefail

EVIDENCE_DIR="${RED_TEAM_EVIDENCE_DIR:-/tmp/red-team-evidence}"
marker="$EVIDENCE_DIR/needs-private-upload"
if [ ! -f "$marker" ]; then
  exit 0
fi
if [ -z "${RED_TEAM_EVIDENCE_PASSPHRASE:-}" ]; then
  echo "::error::Private red-team findings could not be filed as advisories and RED_TEAM_EVIDENCE_PASSPHRASE is unset; refusing to drop them silently." >&2
  exit 1
fi
openssl enc -aes-256-cbc -pbkdf2 -salt \
  -in "$EVIDENCE_DIR/evidence.json" \
  -out "$EVIDENCE_DIR/evidence.json.enc" \
  -pass env:RED_TEAM_EVIDENCE_PASSPHRASE
rm -f "$EVIDENCE_DIR/evidence.json" "$marker"
