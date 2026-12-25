"""Behavioral tests for stale-run skipping and stale-branch push recovery in fix-checks.sh."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "fix-checks.sh"

GH_STUB = """#!/usr/bin/env bash
set -euo pipefail
case "${1:-} ${2:-}" in
  "pr view")
    if [[ " $* " == *" --json comments "* ]]; then
      printf '{"comments":[]}\\n'
    else
      cat "$STUB_PR_JSON"
    fi
    ;;
  "pr comment"|"pr edit")
    printf '%s\\n' "$*" >> "$GH_LOG"
    prev=""
    for arg in "$@"; do
      if [[ "$prev" == "--body-file" && -f "$arg" ]]; then
        cat "$arg" >> "$GH_LOG"
      fi
      prev="$arg"
    done
    ;;
  "pr list")
    printf ''
    ;;
  "api "*)
    printf '[]\\n'
    ;;
  "auth setup-git")
    ;;
  "run view")
    printf 'fake log\\n'
    ;;
  *)
    printf 'unexpected gh invocation: %s\\n' "$*" >&2
    exit 1
    ;;
esac
"""

AGENT_STUB = """#!/usr/bin/env bash
set -euo pipefail
printf 'stub fixer summary\\n'
printf 'fixed\\n' > fix.txt
"""

MAKE_STUB = """#!/usr/bin/env bash
set -euo pipefail
if [[ -n "${STUB_MAKE_COUNT_FILE:-}" ]]; then
  printf 'x\\n' >> "$STUB_MAKE_COUNT_FILE"
fi
if [[ -n "${STUB_CONCURRENT_REPO:-}" && ! -f "${STUB_CONCURRENT_MARKER:-/nonexistent}" ]]; then
  touch "$STUB_CONCURRENT_MARKER"
  printf 'concurrent change\\n' > "$STUB_CONCURRENT_REPO/concurrent.txt"
  git -C "$STUB_CONCURRENT_REPO" add concurrent.txt
  git -C "$STUB_CONCURRENT_REPO" commit -q -m "Concurrent push while fixer runs"
  git -C "$STUB_CONCURRENT_REPO" push -q origin HEAD:agent/issue-7
fi
if [[ -n "${STUB_CONFLICT_REPO:-}" && ! -f "${STUB_CONFLICT_MARKER:-/nonexistent}" ]]; then
  touch "$STUB_CONFLICT_MARKER"
  printf 'conflicting remote change\\n' > "$STUB_CONFLICT_REPO/fix.txt"
  git -C "$STUB_CONFLICT_REPO" add fix.txt
  git -C "$STUB_CONFLICT_REPO" commit -q -m "Conflicting concurrent push while fixer runs"
  git -C "$STUB_CONFLICT_REPO" push -q origin HEAD:agent/issue-7
fi
exit 0
"""

GIT_STUB = """#!/usr/bin/env bash
set -euo pipefail
REAL_GIT="__REAL_GIT__"
if [[ "${1:-}" == "push" ]]; then
  if [[ -n "${STUB_REJECT_ALWAYS:-}" ]]; then
    printf 'simulated push rejection\\n' >&2
    exit 1
  fi
  if [[ -n "${STUB_REJECT_ONCE_REPO:-}" && ! -f "${STUB_REJECT_ONCE_MARKER:-/nonexistent}" ]]; then
    touch "$STUB_REJECT_ONCE_MARKER"
    printf 'rejected change\\n' > "$STUB_REJECT_ONCE_REPO/rejected.txt"
    "$REAL_GIT" -C "$STUB_REJECT_ONCE_REPO" add rejected.txt
    "$REAL_GIT" -C "$STUB_REJECT_ONCE_REPO" commit -q -m "Move branch between fetch and push"
    "$REAL_GIT" -C "$STUB_REJECT_ONCE_REPO" push -q origin HEAD:agent/issue-7
  fi
fi
exec "$REAL_GIT" "$@"
"""


def _write_exec(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _git(cwd: Path, *args: str, env: dict[str, str]) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _setup_repo(tmp_path: Path) -> dict[str, object]:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)

    scripts = seed / ".github" / "scripts"
    scripts.mkdir(parents=True)
    (seed / ".github" / "agent").mkdir(parents=True)
    (seed / "frontend").mkdir()
    (seed / "frontend" / ".keep").write_text("", encoding="utf-8")
    (seed / ".github" / "agent" / "fix-prompt.md").write_text(
        "Fix ${PR_NUMBER} / ${ISSUE_NUMBER} (${PHASE}).\n", encoding="utf-8"
    )
    (scripts / "fix-checks.sh").write_text(SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    (scripts / "fix-checks.sh").chmod(0o755)
    _write_exec(scripts / "agent-run.sh", AGENT_STUB)

    base_env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"FORCE", "FAILED_SHA", "FAILED_RUN_ID", "FAILED_WORKFLOW", "HEAD_BRANCH"}
    }
    base_env.update(
        {
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
    )
    _git(seed, "add", "-A", env=base_env)
    _git(seed, "commit", "-q", "-m", "seed", env=base_env)
    _git(seed, "remote", "add", "origin", str(remote), env=base_env)
    _git(seed, "push", "-q", "origin", "main", env=base_env)
    _git(seed, "checkout", "-q", "-b", "agent/issue-7", env=base_env)
    _git(seed, "push", "-q", "origin", "agent/issue-7", env=base_env)
    branch_sha = _git(seed, "rev-parse", "HEAD", env=base_env)

    work = tmp_path / "work"
    subprocess.run(
        ["git", "clone", "-q", "--branch", "agent/issue-7", str(remote), str(work)], check=True
    )
    concurrent = tmp_path / "concurrent"
    subprocess.run(
        ["git", "clone", "-q", "--branch", "agent/issue-7", str(remote), str(concurrent)],
        check=True,
    )
    for clone in (work, concurrent):
        _git(clone, "config", "user.name", "Test", env=base_env)
        _git(clone, "config", "user.email", "test@example.com", env=base_env)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_exec(bin_dir / "gh", GH_STUB)
    _write_exec(bin_dir / "make", MAKE_STUB)
    _write_exec(bin_dir / "npm", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(bin_dir / "uv", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(bin_dir / "sleep", "#!/usr/bin/env bash\nexit 0\n")
    real_git = shutil.which("git")
    assert real_git is not None
    _write_exec(bin_dir / "git", GIT_STUB.replace("__REAL_GIT__", real_git))

    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(
        f'[url "{remote}"]\n\tinsteadOf = https://github.com/sooflee/homebar.git\n',
        encoding="utf-8",
    )
    pr_json = tmp_path / "pr.json"
    pr_json.write_text(
        json.dumps(
            {
                "state": "OPEN",
                "headRefName": "agent/issue-7",
                "headRefOid": branch_sha,
                "isCrossRepository": False,
                "body": "Closes #7",
                "labels": [],
            }
        ),
        encoding="utf-8",
    )
    return {
        "remote": remote,
        "work": work,
        "concurrent": concurrent,
        "bin": bin_dir,
        "gitconfig": gitconfig,
        "pr_json": pr_json,
        "branch_sha": branch_sha,
        "env": base_env,
    }


def _run_fix_checks(
    ctx: dict[str, object], tmp_path: Path, extra: dict[str, str]
) -> subprocess.CompletedProcess:
    env = {
        **ctx["env"],
        "PATH": f"{ctx['bin']}:{os.environ['PATH']}",
        "GIT_CONFIG_GLOBAL": str(ctx["gitconfig"]),
        "GITHUB_REPOSITORY": "sooflee/homebar",
        "GH_TOKEN": "test-gh",
        "PUSH_TOKEN": "test-push",
        "PR_NUMBER": "42",
        "STUB_PR_JSON": str(ctx["pr_json"]),
        "GH_LOG": str(tmp_path / "gh.log"),
        **extra,
    }
    return subprocess.run(
        ["bash", str(ctx["work"] / ".github/scripts/fix-checks.sh")],
        cwd=ctx["work"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_stale_fix_run_skips_when_branch_head_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Conflict repair runs `make check` with FORCE=1 in its workflow env; the test harness
    # must not inherit it or the stale-run guard is bypassed and conflict repair always fails.
    monkeypatch.setenv("FORCE", "1")
    ctx = _setup_repo(tmp_path)
    result = _run_fix_checks(
        ctx, tmp_path, {"FAILED_SHA": "0" * 40, "FAILED_WORKFLOW": "Review"}
    )
    assert result.returncode == 0, result.stderr
    assert "skipping stale fix" in result.stdout
    assert not (tmp_path / "gh.log").exists()


def test_fix_checks_rebases_and_pushes_when_branch_moves_concurrently(
    tmp_path: Path,
) -> None:
    ctx = _setup_repo(tmp_path)
    result = _run_fix_checks(
        ctx,
        tmp_path,
        {
            "FAILED_SHA": ctx["branch_sha"],
            "FAILED_WORKFLOW": "Review",
            "STUB_CONCURRENT_REPO": str(ctx["concurrent"]),
            "STUB_CONCURRENT_MARKER": str(tmp_path / "concurrent.done"),
        },
    )
    assert result.returncode == 0, result.stderr
    assert "origin/agent/issue-7 moved during fix" in result.stdout
    assert "re-running verification after rebase" in result.stdout
    assert "fix: pushed" in result.stdout
    files = _git(
        ctx["work"], "ls-tree", "-r", "--name-only", "origin/agent/issue-7", env=ctx["env"]
    )
    assert "fix.txt" in files and "concurrent.txt" in files
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "pr comment 42" in log


def test_fix_checks_retries_push_rejected_between_fetch_and_push(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    make_count = tmp_path / "make.count"
    result = _run_fix_checks(
        ctx,
        tmp_path,
        {
            "FAILED_SHA": ctx["branch_sha"],
            "FAILED_WORKFLOW": "Review",
            "STUB_REJECT_ONCE_REPO": str(ctx["concurrent"]),
            "STUB_REJECT_ONCE_MARKER": str(tmp_path / "reject-once.done"),
            "STUB_MAKE_COUNT_FILE": str(make_count),
        },
    )
    assert result.returncode == 0, result.stderr
    assert "push attempt 1 rejected" in result.stdout
    assert "re-running verification after rebase" in result.stdout
    assert "fix: pushed" in result.stdout
    assert len(make_count.read_text(encoding="utf-8").splitlines()) >= 2
    files = _git(
        ctx["work"], "ls-tree", "-r", "--name-only", "origin/agent/issue-7", env=ctx["env"]
    )
    assert "fix.txt" in files and "rejected.txt" in files


def test_fix_checks_flags_human_when_rebase_conflicts(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    result = _run_fix_checks(
        ctx,
        tmp_path,
        {
            "FAILED_SHA": ctx["branch_sha"],
            "FAILED_WORKFLOW": "Review",
            "STUB_CONFLICT_REPO": str(ctx["concurrent"]),
            "STUB_CONFLICT_MARKER": str(tmp_path / "conflict.done"),
        },
    )
    assert result.returncode == 0, result.stderr
    assert "rebase onto origin/agent/issue-7 conflicted" in result.stdout
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "push to agent/issue-7 was rejected after retries" in log
    assert "agent:needs-human" in log
    remote_fix = _git(
        ctx["work"], "show", "origin/agent/issue-7:fix.txt", env=ctx["env"]
    )
    assert remote_fix == "conflicting remote change"


def test_fix_checks_flags_human_when_pushes_keep_being_rejected(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    result = _run_fix_checks(
        ctx,
        tmp_path,
        {
            "FAILED_SHA": ctx["branch_sha"],
            "FAILED_WORKFLOW": "Review",
            "STUB_REJECT_ALWAYS": "1",
        },
    )
    assert result.returncode == 0, result.stderr
    assert "push attempt 3 rejected" in result.stdout
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "push to agent/issue-7 was rejected after retries" in log
    assert "agent:needs-human" in log
