"""Tests for .github/scripts/recover_stale.py (issue #152).

Uses a fake ``gh`` executable placed first in ``PATH`` so the real CLI script is exercised
end-to-end against mutable JSON state: recoverable PRs clear stale ``agent:needs-human``
labels on the PR and linked issue, blocked PRs keep them, and dry-run never mutates.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "recover_stale.py"
REPO = "sooflee/opentap"
HEAD_SHA = "abcdef1234567890abcdef1234567890abcdef12"
MARKER = "<!-- homebar-agent:recovered -->"
REQUIRED_CHECKS = ("api", "web", "e2e", "e2e-webkit", "review", "alignment")

FAKE_GH = '''#!__PYTHON__
import json
import os
import sys

state_path = os.environ["FAKE_GH_STATE"]
log_path = os.environ["FAKE_GH_LOG"]
args = sys.argv[1:]

with open(log_path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\\n")
token_log = os.environ.get("FAKE_GH_TOKEN_LOG")
if token_log:
    with open(token_log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"args": args, "token": os.environ.get("GH_TOKEN", "")}) + "\\n")

with open(state_path, encoding="utf-8") as fh:
    state = json.load(fh)

for failure in state.get("fail", []):
    haystack = " ".join(args)
    if all(part in haystack for part in failure.get("contains", [])):
        sys.stderr.write(failure.get("message", "injected gh failure") + "\\n")
        sys.exit(1)


def save() -> None:
    with open(state_path, "w", encoding="utf-8") as fh:
        json.dump(state, fh)


def label_names(labels: list) -> list[str]:
    return [item["name"] if isinstance(item, dict) else item for item in labels]


def edit_labels(target: dict, args: list[str]) -> None:
    names = label_names(target.get("labels", []))
    index = 0
    while index < len(args):
        if args[index] == "--remove-label":
            label = args[index + 1]
            names = [name for name in names if name != label]
            index += 2
        elif args[index] == "--add-label":
            label = args[index + 1]
            if label not in names:
                names.append(label)
            index += 2
        else:
            index += 1
    target["labels"] = [{"name": name} for name in names]


if args[:2] == ["pr", "list"]:
    numbers = []
    for number, pr in state.get("prs", {}).items():
        if pr.get("state", "OPEN") == "OPEN" and "agent:needs-human" in label_names(
            pr.get("labels", [])
        ):
            numbers.append({"number": int(number)})
    print(json.dumps(numbers))
elif args[:2] == ["pr", "view"]:
    pr = state["prs"][args[2]]
    print(
        json.dumps(
            {
                "state": pr.get("state", "OPEN"),
                "isDraft": pr.get("isDraft", False),
                "mergeable": pr.get("mergeable", "MERGEABLE"),
                "mergeStateStatus": pr.get("mergeStateStatus", "CLEAN"),
                "labels": pr.get("labels", []),
                "headRefOid": pr.get("headRefOid", ""),
                "headRefName": pr.get("headRefName", ""),
                "body": pr.get("body", ""),
                "comments": pr.get("comments", []),
            }
        )
    )
elif args[:1] == ["api"]:
    path = next((arg for arg in args if arg.startswith("repos/")), "")
    sha = path.split("/commits/")[1].split("/")[0]
    checks = state.get("checks", {}).get(sha, {})
    if "/check-runs" in path:
        pages = checks.get("check_runs_pages")
        if pages is not None:
            for page in pages:
                print(json.dumps({"check_runs": page}))
        else:
            print(json.dumps({"check_runs": checks.get("check_runs", [])}))
    elif path.endswith("/status"):
        pages = checks.get("statuses_pages")
        if pages is not None:
            for page in pages:
                print(json.dumps({"statuses": page}))
        else:
            print(json.dumps({"statuses": checks.get("statuses", [])}))
    else:
        sys.exit(1)
elif args[:2] == ["issue", "view"]:
    issue = state["issues"][args[2]]
    print(
        json.dumps(
            {
                "state": issue.get("state", "OPEN"),
                "labels": issue.get("labels", []),
            }
        )
    )
elif args[:2] == ["pr", "edit"]:
    edit_labels(state["prs"][args[2]], args)
    save()
elif args[:2] == ["issue", "edit"]:
    edit_labels(state["issues"][args[2]], args)
    save()
elif args[:2] == ["pr", "comment"]:
    body = ""
    if "--body" in args:
        body = args[args.index("--body") + 1]
    elif "--body-file" in args:
        body = open(args[args.index("--body-file") + 1], encoding="utf-8").read()
    state["prs"][args[2]].setdefault("comments", []).append({"body": body})
    save()
else:
    sys.stderr.write("fake gh: unsupported " + " ".join(args) + "\\n")
    sys.exit(2)
'''


def _green_checks() -> dict[str, Any]:
    return {
        "check_runs": [
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in REQUIRED_CHECKS
        ],
        "statuses": [],
    }


def _pr(number: int = 42, **overrides: Any) -> dict[str, Any]:
    pr: dict[str, Any] = {
        "state": "OPEN",
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        "labels": [
            {"name": "agent:needs-human"},
            {"name": "agent:reviewed"},
            {"name": "goal:aligned"},
            {"name": "risk:low"},
        ],
        "headRefOid": HEAD_SHA,
        "headRefName": f"agent/issue-{number}",
        "body": f"Closes #{number}",
        "comments": [],
    }
    pr.update(overrides)
    return pr


def _state(prs: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "prs": prs if prs is not None else {"42": _pr(42)},
        "issues": {
            "42": {
                "state": "OPEN",
                "labels": [{"name": "agent:needs-human"}, {"name": "spec:approved"}],
            }
        },
        "checks": {HEAD_SHA: _green_checks()},
        "fail": [],
    }


class Harness:
    def __init__(self, tmp_path: Path, state: dict[str, Any]) -> None:
        self.tmp_path = tmp_path
        self.state_path = tmp_path / "state.json"
        self.log_path = tmp_path / "gh.log"
        self.token_log_path = tmp_path / "gh-tokens.log"
        self.bin_dir = tmp_path / "bin"
        self.bin_dir.mkdir(parents=True)
        self.state = state
        self.write_state()

        gh = self.bin_dir / "gh"
        gh.write_text(FAKE_GH.replace("__PYTHON__", sys.executable), encoding="utf-8")
        gh.chmod(0o755)

    def write_state(self) -> None:
        self.state_path.write_text(json.dumps(self.state), encoding="utf-8")

    def read_state(self) -> dict[str, Any]:
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def calls(self) -> list[list[str]]:
        if not self.log_path.exists():
            return []
        return [
            json.loads(line)
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def clear_log(self) -> None:
        self.log_path.unlink(missing_ok=True)
        self.token_log_path.unlink(missing_ok=True)

    def token_calls(self) -> list[dict[str, Any]]:
        if not self.token_log_path.exists():
            return []
        return [
            json.loads(line)
            for line in self.token_log_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def run(self, *args: str, mutate_token: str = "") -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["PATH"] = f"{self.bin_dir}:{env['PATH']}"
        env["GH_TOKEN"] = "test-token"
        env["RECOVER_MUTATE_TOKEN"] = mutate_token
        env["GITHUB_REPOSITORY"] = REPO
        env["FAKE_GH_STATE"] = str(self.state_path)
        env["FAKE_GH_LOG"] = str(self.log_path)
        env["FAKE_GH_TOKEN_LOG"] = str(self.token_log_path)
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )


def _pr_labels(state: dict[str, Any], number: str = "42") -> list[str]:
    return [
        label["name"] if isinstance(label, dict) else label
        for label in state["prs"][number]["labels"]
    ]


def _issue_labels(state: dict[str, Any], number: str = "42") -> list[str]:
    return [
        label["name"] if isinstance(label, dict) else label
        for label in state["issues"][number]["labels"]
    ]


def test_recoverable_pr_clears_pr_and_issue_labels_and_comments_once(tmp_path: Path) -> None:
    harness = Harness(tmp_path, _state())

    first = harness.run()
    assert first.returncode == 0, first.stderr
    state = harness.read_state()
    assert "agent:needs-human" not in _pr_labels(state)
    assert "agent:reviewed" in _pr_labels(state)
    assert "goal:aligned" in _pr_labels(state)
    assert "agent:needs-human" not in _issue_labels(state)
    assert "spec:approved" in _issue_labels(state)
    comments = state["prs"]["42"]["comments"]
    assert len(comments) == 1
    assert MARKER in comments[0]["body"]
    assert HEAD_SHA in comments[0]["body"]
    for check in REQUIRED_CHECKS:
        assert check in comments[0]["body"]

    harness.clear_log()
    second = harness.run()
    assert second.returncode == 0, second.stderr
    assert len(harness.read_state()["prs"]["42"]["comments"]) == 1
    mutations = [
        call
        for call in harness.calls()
        if call[:2] in (["pr", "edit"], ["issue", "edit"], ["pr", "comment"])
    ]
    assert mutations == []


def test_second_run_does_not_duplicate_comment_when_label_is_stale_again(tmp_path: Path) -> None:
    harness = Harness(tmp_path, _state())
    assert harness.run().returncode == 0
    state = harness.read_state()
    assert len(state["prs"]["42"]["comments"]) == 1

    state["prs"]["42"]["labels"].append({"name": "agent:needs-human"})
    harness.state = state
    harness.write_state()
    harness.clear_log()

    second = harness.run()
    assert second.returncode == 0, second.stderr
    state = harness.read_state()
    assert len(state["prs"]["42"]["comments"]) == 1
    assert "agent:needs-human" not in _pr_labels(state)
    assert not any(call[:2] == ["pr", "comment"] for call in harness.calls())


def test_blocked_prs_keep_needs_human_labels(tmp_path: Path) -> None:
    def labels(*extra: str) -> list[dict[str, str]]:
        return [
            {"name": "agent:needs-human"},
            *({"name": name} for name in extra),
            {"name": "agent:reviewed"},
            {"name": "goal:aligned"},
        ]

    cases: list[dict[str, Any]] = [
        {"mergeable": "CONFLICTING"},
        {"mergeable": "UNKNOWN"},
        {"mergeStateStatus": "DIRTY"},
        {"isDraft": True},
        {"labels": labels("needs-revision")},
        {"labels": labels("needs-goal-confirmation")},
        {"labels": labels("blocked:conflict")},
        {"headRefOid": "1111111111111111111111111111111111111111"},  # no green checks on head
    ]
    for index, overrides in enumerate(cases):
        case_dir = tmp_path / f"case-{index}"
        case_dir.mkdir()
        harness = Harness(case_dir, _state({"42": _pr(42, **overrides)}))
        proc = harness.run()
        assert proc.returncode == 0, proc.stderr
        state = harness.read_state()
        assert "agent:needs-human" in _pr_labels(state), overrides
        assert "agent:needs-human" in _issue_labels(state), overrides
        assert state["prs"]["42"]["comments"] == []
        assert not any(
            call[:2] in (["pr", "edit"], ["issue", "edit"], ["pr", "comment"])
            for call in harness.calls()
        ), overrides


def test_failing_or_missing_required_check_blocks_recovery(tmp_path: Path) -> None:
    failing = _state()
    failing["checks"][HEAD_SHA]["check_runs"][1]["conclusion"] = "failure"
    harness = Harness(tmp_path / "failing", failing)
    assert harness.run().returncode == 0
    state = harness.read_state()
    assert "agent:needs-human" in _pr_labels(state)
    assert "agent:needs-human" in _issue_labels(state)

    missing = _state()
    missing["checks"][HEAD_SHA]["check_runs"] = [
        {"name": "api", "status": "completed", "conclusion": "success"}
    ]
    harness = Harness(tmp_path / "missing", missing)
    assert harness.run().returncode == 0
    state = harness.read_state()
    assert "agent:needs-human" in _pr_labels(state)
    assert "agent:needs-human" in _issue_labels(state)


def test_commit_status_rows_count_as_required_checks(tmp_path: Path) -> None:
    # A required check reported via the commit-status API (rather than check-runs) passes.
    state = _state()
    checks = state["checks"][HEAD_SHA]
    checks["check_runs"] = [
        run for run in checks["check_runs"] if run["name"] != "review"
    ]
    checks["statuses"] = [{"context": "review", "state": "success"}]
    harness = Harness(tmp_path / "green", state)
    proc = harness.run()
    assert proc.returncode == 0, proc.stderr
    recovered = harness.read_state()
    assert "agent:needs-human" not in _pr_labels(recovered)
    assert len(recovered["prs"]["42"]["comments"]) == 1

    # A failing or pending commit status blocks recovery.
    for index, status_state in enumerate(("failure", "pending")):
        blocked = _state()
        blocked["checks"][HEAD_SHA]["check_runs"] = [
            run for run in blocked["checks"][HEAD_SHA]["check_runs"] if run["name"] != "review"
        ]
        blocked["checks"][HEAD_SHA]["statuses"] = [
            {"context": "review", "state": status_state}
        ]
        harness = Harness(tmp_path / f"status-{index}", blocked)
        proc = harness.run()
        assert proc.returncode == 0, proc.stderr
        assert "agent:needs-human" in _pr_labels(harness.read_state())


def test_paginated_check_runs_are_parsed(tmp_path: Path) -> None:
    state = _state()
    checks = state["checks"][HEAD_SHA]
    pages = [
        checks["check_runs"][:2],
        checks["check_runs"][2:],
    ]
    checks["check_runs_pages"] = pages
    harness = Harness(tmp_path / "all-pages-green", state)
    assert harness.run().returncode == 0
    assert "agent:needs-human" not in _pr_labels(harness.read_state())

    failing = _state()
    failing["checks"][HEAD_SHA]["check_runs_pages"] = [
        failing["checks"][HEAD_SHA]["check_runs"][:2],
        [
            *failing["checks"][HEAD_SHA]["check_runs"][2:4],
            {"name": "e2e", "status": "completed", "conclusion": "failure"},
        ],
    ]
    harness = Harness(tmp_path / "second-page-red", failing)
    assert harness.run().returncode == 0
    assert "agent:needs-human" in _pr_labels(harness.read_state())


def test_missing_required_labels_block_recovery(tmp_path: Path) -> None:
    for index, missing in enumerate(("agent:reviewed", "goal:aligned")):
        labels = [
            label
            for label in _pr(42)["labels"]
            if label["name"] != missing
        ]
        harness = Harness(tmp_path / f"label-{index}", _state({"42": _pr(42, labels=labels)}))
        proc = harness.run()
        assert proc.returncode == 0, proc.stderr
        state = harness.read_state()
        assert "agent:needs-human" in _pr_labels(state)
        assert "agent:needs-human" in _issue_labels(state)
        assert state["prs"]["42"]["comments"] == []
        assert not any(
            call[:2] in (["pr", "edit"], ["issue", "edit"], ["pr", "comment"])
            for call in harness.calls()
        )


def test_issue_without_recoverable_pr_is_untouched(tmp_path: Path) -> None:
    state = _state({"42": _pr(42, mergeable="CONFLICTING")})
    state["issues"]["99"] = {
        "state": "OPEN",
        "labels": [{"name": "agent:needs-human"}],
    }
    harness = Harness(tmp_path, state)
    assert harness.run().returncode == 0
    assert "agent:needs-human" in _issue_labels(harness.read_state(), "99")


def test_lookup_error_skips_pr_without_mutating(tmp_path: Path) -> None:
    state = _state()
    state["fail"] = [{"contains": ["check-runs"], "message": "boom"}]
    harness = Harness(tmp_path, state)
    proc = harness.run()
    assert proc.returncode == 0
    assert "boom" in proc.stderr
    after = harness.read_state()
    assert "agent:needs-human" in _pr_labels(after)
    assert "agent:needs-human" in _issue_labels(after)
    assert after["prs"]["42"]["comments"] == []
    assert not any(
        call[:2] in (["pr", "edit"], ["issue", "edit"], ["pr", "comment"])
        for call in harness.calls()
    )


def test_dry_run_prints_plan_without_mutating(tmp_path: Path) -> None:
    harness = Harness(tmp_path, _state())
    proc = harness.run("--dry-run")
    assert proc.returncode == 0, proc.stderr
    assert "dry-run" in proc.stdout
    assert "agent:needs-human" in proc.stdout
    state = harness.read_state()
    assert "agent:needs-human" in _pr_labels(state)
    assert "agent:needs-human" in _issue_labels(state)
    assert state["prs"]["42"]["comments"] == []
    assert not any(
        call[:2] in (["pr", "edit"], ["issue", "edit"], ["pr", "comment"])
        for call in harness.calls()
    )


def test_mutate_token_used_for_mutations_and_pr_label_removed_last(tmp_path: Path) -> None:
    harness = Harness(tmp_path, _state())
    proc = harness.run(mutate_token="pat-token")
    assert proc.returncode == 0, proc.stderr
    calls = harness.token_calls()
    mutation_calls = (["issue", "edit"], ["pr", "comment"], ["pr", "edit"])
    mutations = [c for c in calls if c["args"][:2] in mutation_calls]
    assert [c["args"][:2] for c in mutations] == [
        ["issue", "edit"],
        ["pr", "comment"],
        ["pr", "edit"],
    ]
    assert all(c["token"] == "pat-token" for c in mutations)
    reads = [c for c in calls if c not in mutations]
    assert reads and all(c["token"] == "test-token" for c in reads)


def test_mutation_failure_keeps_pr_label_for_retry(tmp_path: Path) -> None:
    # Failure on issue edit: PR label stays, retry completes everything exactly once.
    state = _state()
    state["fail"] = [{"contains": ["issue", "edit"], "message": "issue boom"}]
    harness = Harness(tmp_path / "issue", state)
    first = harness.run()
    assert first.returncode == 0
    assert "issue boom" in first.stderr
    after = harness.read_state()
    assert "agent:needs-human" in _pr_labels(after)
    assert "agent:needs-human" in _issue_labels(after)
    assert after["prs"]["42"]["comments"] == []

    after["fail"] = []
    harness.state = after
    harness.write_state()
    second = harness.run()
    assert second.returncode == 0, second.stderr
    final = harness.read_state()
    assert "agent:needs-human" not in _pr_labels(final)
    assert "agent:needs-human" not in _issue_labels(final)
    assert len(final["prs"]["42"]["comments"]) == 1

    # Failure on comment: issue label already cleared, PR label stays for retry; retry does
    # not duplicate the comment.
    state = _state()
    state["fail"] = [{"contains": ["comment", "--body"], "message": "comment boom"}]
    harness = Harness(tmp_path / "comment", state)
    first = harness.run()
    assert first.returncode == 0
    assert "comment boom" in first.stderr
    after = harness.read_state()
    assert "agent:needs-human" in _pr_labels(after)
    assert "agent:needs-human" not in _issue_labels(after)
    assert after["prs"]["42"]["comments"] == []

    after["fail"] = []
    harness.state = after
    harness.write_state()
    assert harness.run().returncode == 0
    final = harness.read_state()
    assert "agent:needs-human" not in _pr_labels(final)
    assert len(final["prs"]["42"]["comments"]) == 1


def test_workflow_declares_statuses_read_and_mutation_token() -> None:
    workflow = (ROOT / ".github" / "workflows" / "recover.yml").read_text(encoding="utf-8")
    assert "statuses: read" in workflow
    assert "checks: read" in workflow
    assert "RECOVER_MUTATE_TOKEN: ${{ secrets.AGENT_PUSH_TOKEN }}" in workflow
    assert "GH_TOKEN: ${{ github.token }}" in workflow


def test_skipped_draft_check_duplicates_do_not_block_recovery(tmp_path: Path) -> None:
    state = _state()
    state["checks"][HEAD_SHA]["check_runs"].extend(
        {"name": name, "status": "completed", "conclusion": "skipped"}
        for name in REQUIRED_CHECKS
    )
    harness = Harness(tmp_path, state)
    proc = harness.run()
    assert proc.returncode == 0, proc.stderr
    recovered = harness.read_state()
    assert "agent:needs-human" not in _pr_labels(recovered)
    assert len(recovered["prs"]["42"]["comments"]) == 1


def test_all_skipped_required_checks_still_block_recovery(tmp_path: Path) -> None:
    state = _state()
    state["checks"][HEAD_SHA]["check_runs"] = [
        {"name": name, "status": "completed", "conclusion": "skipped"}
        for name in REQUIRED_CHECKS
    ]
    harness = Harness(tmp_path, state)
    proc = harness.run()
    assert proc.returncode == 0, proc.stderr
    blocked = harness.read_state()
    assert "agent:needs-human" in _pr_labels(blocked)
    assert blocked["prs"]["42"]["comments"] == []
