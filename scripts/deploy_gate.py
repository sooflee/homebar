#!/usr/bin/env python3
"""Batched production deploy gate with explicit human approval (#<deploy range>).

Modes:
  candidate  Run on push to main / daily: compare production's deployed release with main;
             when ~DEPLOY_EVERY_N_PRS merged changes are pending at a natural stopping point
             (or DEPLOY_MAX_PENDING forces the batch), create/update a single open approval
             issue labeled ``deploy:ready`` listing the pending commits and target SHA.
  approval   Run when a human adds ``deploy:approved`` to that issue: validate the issue is
             an open trusted candidate, resolve its recorded target SHA, and emit deploy
             outputs for the Deploy workflow.
  manual     Run on manual workflow_dispatch: deploy current main immediately.

Outputs (written to $GITHUB_OUTPUT when set): should_deploy, target_sha, target_short,
issue_number.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Callable
from typing import Any

CANDIDATE_MARKER = "<!-- homebar-deploy:candidate -->"
TARGET_MARKER_RE = re.compile(r"<!-- homebar-deploy:target-sha=([0-9a-f]{40}) -->")
READY_LABEL = "deploy:ready"
APPROVED_LABEL = "deploy:approved"
ACTIVE_LABELS = {"agent:running", "agent:queued", "agent:grooming"}
DEFAULT_LIVE_BASE_URL = "https://homebar-8d5.pages.dev"
DEFAULT_THRESHOLD = 10
DEFAULT_MAX_PENDING = 15
TRUSTED_AUTHORS = {"github-actions[bot]"}


def _run(
    args: list[str], input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
    )


def gh(*args: str, check: bool = True) -> str:
    proc = _run(["gh", *args])
    if check and proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def gh_json(*args: str) -> Any:
    out = gh(*args)
    return json.loads(out) if out.strip() else None


def production_release(base_url: str, timeout: float = 10.0) -> str:
    url = base_url.rstrip("/") + "/api/health"
    request = urllib.request.Request(url, headers={"User-Agent": "homebar-deploy-gate"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read(2000).decode("utf-8", errors="replace"))
    except Exception:
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("release") or "").strip()


def resolve_commit(repo: str, ref: str) -> str:
    sha = gh("api", f"repos/{repo}/commits/{ref}", "--jq", ".sha").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RuntimeError(f"could not resolve {ref!r} to a commit in {repo}")
    return sha


def pending_changes(repo: str, base_sha: str, head_sha: str) -> tuple[int, list[dict[str, Any]]]:
    if base_sha == head_sha:
        return 0, []
    data = gh_json(
        "api",
        f"repos/{repo}/compare/{base_sha}...{head_sha}",
        "--jq",
        "{total: .total_commits, commits: [.commits[] | {sha: .sha, message: .commit.message}]}",
    ) or {}
    commits = [
        {
            "sha": str(item.get("sha") or "")[:7],
            "message": str(item.get("message") or "").splitlines()[0],
        }
        for item in data.get("commits") or []
    ]
    total = int(data.get("total") or len(commits))
    return total, commits


def natural_stopping_point(repo: str) -> tuple[bool, int, int]:
    prs = gh_json("pr", "list", "--state", "open", "--limit", "100", "--json", "number") or []
    issues = (
        gh_json("issue", "list", "--state", "open", "--limit", "200", "--json", "number,labels")
        or []
    )
    active = 0
    for issue in issues:
        labels = {
            (label.get("name") if isinstance(label, dict) else str(label))
            for label in issue.get("labels") or []
        }
        if labels & ACTIVE_LABELS:
            active += 1
    return len(prs) == 0 and active == 0, len(prs), active


def decide_candidate(
    pending: int, threshold: int, max_pending: int, natural_stop: bool
) -> tuple[bool, str]:
    if pending <= 0:
        return False, "nothing pending (production matches main)"
    if pending >= max_pending:
        return True, f"{pending} pending changes >= max batch {max_pending}"
    if pending >= threshold and natural_stop:
        return True, f"{pending} pending changes >= {threshold} at a natural stopping point"
    if pending >= threshold:
        return (
            False,
            f"{pending} pending changes >= {threshold} but pipeline is still active — "
            "waiting for a natural stopping point",
        )
    return False, f"{pending}/{threshold} pending changes since last deploy"


def render_candidate_body(
    target_sha: str,
    base_release: str,
    pending: int,
    commits: list[dict[str, Any]],
    threshold: int,
    max_pending: int,
    run_url: str,
) -> str:
    lines = [
        CANDIDATE_MARKER,
        f"<!-- homebar-deploy:target-sha={target_sha} -->",
        f"### Production deploy ready for approval — `{target_sha[:7]}`",
        "",
        f"- **Target commit:** `{target_sha}`",
        f"- **Currently deployed:** `{base_release}`",
        f"- **Pending changes:** {pending} (batch policy: deploy at a natural stopping point "
        f"after ~{threshold} merged PRs, forced at {max_pending})",
        f"- **Gate run:** {run_url}",
        "",
        "### Changes that will deploy",
        "",
    ]
    if commits:
        for commit in commits[:40]:
            lines.append(f"- `{commit['sha']}` {commit['message']}")
        if len(commits) > 40:
            lines.append(f"- … and {len(commits) - 40} more commit(s) in the compare range")
    else:
        lines.append("- (no commits listed)")
    lines += [
        "",
        "### How to approve",
        "",
        f"Add the **`{APPROVED_LABEL}`** label to this issue (or approve it from GitHub). "
        "The **Deploy** workflow will check out the exact target commit above, apply D1 "
        "migrations, deploy the Worker + Pages, and close this issue with the run link.",
        "",
        f"Not ready? Leave this issue open; it updates as more PRs merge. Remove "
        f"`{READY_LABEL}`/close it to dismiss until the next batch.",
        "",
    ]
    return "\n".join(lines)


def parse_target_sha(body: str) -> str:
    match = TARGET_MARKER_RE.search(body or "")
    return match.group(1) if match else ""


def _labels(obj: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for label in obj.get("labels") or []:
        if isinstance(label, dict) and label.get("name"):
            names.add(str(label["name"]))
        elif isinstance(label, str) and label:
            names.add(label)
    return names


def _author_login(issue: dict[str, Any]) -> str:
    author = issue.get("author")
    if isinstance(author, dict):
        return str(author.get("login") or "")
    return str(author or "")


def validate_approval_issue(
    issue: dict[str, Any], repo: str, resolve: Callable[[str, str], str]
) -> tuple[str | None, str]:
    if str(issue.get("state") or "").upper() != "OPEN":
        return None, "approval issue is not open"
    if _author_login(issue) not in TRUSTED_AUTHORS:
        return None, f"untrusted issue author {_author_login(issue)!r}"
    labels = _labels(issue)
    if READY_LABEL not in labels:
        return None, f"issue is missing {READY_LABEL}"
    sha = parse_target_sha(str(issue.get("body") or ""))
    if not sha:
        return None, "issue body has no deploy target SHA marker"
    try:
        resolved = resolve(repo, sha)
        status = gh(
            "api", f"repos/{repo}/compare/{resolved}...main", "--jq", ".status"
        ).strip()
    except RuntimeError as exc:
        return None, str(exc)
    if status not in {"ahead", "identical"}:
        return None, f"target {sha[:7]} is not on main (compare status {status!r})"
    return sha, "approved candidate"


def _write_outputs(values: dict[str, str]) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for key, value in values.items():
            fh.write(f"{key}={value}\n")


def _repo() -> str:
    repo = os.environ.get("GITHUB_REPOSITORY") or os.environ.get("GH_REPO") or ""
    if not repo:
        raise RuntimeError("GITHUB_REPOSITORY (or GH_REPO) must be set")
    return repo


def _find_candidate(repo: str) -> dict[str, Any] | None:
    issues = (
        gh_json(
            "issue",
            "list",
            "--state",
            "open",
            "--label",
            READY_LABEL,
            "--limit",
            "20",
            "--json",
            "number,title,body,url,labels",
        )
        or []
    )
    for issue in issues:
        if CANDIDATE_MARKER in str(issue.get("body") or ""):
            return issue
    return None


def _write_body(path: str, body: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)


def _edit_issue_body(number: int, title: str, body: str, tmp_dir: str) -> None:
    path = os.path.join(tmp_dir, f"deploy-candidate-{number}.md")
    _write_body(path, body)
    gh("issue", "edit", str(number), "--title", title, "--body-file", path)


def run_candidate(repo: str) -> int:
    threshold = int(os.environ.get("DEPLOY_EVERY_N_PRS") or DEFAULT_THRESHOLD)
    max_pending = int(os.environ.get("DEPLOY_MAX_PENDING") or DEFAULT_MAX_PENDING)
    base_url = os.environ.get("LIVE_BASE_URL") or DEFAULT_LIVE_BASE_URL
    assignee = os.environ.get("ISSUE_ASSIGNEE") or "sooflee"

    head_sha = resolve_commit(repo, "main")
    base_release = production_release(base_url)
    if not base_release:
        base_release = (os.environ.get("DEPLOYED_SHA") or "").strip()
    if not base_release:
        raise RuntimeError(
            "no deployed release baseline: production /api/health unreachable "
            "and DEPLOYED_SHA unset"
        )
    base_sha = resolve_commit(repo, base_release)
    pending, commits = pending_changes(repo, base_sha, head_sha)
    natural_stop, open_prs, active_issues = natural_stopping_point(repo)
    should, reason = decide_candidate(pending, threshold, max_pending, natural_stop)

    existing = _find_candidate(repo)
    if not should:
        print(f"deploy-candidate: skip — {reason} (open_prs={open_prs}, active={active_issues})")
        if existing and pending == 0:
            number = int(existing["number"])
            gh(
                "issue",
                "comment",
                str(number),
                "--body",
                "Production matches `main`; no pending deploy remains. Closing this stale "
                "approval issue.",
            )
            gh("issue", "close", str(number), "--reason", "completed")
            print(f"deploy-candidate: closed stale approval issue #{number}")
        return 0

    run_url = (
        f"https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        if os.environ.get("GITHUB_RUN_ID")
        else "local"
    )
    body = render_candidate_body(
        head_sha, base_release, pending, commits, threshold, max_pending, run_url
    )
    title = f"[deploy] Approve production deploy — {pending} merged changes (`{head_sha[:7]}`)"
    with tempfile.TemporaryDirectory() as tmp:
        if existing:
            number = int(existing["number"])
            if APPROVED_LABEL in _labels(existing):
                print(
                    f"deploy-candidate: approval in progress on issue #{number} — "
                    "leaving its approved target unchanged"
                )
                return 0
            if parse_target_sha(str(existing.get("body") or "")) == head_sha:
                print(f"deploy-candidate: ready — {reason}; approval issue #{number} unchanged")
                return 0
            _edit_issue_body(number, title, body, tmp)
            print(
                f"deploy-candidate: updated approval issue #{number} "
                f"for {head_sha[:7]} — {reason}"
            )
            return 0
        path = os.path.join(tmp, "deploy-candidate-new.md")
        _write_body(path, body)
        url = gh(
            "issue",
            "create",
            "--title",
            title,
            "--body-file",
            path,
            "--assignee",
            assignee,
            "--label",
            READY_LABEL,
            "--label",
            "priority:p1",
        ).strip()
        print(f"deploy-candidate: created approval issue {url} for {head_sha[:7]} — {reason}")
    return 0


def run_approval(repo: str) -> int:
    number_text = (os.environ.get("ISSUE_NUMBER") or "").strip()
    if not number_text.isdigit():
        raise RuntimeError("ISSUE_NUMBER must be set for approval mode")
    issue = gh_json(
        "issue",
        "view",
        number_text,
        "--json",
        "number,title,body,state,labels,author,url",
    ) or {}
    sha, reason = validate_approval_issue(issue, repo, resolve_commit)
    if not sha:
        print(f"deploy-gate: refusing approval on #{number_text}: {reason}", file=sys.stderr)
        _write_outputs({"should_deploy": "false", "issue_number": number_text})
        return 1
    _write_outputs(
        {
            "should_deploy": "true",
            "target_sha": sha,
            "target_short": sha[:7],
            "issue_number": number_text,
        }
    )
    print(f"deploy-gate: approved issue #{number_text} -> deploy {sha[:7]} ({sha})")
    return 0


def run_manual(repo: str) -> int:
    sha = resolve_commit(repo, "main")
    _write_outputs(
        {
            "should_deploy": "true",
            "target_sha": sha,
            "target_short": sha[:7],
            "issue_number": "",
        }
    )
    print(f"deploy-gate: manual deploy of main {sha[:7]} ({sha})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode", choices=("candidate", "approval", "manual"), default="candidate"
    )
    args = parser.parse_args(argv)
    repo = _repo()
    if args.mode == "candidate":
        return run_candidate(repo)
    if args.mode == "approval":
        return run_approval(repo)
    return run_manual(repo)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as exc:
        print(f"deploy-gate: {exc}", file=sys.stderr)
        sys.exit(1)
