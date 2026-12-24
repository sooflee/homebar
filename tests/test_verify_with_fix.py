"""Build-phase verify-with-fix: invalid agent-result JSON must reach the fixer agent log."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "verify-with-fix.sh"
BUILD_WORKFLOW = ROOT / ".github" / "workflows" / "build.yml"

VALID_RESULT = {
    "summary": "ok",
    "test_command": "",
    "test_files": [],
    "e2e_command": "",
    "ui_validation": "",
    "screenshots": [],
    "risk": "low",
    "goal_conflicts": [],
    "primitives": [],
    "friction": [],
}


def _write_executable(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def test_invalid_agent_result_json_is_handed_to_fixer_agent(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    scripts = repo / ".github" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy2(SCRIPT, scripts / "verify-with-fix.sh")
    _write_executable(
        scripts / "repro-gate.sh", "#!/usr/bin/env bash\nexit 0\n"
    )
    (repo / ".github" / "agent").mkdir(parents=True)
    (repo / ".github" / "agent" / "fix-prompt.md").write_text(
        "phase=${PHASE} issue=${ISSUE_NUMBER} pr=${PR_NUMBER}\n", encoding="utf-8"
    )

    result_file = tmp_path / "agent-result.json"
    # Raw newline inside a JSON string: invalid JSON (control character).
    result_file.write_text('{"summary": "line one\nline two"}\n', encoding="utf-8")
    capture = tmp_path / "captured-prompt.txt"
    env_capture = tmp_path / "captured-env.txt"
    _write_executable(
        scripts / "agent-run.sh",
        f"""#!/usr/bin/env bash
cat "$1" > "{capture}"
printf 'GH_TOKEN=%s\\nGITHUB_TOKEN=%s\\nPUSH_TOKEN=%s\\n' \\
  "${{GH_TOKEN:-unset}}" "${{GITHUB_TOKEN:-unset}}" "${{PUSH_TOKEN:-unset}}" > "{env_capture}"
cat > "$AGENT_RESULT_FILE" <<'JSON'
{json.dumps(VALID_RESULT)}
JSON
echo "fixed result JSON"
""",
    )

    bin_dir = tmp_path / "bin"
    _write_executable(bin_dir / "make", "#!/usr/bin/env bash\nexit 0\n")
    context_file = tmp_path / "issue-context.md"
    context_file.write_text(
        "## Pre-fetched issue + spec context (harness)\n\nSpec text.\n",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env.update(
        {
            "ISSUE_NUMBER": "125",
            "AGENT_RESULT_FILE": str(result_file),
            "ISSUE_CONTEXT_FILE": str(context_file),
            "SHOT_DIR": str(tmp_path / "shots"),
            "REPRO_LOG": str(tmp_path / "repro.log"),
            "FIX_MAX_ATTEMPTS": "1",
        }
    )

    proc = subprocess.run(
        ["bash", str(scripts / "verify-with-fix.sh")],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert capture.is_file(), "fixer agent was not invoked for invalid result JSON"
    prompt = capture.read_text(encoding="utf-8")
    assert "## Pre-fetched issue + spec context (harness)" in prompt
    assert "Spec text." in prompt
    assert prompt.index("Spec text.") < prompt.index("## Failure context")
    assert "agent result JSON validation FAILED" in prompt
    assert "control characters" in prompt
    assert "GH_TOKEN=unset" in env_capture.read_text(encoding="utf-8")
    assert "GITHUB_TOKEN=unset" in env_capture.read_text(encoding="utf-8")
    assert "PUSH_TOKEN=unset" in env_capture.read_text(encoding="utf-8")
    assert json.loads(result_file.read_text(encoding="utf-8"))["summary"] == "ok"


def test_missing_issue_context_fails_closed_before_fixer(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    scripts = repo / ".github" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy2(SCRIPT, scripts / "verify-with-fix.sh")
    marker = tmp_path / "fixer-invoked"
    _write_executable(
        scripts / "agent-run.sh",
        f'#!/usr/bin/env bash\ntouch "{marker}"\n',
    )
    env = os.environ.copy()
    env.update(
        {
            "AGENT_RESULT_FILE": str(tmp_path / "agent-result.json"),
            "ISSUE_CONTEXT_FILE": str(tmp_path / "missing-context.md"),
            "FIX_MAX_ATTEMPTS": "1",
        }
    )
    proc = subprocess.run(
        ["bash", str(scripts / "verify-with-fix.sh")],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 1
    assert "missing prefetched issue context" in proc.stderr
    assert not marker.exists()


def test_build_workflow_defers_result_json_validation_to_verify_autofix() -> None:
    workflow = BUILD_WORKFLOW.read_text(encoding="utf-8")
    assert 'jq . "$AGENT_RESULT_FILE"' not in workflow
    assert "/tmp/harness/scripts/verify-with-fix.sh" in workflow


def test_verify_with_fix_runs_in_tokenless_jobs_with_artifact_context() -> None:
    from test_workflow_agent_safety import _jobs

    jobs = _jobs(BUILD_WORKFLOW.read_text(encoding="utf-8"))
    for name in ("verify", "verify_revision"):
        job = jobs[name]
        assert "GH_TOKEN" not in job
        assert "GITHUB_TOKEN" not in job
        assert "PUSH_TOKEN" not in job
        assert "bash /tmp/harness/scripts/verify-with-fix.sh" in job
        assert "name: issue-context" in job
        assert "name: harness" in job


REVIEW_LOOP = ROOT / ".github" / "scripts" / "review-loop.sh"
REVISION_PROMPT = ROOT / ".github" / "agent" / "revision-prompt.md"


def _review_loop_repo(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    repo = tmp_path / "repo"
    scripts = repo / ".github" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy2(REVIEW_LOOP, scripts / "review-loop.sh")
    (repo / ".github" / "agent").mkdir(parents=True)
    (repo / ".github" / "agent" / "revision-prompt.md").write_text(
        "PR ${PR_NUMBER} issue ${ISSUE_NUMBER}\n", encoding="utf-8"
    )
    paths = {
        "REVIEW_RESULT_FILE": str(tmp_path / "review-result.json"),
        "REVISION_PROMPT_FILE": str(tmp_path / "revision-prompt.md"),
        "REVISION_CONTEXT_FILE": str(tmp_path / "revision-context.md"),
        "REVISION_NEEDED_MARKER": str(tmp_path / "review-needs-revision"),
        "AGENT_RESULT_FILE": str(tmp_path / "agent-result.json"),
    }
    env = os.environ.copy()
    env.update(
        {
            "ISSUE_NUMBER": "161",
            "GITHUB_REPOSITORY": "owner/repo",
            "GH_TOKEN": "test-token",
            "PR_NUMBER": "172",
            "MAX_REVIEW_ROUNDS": "2",
            **paths,
        }
    )
    return scripts, env


def test_review_loop_clean_round_stops_without_revision_marker(tmp_path: Path) -> None:
    scripts, env = _review_loop_repo(tmp_path)
    _write_executable(scripts / "review-check.sh", "#!/usr/bin/env bash\nexit 0\n")

    proc = subprocess.run(
        ["bash", str(scripts / "review-loop.sh"), "review", "1"],
        env=env,
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Review clean on round 1" in proc.stdout
    assert not Path(env["REVISION_NEEDED_MARKER"]).exists()


def test_review_loop_needs_revision_writes_artifacts_and_marker(tmp_path: Path) -> None:
    scripts, env = _review_loop_repo(tmp_path)
    _write_executable(
        scripts / "review-check.sh",
        "#!/usr/bin/env bash\n"
        "printf '%s' '{\"verdict\":\"needs_revision\",\"findings\":[]}' "
        "> \"$REVIEW_RESULT_FILE\"\nexit 1\n",
    )
    _write_executable(scripts / "pr-context.sh", "#!/usr/bin/env bash\necho 'PR context'\n")
    _write_executable(scripts / "issue-context.sh", "#!/usr/bin/env bash\necho 'ISSUE context'\n")

    proc = subprocess.run(
        ["bash", str(scripts / "review-loop.sh"), "review", "1"],
        env=env,
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stderr
    marker = Path(env["REVISION_NEEDED_MARKER"])
    assert marker.read_text(encoding="utf-8") == "needs_revision\n"
    prompt = Path(env["REVISION_PROMPT_FILE"]).read_text(encoding="utf-8")
    assert "PR 172 issue 161" in prompt
    assert "## Reviewer findings (JSON)" in prompt
    assert '"needs_revision"' in prompt
    context = Path(env["REVISION_CONTEXT_FILE"]).read_text(encoding="utf-8")
    assert "PR context" in context and "ISSUE context" in context


def test_review_loop_fails_at_max_rounds(tmp_path: Path) -> None:
    scripts, env = _review_loop_repo(tmp_path)
    _write_executable(scripts / "review-check.sh", "#!/usr/bin/env bash\nexit 1\n")

    proc = subprocess.run(
        ["bash", str(scripts / "review-loop.sh"), "review", "2"],
        env=env,
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 1
    assert "still needs revision after 2 rounds" in proc.stderr
    assert not Path(env["REVISION_NEEDED_MARKER"]).exists()


def test_review_loop_revise_unsets_github_tokens_and_checks_result(tmp_path: Path) -> None:
    scripts, env = _review_loop_repo(tmp_path)
    Path(env["REVISION_PROMPT_FILE"]).write_text("fix the bug\n", encoding="utf-8")
    Path(env["REVISION_CONTEXT_FILE"]).write_text("fresh context\n", encoding="utf-8")
    capture = tmp_path / "captured-prompt.txt"
    env_capture = tmp_path / "captured-env.txt"
    _write_executable(
        scripts / "agent-run.sh",
        f"""#!/usr/bin/env bash
cat "$1" > "{capture}"
printf 'GH_TOKEN=%s\\nGITHUB_TOKEN=%s\\nPUSH_TOKEN=%s\\n' \\
  "${{GH_TOKEN:-unset}}" "${{GITHUB_TOKEN:-unset}}" "${{PUSH_TOKEN:-unset}}" > "{env_capture}"
printf '{{}}' > "$AGENT_RESULT_FILE"
""",
    )
    env.update({"GH_TOKEN": "secret", "GITHUB_TOKEN": "secret", "PUSH_TOKEN": "secret"})

    proc = subprocess.run(
        ["bash", str(scripts / "review-loop.sh"), "revise"],
        env=env,
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "fix the bug" in capture.read_text(encoding="utf-8")
    assert "fresh context" in capture.read_text(encoding="utf-8")
    env_text = env_capture.read_text(encoding="utf-8")
    assert "GH_TOKEN=unset" in env_text
    assert "GITHUB_TOKEN=unset" in env_text
    assert "PUSH_TOKEN=unset" in env_text

    _write_executable(scripts / "agent-run.sh", "#!/usr/bin/env bash\nexit 0\n")
    Path(env["AGENT_RESULT_FILE"]).unlink()
    proc = subprocess.run(
        ["bash", str(scripts / "review-loop.sh"), "revise"],
        env=env,
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 1
    assert "did not write" in proc.stderr
