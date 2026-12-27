#!/usr/bin/env python3
"""Risk-tier merge policy for the Merge gate.

- risk:low: auto-merge after review + goal alignment + green checks.
- risk:med: also auto-merge when the diff is <= MED_MAX_CHANGED_LINES and touches no
  protected path (auth/session, route handlers, error/rate-limit stores, menu queries,
  database core, worker/deps, migrations, workflows/scripts, edge Functions, public
  security headers, deploy/CI config, goals, lockfiles/package manifests). Otherwise a
  human merges it.
- risk:high: always a human merge.
- dependabot PRs: risk:low only (CI checks are enough; AI review/alignment can't run).

Exits 0 and prints ``low``/``med``/``dependabot`` when the PR is eligible for the merge gate;
exits 1 and prints the reason to stderr when a human must merge.
"""

from __future__ import annotations

import argparse
import sys

MED_MAX_CHANGED_LINES = 300

PROTECTED_PATHS = {
    "src/auth.py",
    "src/routes_auth.py",
    "src/routes_public.py",
    "src/routes_staff.py",
    "src/routes_admin.py",
    "src/routes_internal.py",
    "src/error_logging.py",
    "src/error_store.py",
    "src/menu.py",
    "src/db.py",
    "src/deps.py",
    "src/worker.py",
    "src/security_headers.py",
    "frontend/public/_headers",
    "wrangler.jsonc",
    "docs/GOALS.md",
    "frontend/package.json",
    "frontend/package-lock.json",
    "pyproject.toml",
    "uv.lock",
    "scripts/deploy_gate.py",
    "scripts/merge_policy.py",
}
PROTECTED_PREFIXES = (".github/", "migrations/", "functions/")


def is_protected_path(path: str) -> bool:
    return path in PROTECTED_PATHS or path.startswith(PROTECTED_PREFIXES)


def evaluate(
    labels: set[str],
    files: list[str],
    additions: int,
    deletions: int,
    *,
    dependabot: bool = False,
) -> tuple[str | None, str]:
    """Return (mode, reason); mode is None when a human must merge.

    Protected paths and the line budget apply to EVERY auto-merge tier, including
    agent-declared risk:low and dependabot PRs (issue #171/#170).
    """
    if dependabot:
        if "risk:low" not in labels:
            return None, "dependabot PR must be risk:low"
        mode = "dependabot"
    else:
        has_low = "risk:low" in labels
        has_med = "risk:med" in labels
        has_high = "risk:high" in labels
        if has_high:
            return None, "risk:high requires a human merge"
        if has_low and has_med:
            return None, "ambiguous risk labels (risk:low + risk:med)"
        if not has_low and not has_med:
            return None, "missing risk label (risk:low/risk:med needed for auto-merge)"
        mode = "low" if has_low else "med"

    protected = sorted(path for path in files if is_protected_path(path))
    if protected:
        shown = ", ".join(protected[:4]) + (" …" if len(protected) > 4 else "")
        return None, f"{mode} touches protected path(s): {shown}"
    changed = max(0, additions) + max(0, deletions)
    if changed > MED_MAX_CHANGED_LINES:
        return None, (
            f"{mode} diff is {changed} changed lines > budget {MED_MAX_CHANGED_LINES}"
        )
    return mode, f"{mode} under budget ({changed} lines, no protected paths)"


def effective_risk(
    declared: str, files: list[str], additions: int, deletions: int
) -> str:
    """Never let an agent-declared low/med tier hide protected paths or oversized diffs."""
    if declared not in {"low", "med", "high"}:
        declared = "med"
    if any(is_protected_path(path) for path in files):
        return "high"
    if max(0, additions) + max(0, deletions) > MED_MAX_CHANGED_LINES and declared == "low":
        return "med"
    return declared


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", default="", help="Space-separated PR labels")
    parser.add_argument("--files-file", required=True, help="File with one PR path per line")
    parser.add_argument("--additions", type=int, default=0)
    parser.add_argument("--deletions", type=int, default=0)
    parser.add_argument("--dependabot", choices=("0", "1"), default="0")
    parser.add_argument("--effective-risk", action="store_true")
    parser.add_argument("--declared-risk", default="med")
    args = parser.parse_args(argv)
    try:
        with open(args.files_file, encoding="utf-8") as fh:
            files = [line.strip() for line in fh if line.strip()]
    except OSError as exc:
        print(f"merge-policy: cannot read files list: {exc}", file=sys.stderr)
        return 1
    if args.effective_risk:
        print(
            effective_risk(
                args.declared_risk, files, args.additions, args.deletions
            )
        )
        return 0
    mode, reason = evaluate(
        set(args.labels.split()),
        files,
        args.additions,
        args.deletions,
        dependabot=args.dependabot == "1",
    )
    if mode is None:
        print(f"merge-policy: human merge required — {reason}", file=sys.stderr)
        return 1
    print(mode)
    return 0


if __name__ == "__main__":
    sys.exit(main())
