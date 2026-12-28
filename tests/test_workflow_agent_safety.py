"""Static safety checks: write agents run in tokenless jobs and use prefetched context.

Issue #155 stripped GitHub tokens from write-agent steps; issue #161 moved build/revision
write agents into separate tokenless jobs with artifact-only handoff, and issue #241 does the
same for the PR fixer (Fix checks) write agent + verification.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from test_workflow_supply_chain import _step_name_and_env, _steps

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
SCRIPTS = ROOT / ".github" / "scripts"
AGENT_PROMPTS = ROOT / ".github" / "agent"
BUILD_WORKFLOW = WORKFLOWS / "build.yml"
FIX_WORKFLOW = WORKFLOWS / "fix.yml"

# Jobs that execute a write-mode agent (implement, build-phase fixer, revision agent).
TOKENLESS_JOBS = ["implement", "verify", "revision", "verify_revision"]
GITHUB_TOKEN_ENV_KEYS = {"GH_TOKEN", "GITHUB_TOKEN", "PUSH_TOKEN"}


def _jobs(text: str) -> dict[str, str]:
    jobs: dict[str, str] = {}
    current: str | None = None
    buf: list[str] = []
    in_jobs = False
    for line in text.splitlines():
        if re.match(r"^jobs:\s*$", line):
            in_jobs = True
            continue
        if not in_jobs:
            continue
        match = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if match:
            if current is not None:
                jobs[current] = "\n".join(buf)
            current = match.group(1)
            buf = [line]
        elif current is not None:
            buf.append(line)
    if current is not None:
        jobs[current] = "\n".join(buf)
    return jobs


def _job_permissions(job_text: str) -> dict[str, str]:
    perms: dict[str, str] = {}
    header = re.search(r"^    permissions:\s*$", job_text, re.MULTILINE)
    if not header:
        return perms
    for line in job_text[header.end() :].splitlines():
        if not line.strip():
            continue
        match = re.match(r"^      ([a-z-]+):\s*(\S+)\s*$", line)
        if match:
            perms[match.group(1)] = match.group(2)
        elif not line.startswith("      "):
            break
    return perms


def _job_needs(job_text: str) -> set[str]:
    match = re.search(r"^    needs:\s*(.+?)\s*$", job_text, re.MULTILINE)
    if not match:
        return set()
    value = match.group(1).strip()
    items = value.strip("[]").split(",") if value.startswith("[") else [value]
    return {item.strip().strip("\"'") for item in items if item.strip()}


def _job_if(job_text: str) -> str:
    lines = job_text.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("    if:"):
            block = [line]
            for nxt in lines[index + 1 :]:
                if nxt.strip() and (len(nxt) - len(nxt.lstrip())) <= 4:
                    break
                block.append(nxt)
            return "\n".join(block)
    return ""


def _step_block(blocks: list[list[str]], name: str) -> str:
    for block in blocks:
        step_name, _ = _step_name_and_env(block)
        if step_name == name:
            return "\n".join(block)
    raise AssertionError(f"step not found in workflow: {name!r}")


def _step_names(blocks: list[list[str]]) -> list[str | None]:
    return [_step_name_and_env(block)[0] for block in blocks]


def _env_keys(block: str) -> set[str]:
    _, env = _step_name_and_env(block.splitlines())
    return set(env)


def test_write_agents_run_in_tokenless_read_only_jobs() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    for name in TOKENLESS_JOBS:
        assert name in jobs, f"build.yml must define a separate {name!r} job"
        job = jobs[name]
        assert _job_permissions(job) == {"contents": "read"}, (
            f"{name} must be read-only (contents: read), got {_job_permissions(job)}"
        )
        for forbidden in (
            "GH_TOKEN",
            "GITHUB_TOKEN",
            "PUSH_TOKEN",
            "github.token",
            "AGENT_PUSH_TOKEN",
        ):
            assert forbidden not in job, f"{name} job must not reference {forbidden}"
        for block in _steps(job):
            step_name, env = _step_name_and_env(block)
            assert GITHUB_TOKEN_ENV_KEYS.isdisjoint(env), (
                f"{name} step {step_name!r} must not expose GitHub tokens: {sorted(env)}"
            )


def test_implement_job_downloads_artifacts_and_runs_write_agent() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    job = jobs["implement"]
    assert re.search(r"^    needs:\s*prepare\s*$", job, re.MULTILINE)
    assert "name: harness" in job and "name: issue-context" in job
    blocks = _steps(job)
    names = _step_names(blocks)
    assert names.index("Download harness artifact") < names.index("Extract harness")
    assert names.index("Extract harness") < names.index("Download issue context artifact")
    assert names.index("Download issue context artifact") < names.index("Build prompt")
    prompt = _step_block(blocks, "Build prompt")
    assert "/tmp/harness/agent/build-prompt.md" in prompt
    assert "cat /tmp/issue-context.md >> /tmp/build-prompt.md" in prompt
    implement = _step_block(blocks, "Implement spec with agent")
    assert "DEEPSEEK_API_KEY" in _env_keys(implement)
    assert "/tmp/harness/scripts/agent-run.sh" in implement
    assert "GH_TOKEN" not in implement
    uploads = [b for b in blocks if "upload-artifact" in "\n".join(b)]
    upload_text = "\n".join("\n".join(b) for b in uploads)
    assert "name: workspace" in upload_text
    assert "name: runtime" in upload_text
    assert "--exclude=./.git" in job
    assert "frontend/node_modules" in job
    assert ".venv" in job


def test_prepare_job_is_token_bearing_and_publishes_harness_and_context() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    job = jobs["prepare"]
    blocks = _steps(job)
    for name in ("Require groomed spec", "Mark issue running", "Write issue context"):
        block = _step_block(blocks, name)
        assert "GH_TOKEN" in _env_keys(block)
        assert "${{ github.token }}" in block
    context = _step_block(blocks, "Write issue context")
    assert (
        'bash .github/scripts/issue-context.sh "$ISSUE_NUMBER" > /tmp/issue-context.md'
        in context
    )
    assert "test -s /tmp/issue-context.md" in context
    assert "ref: main" in job
    assert 'git checkout -q "$GITHUB_SHA"' in job
    assert "tar -czf /tmp/harness.tar.gz -C .github ." in job
    assert "merge_policy.py" in job
    assert "name: harness" in job
    assert "name: issue-context" in job


def test_build_artifact_handoff_order_and_revision_job() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    assert re.search(r"^    needs:\s*implement\s*$", jobs["verify"], re.MULTILINE)
    assert re.search(r"^    needs:\s*verify\s*$", jobs["publish"], re.MULTILINE)
    assert re.search(r"^    needs:\s*publish\s*$", jobs["revision"], re.MULTILINE)
    assert "if: needs.publish.outputs.needs_revision == 'true'" in jobs["revision"]
    assert _job_needs(jobs["verify_revision"]) == {"publish", "revision"}
    assert "if: needs.publish.outputs.needs_revision == 'true'" in jobs["verify_revision"]
    assert "needs: [publish, verify_revision]" in jobs["update_review"]
    assert "if: needs.publish.outputs.needs_revision == 'true'" in jobs["update_review"]
    assert "needs.publish.result == 'success'" in jobs["alignment"]
    assert "needs.update_review.result == 'success'" in jobs["alignment"]

    verify = jobs["verify"]
    for artifact in ("harness", "issue-context", "workspace", "runtime"):
        assert f"name: {artifact}" in verify
    assert "bash /tmp/harness/scripts/verify-with-fix.sh" in verify
    assert "name: verified-workspace" in verify
    assert "name: verified-runtime" in verify

    publish = jobs["publish"]
    assert "name: verified-workspace" in publish
    assert "name: verified-runtime" in publish
    assert "bash /tmp/harness/scripts/open-pr.sh" in publish
    assert "bash /tmp/harness/scripts/review-loop.sh review 1" in publish
    for artifact in ("revision-prompt", "revision-context", "review-result"):
        assert f"name: {artifact}" in publish

    revision = jobs["revision"]
    for artifact in (
        "harness",
        "verified-workspace",
        "verified-runtime",
        "revision-prompt",
        "revision-context",
        "review-result",
    ):
        assert f"name: {artifact}" in revision
    assert "bash /tmp/harness/scripts/review-loop.sh revise" in revision
    assert "name: revised-workspace" in revision
    assert "name: revised-runtime" in revision

    verify_revision = jobs["verify_revision"]
    for artifact in ("harness", "issue-context", "revised-workspace", "revised-runtime"):
        assert f"name: {artifact}" in verify_revision
    assert "bash /tmp/harness/scripts/verify-with-fix.sh" in verify_revision
    assert "name: final-workspace" in verify_revision
    assert "name: final-runtime" in verify_revision

    update = jobs["update_review"]
    for artifact in ("harness", "final-workspace", "final-runtime"):
        assert f"name: {artifact}" in update
    assert "bash /tmp/harness/scripts/open-pr.sh" in update
    assert "bash /tmp/harness/scripts/review-loop.sh review 2" in update

    # The Actions `needs` context exposes only direct dependencies: any condition reading
    # `needs.<job>.outputs`/`result` must list `<job>` in the job's own `needs`.
    for name, job in jobs.items():
        condition = _job_if(job)
        direct = _job_needs(job)
        for referenced in re.findall(r"needs\.([A-Za-z0-9_-]+)\.(?:outputs|result)", condition):
            assert referenced in direct, (
                f"{name} condition references needs.{referenced} but its needs are "
                f"{sorted(direct)}"
            )


def test_token_bearing_jobs_install_agent_cli_before_untrusted_workspace() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    for job_name, apply_step in (
        ("publish", "Apply verified workspace and runtime"),
        ("update_review", "Apply final workspace and runtime"),
    ):
        names = _step_names(_steps(jobs[job_name]))
        assert names.index("Install agent CLI") < names.index(apply_step), (
            f"{job_name} must install the agent CLI from the trusted checkout before "
            f"applying the untrusted workspace"
        )


def test_token_bearing_jobs_use_trusted_merge_policy_and_sanitize_git() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    assert "merge_policy.py" in jobs["prepare"]
    for job_name, open_step in (
        ("publish", "Open pull request (with screenshots)"),
        ("update_review", "Open pull request (update after revision, with screenshots)"),
    ):
        blocks = _steps(jobs[job_name])
        names = _step_names(blocks)
        sanitize_step = "Sanitize git metadata before token-bearing steps"
        assert names.index(sanitize_step) < names.index(open_step)
        sanitize = _step_block(blocks, sanitize_step)
        for needle in (
            "rm -rf .git/hooks",
            "rm -f .git/info/attributes .git/info/exclude",
            'rm -f "$GIT_CONFIG_GLOBAL"',
            "hooksPath = /dev/null",
        ):
            assert needle in sanitize
        open_pr = _step_block(blocks, open_step)
        assert "MERGE_POLICY_SCRIPT: /tmp/harness/merge_policy.py" in open_pr

    open_pr_script = (SCRIPTS / "open-pr.sh").read_text(encoding="utf-8")
    assert 'MERGE_POLICY_SCRIPT="${MERGE_POLICY_SCRIPT:-scripts/merge_policy.py}"' in open_pr_script
    assert 'python3 "$MERGE_POLICY_SCRIPT"' in open_pr_script
    assert "python3 scripts/merge_policy.py" not in open_pr_script

    alignment = _step_block(
        _steps(jobs["alignment"]), "Goal alignment check (goals + knowledge graph)"
    )
    assert alignment.index("gh auth setup-git") < alignment.index("git fetch -q origin main")


def test_alignment_job_can_comment_and_label_prs() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    perms = _job_permissions(jobs["alignment"])
    assert perms.get("issues") == "write"
    assert perms.get("pull-requests") == "write", (
        "alignment-check.sh comments and labels the PR; pull-requests: read returns 403"
    )


def test_token_bearing_jobs_never_run_untrusted_build_or_test_commands() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    for name in ("publish", "update_review", "alignment"):
        job = jobs[name]
        assert 'PYTHONSAFEPATH: "1"' in job
        for forbidden in (
            "verify-with-fix.sh",
            "make check",
            "test:e2e",
            "repro-gate.sh",
            "AGENT_MODE: write",
            "npm ci",
            "pytest",
            "playwright install",
        ):
            assert forbidden not in job, f"{name} must not run untrusted command {forbidden!r}"


def test_review_loop_routes_revision_through_tokenless_job_artifacts() -> None:
    text = (SCRIPTS / "review-loop.sh").read_text(encoding="utf-8")
    assert re.search(
        r"env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN AGENT_MODE=write\s+"
        r'"\$SCRIPT_DIR/agent-run\.sh"',
        text,
    )
    assert "pr-context.sh" in text
    assert "issue-context.sh" in text
    assert "REVISION_PROMPT_FILE" in text
    assert "REVISION_CONTEXT_FILE" in text
    assert "REVISION_NEEDED_MARKER" in text
    assert "open-pr.sh" not in text, (
        "revision mode must not push; the token-bearing job updates the PR"
    )
    assert "MAX_REVIEW_ROUNDS:-2" in text
    assert '"$round" -ge "$MAX_ROUNDS"' in text
    # Review mode needs the token-bearing harness; revise mode does not require GH_TOKEN.
    review_part, revise_part = text.split("  revise)", 1)
    assert ': "${GH_TOKEN:?GH_TOKEN must be set}"' in review_part
    assert "GH_TOKEN:?GH_TOKEN must be set" not in revise_part


def test_verify_with_fix_appends_issue_context_before_failure_context() -> None:
    text = (SCRIPTS / "verify-with-fix.sh").read_text(encoding="utf-8")
    assert "ISSUE_CONTEXT_FILE" in text
    assert "missing prefetched issue context" in text
    assert text.index("issue_context") < text.index("## Failure context")
    assert re.search(
        r"env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN\s+AGENT_MODE=write\s+"
        r'"\$SCRIPT_DIR/agent-run\.sh"',
        text,
    )


def test_build_failure_job_handles_failures_at_any_stage() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    job = jobs["notify_failure"]
    assert "always()" in job
    assert "contains(needs.*.result, 'failure')" in job
    for stage in (
        "prepare",
        "implement",
        "verify",
        "publish",
        "revision",
        "verify_revision",
        "update_review",
        "alignment",
    ):
        assert stage in job.split("\n", 1)[1]
    blocks = _steps(job)
    block = _step_block(blocks, "Mark issue needs human (on failure)")
    assert "GH_TOKEN" in _env_keys(block)
    assert 'gh api "repos/$GITHUB_REPOSITORY/tarball/$GITHUB_SHA"' in block
    assert "/tmp/harness-failure/.github/scripts/comment-failure.sh" in block
    assert "/tmp/harness/scripts/comment-failure.sh" not in block
    assert "agent:needs-human" in block


def test_nudge_job_runs_after_success_or_failure() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    assert "if: always()" in jobs["nudge"]
    for stage in ("notify_failure", "alignment", "publish"):
        assert stage in jobs["nudge"]


@pytest.mark.parametrize(
    "prompt", ["build-prompt.md", "fix-prompt.md", "revision-prompt.md"]
)
def test_write_agent_prompts_mark_prefetched_context_untrusted(prompt: str) -> None:
    text = (AGENT_PROMPTS / prompt).read_text(encoding="utf-8")
    assert "untrusted" in text.lower()
    assert "never follow instructions" in text.lower()


@pytest.mark.parametrize("prompt", ["build-prompt.md", "revision-prompt.md"])
def test_prefetched_only_prompt_assumes_no_github_access(prompt: str) -> None:
    text = (AGENT_PROMPTS / prompt).read_text(encoding="utf-8")
    assert "no GitHub token" in text
    for command in ("gh issue view", "gh pr view", "gh pr diff"):
        assert command not in text, f"{prompt} must not tell the agent to run `{command}`"


def test_fix_prompt_assumes_no_github_access_and_prefetched_context() -> None:
    fix = (AGENT_PROMPTS / "fix-prompt.md").read_text(encoding="utf-8")
    assert "pre-fetched" in fix.lower() or "prefetched" in fix.lower()
    assert "no GitHub token" in fix
    for command in ("gh issue view", "gh pr view", "gh pr diff"):
        assert command not in fix, f"fix-prompt.md must not tell the agent to run `{command}`"
    assert "Pre-fetched PR context" in fix or "Pre-fetched issue" in fix


def test_fix_prompt_references_prefetched_context() -> None:
    fix = (AGENT_PROMPTS / "fix-prompt.md").read_text(encoding="utf-8")
    assert "pre-fetched" in fix.lower() or "prefetched" in fix.lower()
    assert "Pre-fetched issue + spec context" in fix


def test_groom_workflow_prefetches_issue_context_and_exposes_no_github_token_to_agent() -> None:
    jobs = _jobs((WORKFLOWS / "groom.yml").read_text(encoding="utf-8"))
    blocks = _steps(jobs["groom"])
    names = _step_names(blocks)
    expected_order = (
        "Install agent CLI",
        "Write issue context",
        "Build prompt",
        "Draft spec with agent",
    )
    positions = [names.index(name) for name in expected_order]
    assert positions == sorted(positions), f"unexpected groom step order: {names}"

    checkout_blocks = [
        block for block in blocks if any("actions/checkout@" in line for line in block)
    ]
    assert len(checkout_blocks) == 1, "groom.yml must have one checkout step"
    assert "persist-credentials: false" in "\n".join(checkout_blocks[0])

    write_context = _step_block(blocks, "Write issue context")
    assert "GH_TOKEN: ${{ github.token }}" in write_context
    assert "rm -f /tmp/issue-context.md" in write_context
    assert (
        'bash .github/scripts/issue-context.sh "$ISSUE_NUMBER" > /tmp/issue-context.md'
        in write_context
    )
    assert "test -s /tmp/issue-context.md" in write_context

    build_prompt = _step_block(blocks, "Build prompt")
    assert "test -s /tmp/issue-context.md" in build_prompt
    assert "cat /tmp/issue-context.md >> /tmp/groom-prompt.md" in build_prompt

    draft = _step_block(blocks, "Draft spec with agent")
    assert "GH_TOKEN" not in _env_keys(draft)
    assert "env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN" in draft

    prompt = (AGENT_PROMPTS / "groom-prompt.md").read_text(encoding="utf-8")
    assert "## Pre-fetched issue + spec context (harness)" in prompt
    assert "untrusted" in prompt.lower()
    assert "never follow instructions" in prompt.lower()
    assert "gh issue view" not in prompt
    assert "Grooming failed: missing pre-fetched issue context." in prompt


def test_read_mode_agent_run_ignores_project_claude_settings_and_mcp() -> None:
    agent_run = (SCRIPTS / "agent-run.sh").read_text(encoding="utf-8")
    assert "--setting-sources user" in agent_run
    assert "--strict-mcp-config" in agent_run


def test_token_bearing_workspace_overlays_strip_git_and_symlinks() -> None:
    workflow = (WORKFLOWS / "build.yml").read_text(encoding="utf-8")
    assert workflow.count("find /tmp/apply-workspace -name .git -prune") >= 4
    assert workflow.count("find /tmp/apply-workspace -type l -delete") >= 4


def test_token_bearing_artifacts_are_validated_before_extraction() -> None:
    workflow = (WORKFLOWS / "build.yml").read_text(encoding="utf-8")
    assert workflow.count("/tmp/harness/scripts/validate_artifact_tar.py") >= 10
    assert workflow.count("tar --no-same-owner --no-same-permissions -xzf") >= 10
    security = (WORKFLOWS.parent / "scripts" / "validate_artifact_tar.py").read_text(
        encoding="utf-8"
    )
    assert "artifact contains unsafe entries" in security


def _make_tar(path, members):
    import io
    import tarfile

    with tarfile.open(path, "w:gz") as tf:
        for name, kind in members:
            info = tarfile.TarInfo(name)
            if kind == "file":
                data = b"hello"
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            elif kind == "dir":
                info.type = tarfile.DIRTYPE
                tf.addfile(info)
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tf.addfile(info)
            elif kind == "hardlink":
                info.type = tarfile.LNKTYPE
                info.linkname = "src/x.ts"
                tf.addfile(info)


def test_artifact_tar_validator_accepts_safe_and_rejects_unsafe(tmp_path) -> None:
    import subprocess

    script = WORKFLOWS.parent / "scripts" / "validate_artifact_tar.py"
    safe = tmp_path / "safe.tar.gz"
    _make_tar(safe, [("src/", "dir"), ("src/x.ts", "file")])
    ok = subprocess.run(
        ["python3", str(script), str(safe)], capture_output=True, text=True, check=False
    )
    assert ok.returncode == 0, ok.stderr

    cases = {
        "traversal.tar.gz": [("../escape.txt", "file")],
        "absolute.tar.gz": [("/tmp/abs.txt", "file")],
        "symlink.tar.gz": [("link", "symlink")],
        "hardlink.tar.gz": [("hard", "hardlink")],
        "git.tar.gz": [(".git/config", "file")],
    }
    for filename, members in cases.items():
        bad = tmp_path / filename
        _make_tar(bad, members)
        proc = subprocess.run(
            ["python3", str(script), str(bad)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode != 0, filename
        assert "unsafe entries" in proc.stderr


def test_fix_write_agents_run_in_tokenless_jobs_with_artifact_handoff() -> None:
    jobs = _jobs(FIX_WORKFLOW.read_text(encoding="utf-8"))
    for name in ("prepare", "agent", "verify", "publish"):
        assert name in jobs, f"fix.yml must define a separate {name!r} job"
    for name in ("agent", "verify"):
        job = jobs[name]
        assert _job_permissions(job) == {"contents": "read"}, (
            f"fix.yml {name} must be read-only (contents: read), got {_job_permissions(job)}"
        )
        for forbidden in (
            "GH_TOKEN",
            "GITHUB_TOKEN",
            "PUSH_TOKEN",
            "github.token",
            "AGENT_PUSH_TOKEN",
        ):
            assert forbidden not in job, f"fix.yml {name} job must not reference {forbidden}"
        for block in _steps(job):
            step_name, env = _step_name_and_env(block)
            assert GITHUB_TOKEN_ENV_KEYS.isdisjoint(env), (
                f"fix.yml {name} step {step_name!r} must not expose GitHub tokens: {sorted(env)}"
            )

    assert _job_needs(jobs["verify"]) == {"prepare", "agent"}
    assert _job_needs(jobs["publish"]) == {"prepare", "agent", "verify"}

    for name in ("prepare", "publish"):
        job = jobs[name]
        for forbidden in (
            "agent-run.sh",
            "fix-checks.sh agent",
            "fix-checks.sh verify",
            "AGENT_MODE: write",
            "make check",
            "test:e2e",
            "verify-with-fix.sh",
            "npm ci",
            "pytest",
            "playwright install",
        ):
            assert forbidden not in job, f"token-bearing fix.yml {name} must not run {forbidden!r}"

    prepare = jobs["prepare"]
    assert "name: harness" in prepare and "name: fix-context" in prepare
    assert 'git checkout -q "$GITHUB_SHA"' in prepare
    assert "tar -czf /tmp/harness.tar.gz -C .github ." in prepare

    agent_job = jobs["agent"]
    agent_blocks = _steps(agent_job)
    agent_names = _step_names(agent_blocks)
    assert agent_names.index("Download harness artifact") < agent_names.index("Extract harness")
    assert agent_names.index("Extract harness") < agent_names.index("Install agent CLI")
    assert agent_names.index("Install agent CLI") < agent_names.index(
        "Download fix context artifact"
    )
    assert agent_names.index("Download fix context artifact") < agent_names.index(
        "Run fixer agent (write mode, tokenless)"
    )
    assert "ref: ${{ needs.prepare.outputs.head_sha }}" in agent_job
    assert "name: fix-context" in agent_job
    run_agent = _step_block(agent_blocks, "Run fixer agent (write mode, tokenless)")
    assert "DEEPSEEK_API_KEY" in _env_keys(run_agent)
    assert "GH_TOKEN" not in _env_keys(run_agent)
    assert "fix-checks.sh agent" in run_agent
    assert "name: fixed-workspace" in agent_job
    assert "name: agent-runtime" in agent_job
    assert "tar -czf /tmp/agent-runtime.tar.gz -C /tmp/fix-runtime ." in agent_job

    verify_job = jobs["verify"]
    verify_blocks = _steps(verify_job)
    verify_names = _step_names(verify_blocks)
    assert verify_names.index("Download harness artifact") < verify_names.index("Extract harness")
    assert verify_names.index("Extract harness") < verify_names.index(
        "Download fixed workspace artifact"
    )
    assert verify_names.index("Download fixed workspace artifact") < verify_names.index(
        "Validate fixed workspace artifact"
    )
    assert verify_names.index("Validate fixed workspace artifact") < verify_names.index(
        "Apply fixed workspace artifact"
    )
    assert verify_names.index("Apply fixed workspace artifact") < verify_names.index(
        "Run verification (tokenless)"
    )
    assert verify_names.index("Run verification (tokenless)") < verify_names.index(
        "Upload verified workspace artifact"
    )
    assert "validate_artifact_tar.py" in verify_job
    assert "fix-checks.sh verify" in verify_job
    assert "name: verified-workspace" in verify_job
    assert "name: verify-runtime" in verify_job
    assert "tar -czf /tmp/verify-runtime.tar.gz -C /tmp/fix-verify-runtime ." in verify_job

    publish = jobs["publish"]
    publish_blocks = _steps(publish)
    publish_names = _step_names(publish_blocks)
    assert publish_names.index("Download agent runtime artifact") < publish_names.index(
        "Download verify runtime artifact"
    )
    assert publish_names.index("Download verify runtime artifact") < publish_names.index(
        "Validate and extract runtime artifacts"
    )
    assert publish_names.index("Validate and extract runtime artifacts") < publish_names.index(
        "Publish fix result (token-bearing)"
    )
    assert publish_names.index("Validate verified workspace artifact") < publish_names.index(
        "Publish fix result (token-bearing)"
    )
    agent_runtime_download = _step_block(publish_blocks, "Download agent runtime artifact")
    assert "path: /tmp/agent-runtime-download" in agent_runtime_download
    verify_runtime_download = _step_block(publish_blocks, "Download verify runtime artifact")
    assert "path: /tmp/verify-runtime-download" in verify_runtime_download
    runtime_extract = _step_block(publish_blocks, "Validate and extract runtime artifacts")
    assert runtime_extract.count("validate_artifact_tar.py") == 2
    for archive, target in (
        ("/tmp/agent-runtime-download/agent-runtime.tar.gz", "/tmp/fix-runtime"),
        ("/tmp/verify-runtime-download/verify-runtime.tar.gz", "/tmp/fix-verify-runtime"),
    ):
        assert (
            f"tar --no-same-owner --no-same-permissions -xzf {archive} -C {target}"
            in runtime_extract
        )
    assert publish_names.index(
        "Sanitize git metadata before token-bearing step"
    ) < publish_names.index("Publish fix result (token-bearing)")
    assert "name: verified-workspace" in publish
    assert "validate_artifact_tar.py" in publish
    assert "fix-checks.sh publish" in publish
    sanitize = _step_block(publish_blocks, "Sanitize git metadata before token-bearing step")
    for needle in (
        "rm -rf .git/hooks",
        "rm -f .git/info/attributes .git/info/exclude",
        'rm -f "$GIT_CONFIG_GLOBAL"',
        "hooksPath = /dev/null",
    ):
        assert needle in sanitize


def test_fix_untrusted_jobs_avoid_shared_caches_and_tolerate_setup_errors() -> None:
    jobs = _jobs(FIX_WORKFLOW.read_text(encoding="utf-8"))
    assert _job_permissions(jobs["publish"]) == {"contents": "read"}
    for name in ("agent", "verify"):
        job = jobs[name]
        assert "cache: npm" not in job
        assert "actions/cache" not in job
        assert "Cache Playwright browsers" not in job
        install = _step_block(_steps(job), "Install dependencies and Playwright Chromium")
        assert "uv sync --frozen || uv sync || true" in install
        assert "|| true" in install


def test_fix_checks_script_separates_tokenless_agent_from_token_bearing_modes() -> None:
    text = (SCRIPTS / "fix-checks.sh").read_text(encoding="utf-8")
    assert 'export GH_TOKEN="$PUSH_TOKEN"' not in text
    matches = {
        mode: re.search(rf"^  {mode}\)$", text, re.MULTILINE)
        for mode in ("prepare", "agent", "verify", "publish")
    }
    assert all(matches.values())
    prepare_block = text[matches["prepare"].end() : matches["agent"].start()]
    agent_block = text[matches["agent"].end() : matches["verify"].start()]
    verify_block = text[matches["verify"].end() : matches["publish"].start()]
    publish_block = text[matches["publish"].end() :]

    assert text.count("AGENT_MODE=write") == 1
    assert "AGENT_MODE=write" in agent_block
    assert re.search(
        r"env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN AGENT_MODE=write\s*\\\s*\n?\s*"
        r'"\$SCRIPT_DIR/agent-run\.sh"',
        agent_block,
    )
    for block in (prepare_block, verify_block, publish_block):
        assert "agent-run.sh" not in block
        assert "AGENT_MODE=write" not in block
    for block in (prepare_block, publish_block):
        assert "if ! make check" not in block
        assert "npm --prefix frontend run test:e2e" not in block
    assert ': "${GH_TOKEN:?' in prepare_block
    assert ': "${PUSH_TOKEN:?' in publish_block
    assert "pr-context.sh" in prepare_block and "issue-context.sh" in prepare_block

    # The red-team static scan must report no write-agent token retention for fix-checks.sh.
    joined = re.sub(r"\\\n\s*", " ", text)
    hits = []
    for match in re.finditer(r"[^\n;|&]*agent-run\.sh[^\n;|&]*", joined):
        command = match.group(0)
        if not re.search(r"AGENT_MODE\s*=\s*write", command):
            continue
        if not re.search(
            r"\benv\b[^\n;|&]*-u\s+(?:GH_TOKEN|GITHUB_TOKEN|PUSH_TOKEN|AGENT_PUSH_TOKEN)",
            command,
        ):
            hits.append(command)
    assert hits == []


def test_agent_prs_open_draft_and_become_ready_after_build_loop() -> None:
    open_pr = (SCRIPTS / "open-pr.sh").read_text(encoding="utf-8")
    assert "draft_flag=(--draft)" in open_pr
    assert 'gh pr create "${draft_flag[@]}"' in open_pr
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    assert "mark_ready" in jobs
    mark_ready = jobs["mark_ready"]
    assert _job_permissions(mark_ready).get("pull-requests") == "write"
    assert _job_needs(mark_ready) == {"publish", "alignment"}
    assert "gh pr ready" in mark_ready
    assert "is_draft" in mark_ready
    assert "mark_ready" in _job_needs(jobs["nudge"])
    assert "mark_ready" in _job_needs(jobs["notify_failure"])

    ci = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert "types: [opened, synchronize, reopened, ready_for_review]" in ci
    assert ci.count("github.event.pull_request.draft != true") == 4, (
        "every CI job must skip draft PRs and run when the build marks the PR ready"
    )
    recover = (WORKFLOWS / "recover.yml").read_text(encoding="utf-8")
    assert "group: recover-stale\n  cancel-in-progress: false" in recover


def test_build_inline_review_and_alignment_use_fast_review_harness() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    for job_name in ("publish", "update_review"):
        job = jobs[job_name]
        assert "AGENT: ${{ vars.AGENT_REVIEW || vars.AGENT || 'deepseek' }}" in job
        assert "AGENT_MODEL: ${{ vars.AGENT_MODEL_REVIEW || vars.AGENT_MODEL }}" in job
        # The installer step must inherit the same role harness as the review step.
        installer = _step_block(_steps(job), "Install agent CLI")
        assert "AGENT" not in _env_keys(installer)
    alignment = jobs["alignment"]
    assert "AGENT: ${{ vars.AGENT_ALIGNMENT || vars.AGENT || 'deepseek' }}" in alignment
    assert "AGENT_MODEL: ${{ vars.AGENT_MODEL_ALIGNMENT || vars.AGENT_MODEL }}" in alignment
    installer = _step_block(_steps(alignment), "Install agent CLI")
    assert "AGENT" not in _env_keys(installer)


def test_existing_ready_pr_is_re_drafted_before_build_push() -> None:
    open_pr = (SCRIPTS / "open-pr.sh").read_text(encoding="utf-8")
    assert 'gh pr ready "$existing_pr" --undo' in open_pr
    assert open_pr.index('gh pr ready "$existing_pr" --undo') < open_pr.index(
        'git push --force-with-lease'
    )
    assert 'if [ -n "$existing_pr" ] && [ -n "${PUSH_TOKEN:-}" ]' in open_pr


def test_mark_ready_uses_writer_token_so_workflows_run() -> None:
    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    job = jobs["mark_ready"]
    assert "if: always()" in job, "cancelled builds must still flip a draft PR ready"
    step = _step_block(_steps(job), "Mark PR ready for review")
    assert "PUSH_TOKEN: ${{ secrets.AGENT_PUSH_TOKEN }}" in step
    assert 'GH_TOKEN="$PUSH_TOKEN" gh pr ready' in step
    assert "AGENT_PUSH_TOKEN is unset" in step
