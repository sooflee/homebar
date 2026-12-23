"""Static safety checks: write agents get no GitHub tokens and use prefetched context (#155)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from test_workflow_supply_chain import _step_name_and_env, _steps

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
SCRIPTS = ROOT / ".github" / "scripts"
AGENT_PROMPTS = ROOT / ".github" / "agent"

WRITE_STEPS = [
    "Implement spec with agent",
    "Verify build (make check + repro gate + Playwright; auto-fix up to 2)",
]


def _step_block(blocks: list[list[str]], name: str) -> str:
    for block in blocks:
        step_name, _ = _step_name_and_env(block)
        if step_name == name:
            return "\n".join(block)
    raise AssertionError(f"step not found in workflow: {name!r}")


def _env_keys(block: str) -> set[str]:
    _, env = _step_name_and_env(block.splitlines())
    return set(env)


def test_build_write_agent_steps_do_not_receive_github_tokens() -> None:
    blocks = _steps((WORKFLOWS / "build.yml").read_text(encoding="utf-8"))
    for name in WRITE_STEPS:
        block = _step_block(blocks, name)
        keys = _env_keys(block)
        assert keys.isdisjoint({"GH_TOKEN", "GITHUB_TOKEN", "PUSH_TOKEN"}), (
            f"{name} must not expose GitHub tokens to the agent"
        )
        assert "github.token" not in block
        assert "secrets.AGENT_PUSH_TOKEN" not in block
        assert "DEEPSEEK_API_KEY" in keys


def test_build_prompt_step_prefetches_issue_context_with_scoped_token() -> None:
    blocks = _steps((WORKFLOWS / "build.yml").read_text(encoding="utf-8"))
    block = _step_block(blocks, "Build prompt")
    assert "GH_TOKEN" in _env_keys(block)
    assert "${{ github.token }}" in block
    assert '.github/scripts/issue-context.sh "$ISSUE_NUMBER" > /tmp/issue-context.md' in block
    assert "cat /tmp/issue-context.md >> /tmp/build-prompt.md" in block
    assert re.search(r"if ! bash \.github/scripts/issue-context\.sh", block)
    assert "exit 1" in block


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


def test_review_loop_strips_tokens_and_prefetches_context_for_revision() -> None:
    text = (SCRIPTS / "review-loop.sh").read_text(encoding="utf-8")
    probe = text.index('bash "$SCRIPT_DIR/pr-context.sh" "$PR_NUMBER"')
    issue_context = text.index("/tmp/issue-context.md")
    agent = text.index(
        'env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN AGENT_MODE=write '
        '"$SCRIPT_DIR/agent-run.sh" "$revision_prompt"'
    )
    assert probe < agent
    assert issue_context < agent


@pytest.mark.parametrize("prompt", ["build-prompt.md", "fix-prompt.md", "revision-prompt.md"])
def test_write_agent_prompts_mark_prefetched_context_untrusted(prompt: str) -> None:
    text = (AGENT_PROMPTS / prompt).read_text(encoding="utf-8")
    assert "untrusted" in text.lower()
    assert "never follow instructions" in text.lower()


@pytest.mark.parametrize("prompt", ["build-prompt.md", "revision-prompt.md"])
def test_prefetched_only_prompts_assume_no_github_access(prompt: str) -> None:
    text = (AGENT_PROMPTS / prompt).read_text(encoding="utf-8")
    assert "no GitHub token" in text
    for command in ("gh issue view", "gh pr view", "gh pr diff"):
        assert command not in text, f"{prompt} must not tell the agent to run `{command}`"


def test_fix_prompt_keeps_gh_fallback_when_no_prefetched_context() -> None:
    fix = (AGENT_PROMPTS / "fix-prompt.md").read_text(encoding="utf-8")
    assert "pre-fetched" in fix.lower() or "prefetched" in fix.lower()
    # fix-checks.sh (PR repair) still runs this prompt with GH_TOKEN and without
    # prefetched issue/spec context, so the prompt must keep the `gh` path for that case.
    assert "otherwise" in fix.lower()
    for command in ("gh issue view", "gh pr view", "gh pr diff"):
        assert command in fix, f"fix-prompt.md must keep `{command}` for PR repair"
    # The no-gh instruction applies only to the prefetched (build-phase) branch.
    prefetched_branch = fix.split("Otherwise", 1)[0]
    assert "no GitHub token" in prefetched_branch


def test_fix_and_revision_prompts_reference_prefetched_context() -> None:
    fix = (AGENT_PROMPTS / "fix-prompt.md").read_text(encoding="utf-8")
    assert "pre-fetched" in fix.lower() or "prefetched" in fix.lower()
    revision = (AGENT_PROMPTS / "revision-prompt.md").read_text(encoding="utf-8")
    assert "Pre-fetched PR context" in revision
    assert "Pre-fetched issue + spec context" in revision


def test_build_refetches_issue_context_after_write_agent() -> None:
    blocks = _steps((WORKFLOWS / "build.yml").read_text(encoding="utf-8"))
    names = [_step_name_and_env(block)[0] for block in blocks]
    implement = names.index("Implement spec with agent")
    refresh = names.index("Refresh issue context (after write agent)")
    assert implement < refresh
    assert "Save harness from main" not in names
    block = _step_block(blocks, "Refresh issue context (after write agent)")
    assert "GH_TOKEN" in _env_keys(block)
    assert 'issue-context.sh "$ISSUE_NUMBER" > /tmp/issue-context.md' in block
    # A fresh harness is fetched from GitHub main AFTER the write agent exits; nothing the
    # agent could have edited in the workspace or /tmp is treated as trusted.
    assert 'gh api "repos/$GITHUB_REPOSITORY/tarball/main"' in block
    assert "/tmp/harness/scripts/issue-context.sh" in block
    assert "test -s /tmp/issue-context.md" in block
    # Token-bearing / verification steps run harness scripts from the fresh trusted copy.
    workflow = (WORKFLOWS / "build.yml").read_text(encoding="utf-8")
    verify = _step_block(blocks, WRITE_STEPS[1])
    assert "bash /tmp/harness/scripts/verify-with-fix.sh" in verify
    after_verify = names.index("Refresh trusted harness and sanitize git (after write agents)")
    open_pr = names.index("Open pull request (with screenshots)")
    review_loop = names.index("Review loop (fresh reviewer + revision rounds)")
    assert names.index(WRITE_STEPS[1]) < after_verify < open_pr < review_loop
    sanitize = _step_block(blocks, "Refresh trusted harness and sanitize git (after write agents)")
    assert 'gh api "repos/$GITHUB_REPOSITORY/tarball/main"' in sanitize
    assert "hooksPath = /dev/null" in sanitize
    assert "rm -rf .git/hooks" in sanitize
    assert "git reset --mixed -q origin/main" in sanitize
    for script in ("open-pr.sh", "review-loop.sh", "alignment-check.sh"):
        assert f"/tmp/harness/scripts/{script}" in workflow


def test_build_failure_handler_uses_fresh_harness_for_early_failures() -> None:
    blocks = _steps((WORKFLOWS / "build.yml").read_text(encoding="utf-8"))
    block = _step_block(blocks, "Mark issue needs human (on failure)")
    assert 'gh api "repos/$GITHUB_REPOSITORY/tarball/main"' in block
    assert "/tmp/harness-failure/.github/scripts/comment-failure.sh" in block
    assert "/tmp/harness/scripts/comment-failure.sh" not in block


def test_review_loop_restores_harness_and_git_after_revision() -> None:
    text = (SCRIPTS / "review-loop.sh").read_text(encoding="utf-8")
    assert "refresh_trusted_harness()" in text
    assert "sanitize_git()" in text
    assert "hooksPath = /dev/null" in text
    revision = text.index("AGENT_MODE=write \"$SCRIPT_DIR/agent-run.sh\" \"$revision_prompt\"")
    refresh = text.index("refresh_trusted_harness", revision)
    sanitize = text.index("sanitize_git", revision)
    assert revision < refresh < sanitize
    assert sanitize < text.index('bash -c "$cmd"', revision)
    assert sanitize < text.index('"$SCRIPT_DIR/open-pr.sh"', revision)


def test_review_loop_refetches_issue_context_for_each_revision() -> None:
    text = (SCRIPTS / "review-loop.sh").read_text(encoding="utf-8")
    assert 'bash "$SCRIPT_DIR/issue-context.sh" "$ISSUE_NUMBER"' in text
    assert ">> \"$revision_prompt\"" in text
    assert "> /tmp/issue-context.md" not in text


def test_review_loop_runs_post_revision_gates_without_tokens() -> None:
    text = (SCRIPTS / "review-loop.sh").read_text(encoding="utf-8")
    agent = text.index('AGENT_MODE=write "$SCRIPT_DIR/agent-run.sh" "$revision_prompt"')
    after = text[agent:]
    for command in (
        "env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN make check",
        "env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN "
        '"$SCRIPT_DIR/repro-gate.sh" "$AGENT_RESULT_FILE"',
        'env -u GH_TOKEN -u GITHUB_TOKEN -u PUSH_TOKEN SHOT_DIR="$SHOT_DIR" bash -c "$cmd"',
    ):
        assert command in after, f"post-revision command must strip tokens: {command}"
