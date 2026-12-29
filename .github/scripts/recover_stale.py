#!/usr/bin/env python3
"""Recover stale ``agent:needs-human`` labels on open PRs.

A PR is recoverable only when it is open, not draft, mergeable, labeled
``agent:reviewed`` + ``goal:aligned`` without blocking labels, and every required check
(``api``, ``web``, ``e2e``, ``e2e-webkit``, ``review``, ``alignment``) succeeded on its
current head SHA.
For each recoverable PR the script removes ``agent:needs-human`` from the PR and its linked
issue (open + labeled), and posts one deduped recovery comment. Any ``gh`` lookup error skips
that PR without mutating anything (fail closed).

Usage: python3 .github/scripts/recover_stale.py [--dry-run]
Env: GH_TOKEN, GITHUB_REPOSITORY (required); RECOVER_MUTATE_TOKEN (optional writer PAT for
label/comment mutations so unlabeled events trigger Merge gate and Scheduler).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Any

MUTATE_TOKEN_ENV = "RECOVER_MUTATE_TOKEN"
REQUIRED_CHECKS = ("api", "web", "e2e", "e2e-webkit", "review", "alignment")
REQUIRED_LABELS = ("agent:reviewed", "goal:aligned")
BLOCKING_LABELS = (
    "needs-revision",
    "needs-goal-confirmation",
    "blocked:conflict",
    "blocked:dependency",
)
NEEDS_HUMAN = "agent:needs-human"
MARKER = "<!-- homebar-agent:recovered -->"
CLOSES_RE = re.compile(r"(?i)\bcloses\s+#(\d+)\b")
BRANCH_RE = re.compile(r"^agent/issue-(\d+)$")


class GhError(RuntimeError):
    """A gh CLI lookup or mutation failed."""


def gh(args: list[str], token: str | None = None) -> str:
    env = None
    if token:
        env = {**os.environ, "GH_TOKEN": token}
    proc = subprocess.run(
        ["gh", *args], capture_output=True, text=True, check=False, env=env
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or "no output"
        raise GhError(f"gh {' '.join(args)} failed ({proc.returncode}): {detail}")
    return proc.stdout


def parse_json_stream(text: str) -> list[Any]:
    """Parse one or more concatenated JSON documents (``gh api --paginate`` output)."""
    decoder = json.JSONDecoder()
    items: list[Any] = []
    index = 0
    length = len(text)
    while True:
        while index < length and text[index].isspace():
            index += 1
        if index >= length:
            return items
        item, index = decoder.raw_decode(text, index)
        items.append(item)


def label_names(node: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for label in node.get("labels") or []:
        names.append(label.get("name", "") if isinstance(label, dict) else str(label))
    return names


def comment_bodies(node: dict[str, Any]) -> list[str]:
    bodies: list[str] = []
    for comment in node.get("comments") or []:
        if isinstance(comment, dict):
            bodies.append(str(comment.get("body") or ""))
        else:
            bodies.append(str(comment))
    return bodies


def linked_issue_number(body: str, branch: str) -> int | None:
    match = CLOSES_RE.search(body or "")
    if match:
        return int(match.group(1))
    match = BRANCH_RE.match(branch or "")
    if match:
        return int(match.group(1))
    return None


def failing_required_checks(repo: str, head_sha: str) -> list[str]:
    """Return required checks that are missing/pending/failing on ``head_sha``."""
    check_runs_out = gh(
        ["api", "--paginate", f"repos/{repo}/commits/{head_sha}/check-runs?per_page=100"]
    )
    status_out = gh(["api", f"repos/{repo}/commits/{head_sha}/status"])
    rows: list[tuple[str, str, str]] = []
    for page in parse_json_stream(check_runs_out):
        for run in page.get("check_runs") or []:
            rows.append(
                (
                    str(run.get("name", "")),
                    str(run.get("status", "")),
                    str(run.get("conclusion") or ""),
                )
            )
    for page in parse_json_stream(status_out):
        for status in page.get("statuses") or []:
            rows.append((str(status.get("context", "")), "completed", str(status.get("state", ""))))

    problems: list[str] = []
    for name in REQUIRED_CHECKS:
        matches = [row for row in rows if row[0] == name]
        if not matches:
            problems.append(f"{name}=missing")
            continue
        # Draft PR events create skipped duplicate check-runs on the same SHA (CI/Review/
        # Alignment guards); ignore those when a real run succeeded, fail closed if all skipped.
        active = [
            row
            for row in matches
            if not (row[1] == "completed" and row[2].lower() == "skipped")
        ]
        if not active:
            problems.append(f"{name}=skipped")
            continue
        bad = [
            f"{row[1]}/{row[2] or '?'}"
            for row in active
            if not (row[1] == "completed" and row[2].lower() == "success")
        ]
        if bad:
            problems.append(f"{name}=" + ",".join(bad))
    return problems


def blocking_reasons(pr: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if pr.get("state") != "OPEN":
        reasons.append(f"state={pr.get('state')}")
    if pr.get("isDraft"):
        reasons.append("draft")
    # Fail closed on anything other than MERGEABLE (including CONFLICTING and UNKNOWN):
    # GitHub computes mergeability asynchronously, so UNKNOWN may still turn out conflicting.
    if pr.get("mergeable") != "MERGEABLE":
        reasons.append(f"mergeable={pr.get('mergeable')}")
    if pr.get("mergeStateStatus") == "DIRTY":
        reasons.append("mergeStateStatus=DIRTY")
    labels = set(label_names(pr))
    for label in REQUIRED_LABELS:
        if label not in labels:
            reasons.append(f"missing label {label}")
    for label in BLOCKING_LABELS:
        if label in labels:
            reasons.append(f"blocking label {label}")
    if not pr.get("headRefOid"):
        reasons.append("missing headRefOid")
    return reasons


def recovery_comment(number: int, head_sha: str) -> str:
    checks = ", ".join(f"`{name}`" for name in REQUIRED_CHECKS)
    return (
        f"{MARKER}\n"
        f"### Auto-recovered from `{NEEDS_HUMAN}`\n\n"
        f"PR #{number} is green and reviewed again on head `{head_sha}`.\n\n"
        f"- Labels: `agent:reviewed`, `goal:aligned`\n"
        f"- Required checks green on `{head_sha}`: {checks}\n\n"
        f"Removed the stale `{NEEDS_HUMAN}` label so Merge gate and Conflict repair can "
        "evaluate this PR again."
    )


def recover(repo: str, dry_run: bool, out: Any, err: Any) -> int:
    raw = gh(
        [
            "pr",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--label",
            NEEDS_HUMAN,
            "--limit",
            "100",
            "--json",
            "number",
        ]
    )
    entries = json.loads(raw or "[]")
    numbers = [int(entry["number"]) for entry in entries if isinstance(entry, dict)]

    for number in numbers:
        try:
            pr_raw = gh(
                [
                    "pr",
                    "view",
                    str(number),
                    "--repo",
                    repo,
                    "--json",
                    "state,isDraft,mergeable,mergeStateStatus,labels,headRefOid,"
                    "headRefName,body,comments",
                ]
            )
            pr = json.loads(pr_raw)
            reasons = blocking_reasons(pr)
            head_sha = str(pr.get("headRefOid") or "")
            if not reasons:
                reasons.extend(failing_required_checks(repo, head_sha))
            if reasons:
                print(
                    f"recover-stale: PR #{number} not recoverable: {', '.join(reasons)}",
                    file=out,
                )
                continue

            issue_number = linked_issue_number(
                str(pr.get("body") or ""), str(pr.get("headRefName") or "")
            )
            issue: dict[str, Any] | None = None
            if issue_number is not None:
                issue = json.loads(
                    gh(
                        [
                            "issue",
                            "view",
                            str(issue_number),
                            "--repo",
                            repo,
                            "--json",
                            "state,labels",
                        ]
                    )
                )
        except (GhError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            print(f"recover-stale: PR #{number} skipped: {exc}", file=err)
            continue

        pr_labeled = NEEDS_HUMAN in label_names(pr)
        issue_labeled = bool(
            issue
            and issue.get("state") == "OPEN"
            and NEEDS_HUMAN in label_names(issue)
        )
        already_commented = any(MARKER in body for body in comment_bodies(pr))

        if dry_run:
            if pr_labeled:
                print(f"[dry-run] PR #{number}: remove label {NEEDS_HUMAN}", file=out)
            if issue_labeled and issue_number is not None:
                print(
                    f"[dry-run] issue #{issue_number}: remove label {NEEDS_HUMAN}",
                    file=out,
                )
            if not already_commented:
                print(
                    f"[dry-run] PR #{number}: post recovery comment for head {head_sha}",
                    file=out,
                )
            continue

        # Mutations use the writer PAT when available so GitHub fires unlabeled events
        # (Merge gate, Scheduler); GITHUB_TOKEN-generated events never trigger workflows.
        # Remove the PR label last: it is the loop's selector, so any earlier failure leaves
        # the PR discoverable for a retry (comment dedupe and label removal are idempotent).
        mutate_token = os.environ.get(MUTATE_TOKEN_ENV, "").strip() or None
        try:
            if issue_labeled and issue_number is not None:
                gh(
                    [
                        "issue",
                        "edit",
                        str(issue_number),
                        "--repo",
                        repo,
                        "--remove-label",
                        NEEDS_HUMAN,
                    ],
                    token=mutate_token,
                )
            if not already_commented:
                gh(
                    [
                        "pr",
                        "comment",
                        str(number),
                        "--repo",
                        repo,
                        "--body",
                        recovery_comment(number, head_sha),
                    ],
                    token=mutate_token,
                )
            if pr_labeled:
                gh(
                    ["pr", "edit", str(number), "--repo", repo, "--remove-label", NEEDS_HUMAN],
                    token=mutate_token,
                )
        except GhError as exc:
            print(f"recover-stale: PR #{number} mutation failed: {exc}", file=err)
            continue

        print(
            f"recover-stale: recovered PR #{number} (head {head_sha}"
            f"{f', issue #{issue_number}' if issue_labeled and issue_number else ''})",
            file=out,
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print planned label/comment actions without mutating GitHub",
    )
    args = parser.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not repo:
        print("recover-stale: GITHUB_REPOSITORY must be set", file=sys.stderr)
        return 1
    try:
        return recover(repo, args.dry_run, sys.stdout, sys.stderr)
    except (GhError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        print(f"recover-stale: failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
