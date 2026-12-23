"""Static safety checks: write agents get no GitHub tokens and use prefetched context (#155)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
SCRIPTS = ROOT / ".github" / "scripts"
AGENT_PROMPTS = ROOT / ".github" / "agent"

WRITE_STEPS = [
    "Implement spec with agent",
    "Verify build (make check + repro gate + Playwright; auto-fix up to 2)",
]


def _steps(text: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for line in text.splitlines():
        if re.match(r"^ {6}- ", line):
            if current is not None:
                blocks.append(current)
            current = [line]
        elif current is not None:
            if line.strip() and len(line) - len(line.lstrip()) < 6:
                blocks.append(current)
                current = None
            else:
                current.append(line)
    if current is not None:
        blocks.append(current)
    return blocks


def _step_block(blocks: list[list[str]], name: str) -> str:
    for block in blocks:
        for line in block:
            match = re.match(r"^\s*(?:-\s+)?name:\s*(.+?)\s*$", line)
            if match and match.group(1).strip().strip("\"'") == name:
                return "\n".join(block)
    raise AssertionError(f"step not found in workflow: {name!r}")


def _env_keys(block: str) -> set[str]:
    keys: set[str] = set()
    lines = block.splitlines()
    for index, line in enumerate(lines):
        header = re.match(r"^(\s*)env:\s*$", line)
        if not header:
            continue
        env_indent = len(header.group(1))
        for entry in lines[index + 1 :]:
            if not entry.strip():
                continue
            if len(entry) - len(entry.lstrip()) <= env_indent:
                break
            key_val = re.match(r"^\s*([A-Z][A-Z0-9_]*):", entry)
            if key_val:
                keys.add(key_val.group(1))
    return keys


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
    assert "/tmp/issue-context.md" in text
    assert text.index("/tmp/issue-context.md") < text.index("## Failure context")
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
