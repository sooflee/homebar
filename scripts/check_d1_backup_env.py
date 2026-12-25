"""Preflight check for the repository secrets required by the D1 backup workflow (#181).

Usage: python3 scripts/check_d1_backup_env.py

Checks only presence/non-blank values; makes no network calls and never prints secret
values. Exits 1 with ``gh secret set`` hints when a required secret is missing.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

REQUIRED_VARIABLES = (
    "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID",
    "D1_BACKUP_PASSPHRASE",
)


def missing_prerequisites(env: Mapping[str, str]) -> list[str]:
    """Return required secret names whose value is missing or whitespace-only."""
    return [
        name for name in REQUIRED_VARIABLES if not env.get(name, "").strip()
    ]


def main(env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    missing = missing_prerequisites(env)
    if missing:
        print(
            "ERROR: missing required repository secret(s): " + ", ".join(missing),
            file=sys.stderr,
        )
        repo = (env.get("GITHUB_REPOSITORY") or "").strip()
        for name in missing:
            suffix = f" -R {repo}" if repo else ""
            print(f"gh secret set {name}{suffix}", file=sys.stderr)
        print(
            "See docs/RUNBOOK.md (Backup and restore -> Automated backups) "
            "for setup details.",
            file=sys.stderr,
        )
        return 1

    print(
        "OK: D1 backup prerequisites present "
        f"({', '.join(REQUIRED_VARIABLES)})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
