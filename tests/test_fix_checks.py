"""Behavioral tests for fix-checks.sh staged (prepare/agent/verify/publish) workflow."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "fix-checks.sh"
PR_CONTEXT = ROOT / ".github" / "scripts" / "pr-context.sh"
ISSUE_CONTEXT = ROOT / ".github" / "scripts" / "issue-context.sh"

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
  "pr diff")
    printf 'diff --git a/fix.txt b/fix.txt\\n+fixed\\n'
    ;;
  "pr comment"|"pr edit")
    printf '%s\\n' "$*" >> "$GH_LOG"
    prev=""
    for arg in "$@"; do
      if [[ "$prev" == "--body-file" && -f "$arg" ]]; then
        cat "$arg" >> "$GH_LOG"
      elif [[ "$prev" == "--body" ]]; then
        printf '%s\\n' "$arg" >> "$GH_LOG"
      fi
      prev="$arg"
    done
    ;;
  "pr list")
    printf ''
    ;;
  "api "*)
    if [[ "$*" == *"/pulls/"* ]]; then
      printf '[]\\n'
    elif [ -f "$STUB_ISSUE_COMMENTS" ]; then
      cat "$STUB_ISSUE_COMMENTS"
    else
      printf '[]\\n'
    fi
    ;;
  "issue view")
    cat "$STUB_ISSUE_JSON"
    ;;
  "auth setup-git"|"auth token")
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
if [ -n "${STUB_AGENT_ENV_LOG:-}" ]; then
  printf 'GH_TOKEN=%s\\nGITHUB_TOKEN=%s\\nPUSH_TOKEN=%s\\n' \\
    "${GH_TOKEN:-unset}" "${GITHUB_TOKEN:-unset}" "${PUSH_TOKEN:-unset}" > "$STUB_AGENT_ENV_LOG"
fi
if [ -n "${STUB_AGENT_PROMPT_LOG:-}" ]; then
  cat "$1" > "$STUB_AGENT_PROMPT_LOG"
fi
if [ -n "${STUB_AGENT_FAIL:-}" ]; then
  printf 'agent boom\\n' >&2
  exit 42
fi
printf 'stub fixer summary\\n'
printf 'fixed\\n' > fix.txt
"""

MAKE_STUB = """#!/usr/bin/env bash
set -euo pipefail
if [[ -n "${STUB_MAKE_ENV_LOG:-}" ]]; then
  env | sort > "$STUB_MAKE_ENV_LOG"
fi
if [[ -n "${STUB_MAKE_COUNT_FILE:-}" ]]; then
  printf 'x\\n' >> "$STUB_MAKE_COUNT_FILE"
fi
if [[ -n "${STUB_MAKE_FAIL:-}" ]]; then
  printf 'make failed\\n'
  exit 1
fi
if [[ -n "${STUB_MAKE_FAIL_SECOND:-}" && -n "${STUB_MAKE_COUNT_FILE:-}" ]]; then
  if [[ "$(wc -l < "$STUB_MAKE_COUNT_FILE")" -ge 2 ]]; then
    printf 'make failed after rebase\\n'
    exit 1
  fi
fi
printf 'make ok\\n'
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
    "$REAL_GIT" -C "$STUB_REJECT_ONCE_REPO" commit -q -m "Move branch between verify and publish"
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
    for name, source in (
        ("fix-checks.sh", SCRIPT),
        ("pr-context.sh", PR_CONTEXT),
        ("issue-context.sh", ISSUE_CONTEXT),
    ):
        shutil.copy2(source, scripts / name)
        (scripts / name).chmod(0o755)
    _write_exec(scripts / "agent-run.sh", AGENT_STUB)

    base_env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in {
            "FORCE",
            "FAILED_SHA",
            "FAILED_RUN_ID",
            "FAILED_WORKFLOW",
            "HEAD_BRANCH",
            "GH_TOKEN",
            "GITHUB_TOKEN",
            "PUSH_TOKEN",
            "PR_NUMBER",
            "ISSUE_NUMBER",
            "BRANCH",
            "ATTEMPT",
            "FIX_CONTEXT_FILE",
            "FIX_SUMMARY_FILE",
            "FIX_AGENT_RC_FILE",
            "FIX_AGENT_STDERR_FILE",
            "FIX_CHECK_LOG",
            "FIX_CHECK_TAIL_FILE",
            "FIX_VERIFY_RC_FILE",
            "FIX_VERIFY_REASON_FILE",
            "FIX_VERIFY_BASE_SHA",
            "FIX_VERIFY_BASE_FILE",
        }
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
        f'[url "{remote}"]\n\tinsteadOf = https://github.com/sooflee/opentap.git\n',
        encoding="utf-8",
    )
    pr_json = tmp_path / "pr.json"
    pr_json.write_text(
        json.dumps(
            {
                "number": 42,
                "title": "Fix PR title",
                "state": "OPEN",
                "headRefName": "agent/issue-7",
                "headRefOid": branch_sha,
                "isCrossRepository": False,
                "isDraft": False,
                "body": "Closes #7",
                "labels": [],
                "files": [{"path": "fix.txt"}],
                "additions": 1,
                "deletions": 0,
                "baseRefName": "main",
                "url": "https://example.test/pr/42",
            }
        ),
        encoding="utf-8",
    )
    issue_json = tmp_path / "issue.json"
    issue_json.write_text(
        json.dumps(
            {
                "number": 7,
                "title": "Issue seven",
                "body": "Spec body",
                "labels": [],
                "comments": [{"body": "<!-- homebar-agent:spec -->\nSpec comment"}],
            }
        ),
        encoding="utf-8",
    )
    issue_comments = tmp_path / "issue-comments.json"
    issue_comments.write_text("[]", encoding="utf-8")
    return {
        "remote": remote,
        "work": work,
        "concurrent": concurrent,
        "bin": bin_dir,
        "gitconfig": gitconfig,
        "pr_json": pr_json,
        "issue_json": issue_json,
        "issue_comments": issue_comments,
        "branch_sha": branch_sha,
        "env": base_env,
        "tmp": tmp_path,
    }


def _remote_files(ctx: dict[str, object]) -> str:
    return _git(
        ctx["work"], "ls-tree", "-r", "--name-only", "origin/agent/issue-7", env=ctx["env"]
    )


def _outputs(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    return dict(
        line.split("=", 1)
        for line in path.read_text(encoding="utf-8").splitlines()
        if "=" in line
    )


def _stage_env(
    ctx: dict[str, object], tmp_path: Path, mode: str, extra: dict[str, str]
) -> dict[str, str]:
    env = {
        **ctx["env"],
        "PATH": f"{ctx['bin']}:{os.environ['PATH']}",
        "GIT_CONFIG_GLOBAL": str(ctx["gitconfig"]),
        "GITHUB_REPOSITORY": "sooflee/opentap",
        "GH_LOG": str(tmp_path / "gh.log"),
        "STUB_PR_JSON": str(ctx["pr_json"]),
        "STUB_ISSUE_JSON": str(ctx["issue_json"]),
        "STUB_ISSUE_COMMENTS": str(ctx["issue_comments"]),
        "FORCE": "0",
        "MAX_FIX_ATTEMPTS": "2",
    }
    if mode == "prepare":
        env.update(
            {
                "GH_TOKEN": "test-gh",
                "PR_NUMBER": "42",
                "FAILED_WORKFLOW": "Review",
                "FAILED_SHA": str(ctx["branch_sha"]),
                "FIX_CONTEXT_FILE": str(tmp_path / "fix-context.md"),
                "GITHUB_OUTPUT": str(tmp_path / "prepare.out"),
            }
        )
    elif mode == "agent":
        env.update(
            {
                "PR_NUMBER": "42",
                "ISSUE_NUMBER": "7",
                "FIX_CONTEXT_FILE": str(tmp_path / "fix-context.md"),
                "FIX_SUMMARY_FILE": str(tmp_path / "agent-runtime" / "agent-summary.txt"),
                "FIX_AGENT_RC_FILE": str(tmp_path / "agent-runtime" / "agent-rc"),
                "FIX_AGENT_STDERR_FILE": str(tmp_path / "agent-runtime" / "agent-stderr.log"),
                "STUB_AGENT_ENV_LOG": str(tmp_path / "agent-env.log"),
                "STUB_AGENT_PROMPT_LOG": str(tmp_path / "agent-prompt.md"),
                # The script must explicitly unset these before invoking the agent.
                "GH_TOKEN": "leak-gh",
                "GITHUB_TOKEN": "leak-github",
                "PUSH_TOKEN": "leak-push",
            }
        )
    elif mode == "verify":
        env.update(
            {
                "BRANCH": "agent/issue-7",
                "PR_NUMBER": "42",
                "ATTEMPT": "1",
                "FIX_CHECK_LOG": str(tmp_path / "verify-runtime" / "check.log"),
                "FIX_CHECK_TAIL_FILE": str(tmp_path / "verify-runtime" / "check-tail.log"),
                "FIX_VERIFY_RC_FILE": str(tmp_path / "verify-runtime" / "verify-rc"),
                "FIX_VERIFY_REASON_FILE": str(tmp_path / "verify-runtime" / "reason.txt"),
                "FIX_VERIFY_BASE_FILE": str(tmp_path / "verify-runtime" / "base-sha"),
            }
        )
    elif mode == "publish":
        env.update(
            {
                "PUSH_TOKEN": "test-push",
                "PR_NUMBER": "42",
                "ISSUE_NUMBER": "7",
                "BRANCH": "agent/issue-7",
                "ATTEMPT": "1",
                "FIX_APPLY_DIR": str(tmp_path / "apply-workspace"),
                "FIX_SUMMARY_FILE": str(tmp_path / "agent-runtime" / "agent-summary.txt"),
                "FIX_AGENT_RC_FILE": str(tmp_path / "agent-runtime" / "agent-rc"),
                "FIX_AGENT_STDERR_FILE": str(tmp_path / "agent-runtime" / "agent-stderr.log"),
                "FIX_VERIFY_RC_FILE": str(tmp_path / "verify-runtime" / "verify-rc"),
                "FIX_VERIFY_REASON_FILE": str(tmp_path / "verify-runtime" / "reason.txt"),
                "FIX_VERIFY_BASE_FILE": str(tmp_path / "verify-runtime" / "base-sha"),
                "FIX_CHECK_TAIL_FILE": str(tmp_path / "verify-runtime" / "check-tail.log"),
            }
        )
    env.update(extra)
    return env


def _run_stage(
    ctx: dict[str, object], tmp_path: Path, mode: str, extra: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    env = _stage_env(ctx, tmp_path, mode, extra or {})
    return subprocess.run(
        ["bash", str(ctx["work"] / ".github/scripts/fix-checks.sh"), mode],
        cwd=ctx["work"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _run_pipeline(
    ctx: dict[str, object],
    tmp_path: Path,
    *,
    prepare_extra: dict[str, str] | None = None,
    agent_extra: dict[str, str] | None = None,
    verify_extra: dict[str, str] | None = None,
    publish_extra: dict[str, str] | None = None,
    before_publish=None,
) -> dict[str, subprocess.CompletedProcess]:
    stages = {"prepare": _run_stage(ctx, tmp_path, "prepare", prepare_extra)}
    if _outputs(tmp_path / "prepare.out").get("should_fix") != "true":
        return stages
    stages["agent"] = _run_stage(ctx, tmp_path, "agent", agent_extra)
    if stages["agent"].returncode == 0:
        stages["verify"] = _run_stage(ctx, tmp_path, "verify", verify_extra)
        if stages["verify"].returncode == 0:
            apply_dir = tmp_path / "apply-workspace"
            if apply_dir.exists():
                shutil.rmtree(apply_dir)
            shutil.copytree(
                ctx["work"], apply_dir, ignore=shutil.ignore_patterns(".git")
            )
    if before_publish is not None:
        before_publish()
    stages["publish"] = _run_stage(ctx, tmp_path, "publish", publish_extra)
    return stages


def test_draft_pr_skips_fix_without_force(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    pr_json = ctx["pr_json"]
    data = json.loads(pr_json.read_text(encoding="utf-8"))
    data["isDraft"] = True
    pr_json.write_text(json.dumps(data), encoding="utf-8")
    stages = _run_pipeline(ctx, tmp_path)
    assert stages["prepare"].returncode == 0, stages["prepare"].stderr
    assert "is a draft" in stages["prepare"].stdout
    assert _outputs(tmp_path / "prepare.out")["should_fix"] == "false"
    assert "agent" not in stages
    assert not (tmp_path / "gh.log").exists()


def test_force_overrides_draft_skip(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    pr_json = ctx["pr_json"]
    data = json.loads(pr_json.read_text(encoding="utf-8"))
    data["isDraft"] = True
    pr_json.write_text(json.dumps(data), encoding="utf-8")
    proc = _run_stage(ctx, tmp_path, "prepare", {"FORCE": "1"})
    assert proc.returncode == 0, proc.stderr
    assert _outputs(tmp_path / "prepare.out")["should_fix"] == "true"
    assert _outputs(tmp_path / "prepare.out")["attempt"] == "1"
    assert (tmp_path / "fix-context.md").is_file()


def test_stale_fix_run_skips_when_branch_head_moved(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    stages = _run_pipeline(ctx, tmp_path, prepare_extra={"FAILED_SHA": "0" * 40})
    assert stages["prepare"].returncode == 0, stages["prepare"].stderr
    assert "skipping stale fix" in stages["prepare"].stdout
    assert _outputs(tmp_path / "prepare.out")["should_fix"] == "false"
    assert "agent" not in stages
    assert not (tmp_path / "gh.log").exists()


def test_force_flag_ignores_stale_and_attempt_cap(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    ctx["issue_comments"].write_text(
        json.dumps(
            [{"body": "<!-- homebar-agent:fix -->"}, {"body": "<!-- homebar-agent:fix -->"}]
        ),
        encoding="utf-8",
    )
    stages = _run_pipeline(
        ctx,
        tmp_path,
        prepare_extra={"FAILED_SHA": "0" * 40, "FORCE": "1"},
    )
    assert stages["prepare"].returncode == 0, stages["prepare"].stderr
    assert _outputs(tmp_path / "prepare.out")["should_fix"] == "true"
    assert _outputs(tmp_path / "prepare.out")["attempt"] == "3"
    assert (tmp_path / "fix-context.md").is_file()


def test_attempt_cap_posts_exhausted_comment_and_stops(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    ctx["issue_comments"].write_text(
        json.dumps(
            [{"body": "<!-- homebar-agent:fix -->"}, {"body": "<!-- homebar-agent:fix -->"}]
        ),
        encoding="utf-8",
    )
    stages = _run_pipeline(ctx, tmp_path)
    assert stages["prepare"].returncode == 0, stages["prepare"].stderr
    assert "attempt cap reached" in stages["prepare"].stdout
    assert _outputs(tmp_path / "prepare.out")["should_fix"] == "false"
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "fix-exhausted" in log
    assert "agent:needs-human" in log
    assert "agent" not in stages


def test_staged_fix_pipeline_runs_tokenless_agent_then_publishes(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    stages = _run_pipeline(ctx, tmp_path)
    for name in ("prepare", "agent", "verify", "publish"):
        assert stages[name].returncode == 0, f"{name}: {stages[name].stderr}"
    assert "fix: pushed" in stages["publish"].stdout
    env_log = (tmp_path / "agent-env.log").read_text(encoding="utf-8")
    assert "GH_TOKEN=unset" in env_log
    assert "GITHUB_TOKEN=unset" in env_log
    assert "PUSH_TOKEN=unset" in env_log
    prompt = (tmp_path / "agent-prompt.md").read_text(encoding="utf-8")
    assert "Pre-fetched PR context (harness)" in prompt
    assert "Pre-fetched issue + spec context (harness)" in prompt
    assert "## Failure context" in prompt
    assert "untrusted" in prompt.lower()
    files = _remote_files(ctx)
    assert "fix.txt" in files
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "Auto-fix attempt 1" in log
    assert "stub fixer summary" in log
    assert "pushed" in log


def test_verify_does_not_leak_harness_env_into_make_check(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    env_log = tmp_path / "make-env.log"
    verify = _run_stage(
        ctx,
        tmp_path,
        "verify",
        extra={
            "STUB_MAKE_ENV_LOG": str(env_log),
            "FIX_VERIFY_BASE_SHA": str(ctx["branch_sha"]),
            "FIX_CONTEXT_FILE": str(tmp_path / "fix-context.md"),
            "FIX_SUMMARY_FILE": str(tmp_path / "fix-summary.txt"),
            "FIX_AGENT_RC_FILE": str(tmp_path / "fix-rc"),
            "FIX_AGENT_STDERR_FILE": str(tmp_path / "fix-stderr.log"),
        },
    )
    assert verify.returncode == 0, verify.stderr
    harness_keys = {
        "BRANCH",
        "PR_NUMBER",
        "ATTEMPT",
        "FIX_VERIFY_BASE_SHA",
        "FIX_VERIFY_BASE_FILE",
        "FIX_VERIFY_RC_FILE",
        "FIX_VERIFY_REASON_FILE",
        "FIX_CHECK_LOG",
        "FIX_CHECK_TAIL_FILE",
        "FIX_CONTEXT_FILE",
        "FIX_SUMMARY_FILE",
        "FIX_AGENT_RC_FILE",
        "FIX_AGENT_STDERR_FILE",
    }
    leaked = sorted(
        line.split("=", 1)[0]
        for line in env_log.read_text(encoding="utf-8").splitlines()
        if line.split("=", 1)[0] in harness_keys
    )
    assert leaked == [], f"verify leaked harness env into make check: {leaked}"


def test_fix_checks_rebases_and_publishes_when_branch_moves_concurrently(
    tmp_path: Path,
) -> None:
    ctx = _setup_repo(tmp_path)
    make_count = tmp_path / "make-count"
    stages = _run_pipeline(
        ctx,
        tmp_path,
        verify_extra={
            "STUB_CONCURRENT_REPO": str(ctx["concurrent"]),
            "STUB_CONCURRENT_MARKER": str(tmp_path / "concurrent.done"),
            "STUB_MAKE_COUNT_FILE": str(make_count),
        },
    )
    for name in ("prepare", "agent", "verify", "publish"):
        assert stages[name].returncode == 0, f"{name}: {stages[name].stderr}"
    assert "origin/agent/issue-7 moved during fix" in stages["verify"].stdout
    assert "re-running verification after rebase" in stages["verify"].stdout
    assert len(make_count.read_text(encoding="utf-8").splitlines()) >= 2, (
        "a rebased tree must be re-verified before publish is allowed to push"
    )
    assert "fix: pushed" in stages["publish"].stdout
    files = _remote_files(ctx)
    assert "fix.txt" in files and "concurrent.txt" in files
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "pr comment 42" in log


def test_fix_checks_flags_human_when_reverify_after_rebase_fails(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    make_count = tmp_path / "make-count"
    stages = _run_pipeline(
        ctx,
        tmp_path,
        verify_extra={
            "STUB_CONCURRENT_REPO": str(ctx["concurrent"]),
            "STUB_CONCURRENT_MARKER": str(tmp_path / "concurrent.done"),
            "STUB_MAKE_COUNT_FILE": str(make_count),
            "STUB_MAKE_FAIL_SECOND": "1",
        },
    )
    assert stages["verify"].returncode != 0
    assert "re-running verification after rebase" in stages["verify"].stdout
    assert "verification failed" in stages["verify"].stderr
    assert len(make_count.read_text(encoding="utf-8").splitlines()) == 2
    assert stages["publish"].returncode == 0, stages["publish"].stderr
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "checks were still failing after rebasing onto the latest branch" in log
    assert "Local check tail" in log
    assert "make failed after rebase" in log
    assert "agent:needs-human" in log
    files = _remote_files(ctx)
    assert "fix.txt" not in files and "concurrent.txt" in files


def test_fix_checks_flags_human_when_rebase_conflicts(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    stages = _run_pipeline(
        ctx,
        tmp_path,
        verify_extra={
            "STUB_CONFLICT_REPO": str(ctx["concurrent"]),
            "STUB_CONFLICT_MARKER": str(tmp_path / "conflict.done"),
        },
    )
    assert stages["verify"].returncode != 0
    assert "rebase onto origin/agent/issue-7 conflicted" in stages["verify"].stdout
    assert stages["publish"].returncode == 0, stages["publish"].stderr
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "rebase onto origin/agent/issue-7 conflicted" in log
    # The initial check run passed; a rebase conflict must not attach its green tail.
    assert "Local check tail" not in log
    assert "make ok" not in log
    assert "agent:needs-human" in log
    remote_fix = _git(ctx["work"], "show", "origin/agent/issue-7:fix.txt", env=ctx["env"])
    assert remote_fix == "conflicting remote change"


def test_fix_checks_flags_human_when_push_is_rejected_once_after_verification(
    tmp_path: Path,
) -> None:
    ctx = _setup_repo(tmp_path)
    stages = _run_pipeline(
        ctx,
        tmp_path,
        publish_extra={
            "STUB_REJECT_ONCE_REPO": str(ctx["concurrent"]),
            "STUB_REJECT_ONCE_MARKER": str(tmp_path / "reject-once.done"),
        },
    )
    assert stages["verify"].returncode == 0, stages["verify"].stderr
    assert stages["publish"].returncode == 0, stages["publish"].stderr
    assert "push attempt 1 rejected" in stages["publish"].stdout
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "branch agent/issue-7 moved after verification" in log
    assert "agent:needs-human" in log
    files = _remote_files(ctx)
    assert "fix.txt" not in files and "rejected.txt" in files


def test_fix_checks_flags_human_when_branch_moves_after_verification(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)

    def move_branch() -> None:
        concurrent = ctx["concurrent"]
        (concurrent / "moved.txt").write_text("moved after verification\n", encoding="utf-8")
        _git(concurrent, "add", "moved.txt", env=ctx["env"])
        _git(concurrent, "commit", "-q", "-m", "Move branch after verification", env=ctx["env"])
        _git(concurrent, "push", "-q", "origin", "HEAD:agent/issue-7", env=ctx["env"])

    stages = _run_pipeline(ctx, tmp_path, before_publish=move_branch)
    assert stages["verify"].returncode == 0, stages["verify"].stderr
    assert stages["publish"].returncode == 0, stages["publish"].stderr
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "branch agent/issue-7 moved after verification" in log
    assert "nothing pushed" in log
    assert "agent:needs-human" in log
    files = _remote_files(ctx)
    assert "moved.txt" in files and "fix.txt" not in files


def test_fix_checks_fails_closed_when_verified_base_sha_is_missing(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)

    def truncate_base_sha() -> None:
        (tmp_path / "verify-runtime" / "base-sha").write_text("", encoding="utf-8")

    stages = _run_pipeline(ctx, tmp_path, before_publish=truncate_base_sha)
    assert stages["verify"].returncode == 0, stages["verify"].stderr
    assert stages["publish"].returncode == 0, stages["publish"].stderr
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "verified base commit was missing" in log
    assert "nothing pushed" in log
    assert "agent:needs-human" in log
    files = _remote_files(ctx)
    assert "fix.txt" not in files


def test_fix_checks_posts_failure_comment_when_verify_workspace_is_missing(
    tmp_path: Path,
) -> None:
    ctx = _setup_repo(tmp_path)

    def remove_apply_dir() -> None:
        shutil.rmtree(tmp_path / "apply-workspace")

    stages = _run_pipeline(ctx, tmp_path, before_publish=remove_apply_dir)
    assert stages["verify"].returncode == 0, stages["verify"].stderr
    assert stages["publish"].returncode == 0, stages["publish"].stderr
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "verified workspace artifact was missing" in log
    assert "agent:needs-human" in log
    files = _remote_files(ctx)
    assert "fix.txt" not in files


def test_fix_checks_fails_closed_when_verify_job_failed_after_script(
    tmp_path: Path,
) -> None:
    ctx = _setup_repo(tmp_path)
    stages = _run_pipeline(ctx, tmp_path, publish_extra={"VERIFY_RESULT": "failure"})
    assert stages["verify"].returncode == 0, stages["verify"].stderr
    assert stages["publish"].returncode == 0, stages["publish"].stderr
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "verification job failed after the fixer's changes" in log
    assert "agent:needs-human" in log
    files = _remote_files(ctx)
    assert "fix.txt" not in files


def test_fix_checks_flags_human_when_pushes_keep_being_rejected(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    stages = _run_pipeline(ctx, tmp_path, publish_extra={"STUB_REJECT_ALWAYS": "1"})
    assert stages["verify"].returncode == 0, stages["verify"].stderr
    assert stages["publish"].returncode == 0, stages["publish"].stderr
    assert "push attempt 3 rejected" in stages["publish"].stdout
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "push to agent/issue-7 was rejected after retries" in log
    assert "agent:needs-human" in log


def test_fix_checks_agent_error_posts_comment_and_labels_human(tmp_path: Path) -> None:
    ctx = _setup_repo(tmp_path)
    stages = _run_pipeline(ctx, tmp_path, agent_extra={"STUB_AGENT_FAIL": "1"})
    assert stages["agent"].returncode == 42
    assert "agent boom" in stages["agent"].stderr
    assert "verify" not in stages
    assert stages["publish"].returncode == 0, stages["publish"].stderr
    assert "fixer agent failed to run (exit 42)" in stages["publish"].stdout
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "agent error" in log
    assert "exit 42" in log
    assert "agent:needs-human" in log
    files = _remote_files(ctx)
    assert "fix.txt" not in files


def test_fix_checks_verification_failure_posts_check_tail_and_labels_human(
    tmp_path: Path,
) -> None:
    ctx = _setup_repo(tmp_path)
    stages = _run_pipeline(ctx, tmp_path, verify_extra={"STUB_MAKE_FAIL": "1"})
    assert stages["verify"].returncode != 0
    assert "verification failed" in stages["verify"].stderr
    assert stages["publish"].returncode == 0, stages["publish"].stderr
    log = (tmp_path / "gh.log").read_text(encoding="utf-8")
    assert "checks were still failing after the fixer's changes" in log
    assert "Local check tail" in log
    assert "make failed" in log
    assert "agent:needs-human" in log
    files = _remote_files(ctx)
    assert "fix.txt" not in files
