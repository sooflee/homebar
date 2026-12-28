"""Supply-chain hardening checks for GitHub Actions workflows (issue #81).

Parses workflow text with stdlib only (no PyYAML) so the checks stay fast and dependency-free.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
INSTALL_SCRIPT = ROOT / ".github" / "scripts" / "install-agent-cli.sh"

AGENT_WORKFLOWS = [
    "alignment.yml",
    "build.yml",
    "conflict-repair.yml",
    "fix.yml",
    "groom.yml",
    "idea-scout.yml",
    "prod-audit.yml",
    "review.yml",
    "security-audit.yml",
    "ux-sim.yml",
    "user-sim.yml",
]

USES_RE = re.compile(r"^\s*(?:-\s+)?uses:\s*(.*)$")


def _steps(text: str) -> list[list[str]]:
    """Split a workflow into top-level job step blocks (indent 6 ``- ``)."""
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


def _step_name_and_env(block: list[str]) -> tuple[str | None, dict[str, str]]:
    name: str | None = None
    for line in block:
        match = re.match(r"^\s*(?:-\s+)?name:\s*(.+?)\s*$", line)
        if match:
            name = match.group(1).strip().strip("\"'")
            break

    env: dict[str, str] = {}
    for index, line in enumerate(block):
        header = re.match(r"^(\s*)env:\s*$", line)
        if not header:
            continue
        env_indent = len(header.group(1))
        for entry in block[index + 1 :]:
            if not entry.strip():
                continue
            entry_indent = len(entry) - len(entry.lstrip())
            if entry_indent <= env_indent:
                break
            key_val = re.match(r"^\s*([A-Z][A-Z0-9_]*):\s*(.*?)\s*$", entry)
            if key_val:
                env[key_val.group(1)] = key_val.group(2)
    return name, env


def _secret_env_by_step(path: Path) -> dict[str, set[str | None]]:
    result: dict[str, set[str | None]] = {}
    for block in _steps(path.read_text(encoding="utf-8")):
        name, env = _step_name_and_env(block)
        for key, value in env.items():
            if "secrets." in value or "github.token" in value:
                result.setdefault(key, set()).add(name)
    return result


def test_workflow_actions_pinned_to_full_sha() -> None:
    seen: dict[tuple[str, str], str] = {}
    uses_count = 0
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for raw in path.read_text(encoding="utf-8").splitlines():
            stripped = raw.strip()
            if stripped.startswith("#"):
                continue
            match = USES_RE.match(raw)
            if not match:
                continue
            uses_count += 1
            value = match.group(1).strip()
            ref, _, comment = value.partition("#")
            ref = ref.strip()
            comment = comment.strip()
            assert re.fullmatch(
                r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}", ref
            ), f"{path.name}: unpinned uses: {raw.strip()}"
            assert re.fullmatch(
                r"v\d+(?:\.\d+)*", comment
            ), f"{path.name}: missing '# vN' comment on uses: {raw.strip()}"
            repo, sha = ref.rsplit("@", 1)
            key = (repo, comment)
            if key in seen:
                assert seen[key] == sha, (
                    f"{path.name}: {repo} {comment} uses inconsistent SHAs"
                )
            seen[key] = sha
    assert uses_count > 0


def test_agent_cli_install_script_pinned_and_used() -> None:
    assert INSTALL_SCRIPT.is_file()
    assert os.access(INSTALL_SCRIPT, os.X_OK)

    for name in AGENT_WORKFLOWS:
        text = (WORKFLOWS / name).read_text(encoding="utf-8")
        assert "install-agent-cli.sh" in text, f"{name} does not use install-agent-cli.sh"
        assert not re.search(r"npm\s+install\s+-g", text), f"{name} has inline npm -g install"
        assert not re.search(
            r"curl\b[^\n]*\|\s*(?:ba)?sh", text
        ), f"{name} has a curl | bash installer"
        assert "opencode.ai/install" not in text, f"{name} has opencode curl installer"

    script = INSTALL_SCRIPT.read_text(encoding="utf-8")
    assert re.search(r"^set -euo pipefail$", script, re.MULTILINE), (
        "installer must fail fast on errors and pipeline failures"
    )
    versions: dict[str, str] = {}
    for const in ("CLAUDE_CODE_VERSION", "CODEX_VERSION", "OPENCODE_VERSION"):
        match = re.search(rf'^{const}="(\d+\.\d+\.\d+)"$', script, re.MULTILINE)
        assert match, f"{const} must be an exact X.Y.Z string constant"
        versions[const] = match.group(1)

    checksum_match = re.search(
        r'^OPENCODE_LINUX_X64_SHA256="([0-9a-f]{64})"$', script, re.MULTILINE
    )
    assert checksum_match, "OPENCODE_LINUX_X64_SHA256 must be a 64-char hex constant"
    opencode_sha = checksum_match.group(1)
    assert "opencode-ai@" not in script, "opencode must not come from the v1 npm package"
    assert (
        "https://github.com/anomalyco/opencode/releases/download/"
        "v${OPENCODE_VERSION}/opencode-linux-x64.tar.gz"
    ) in script
    assert "sha256sum -c -" in script
    assert "${OPENCODE_LINUX_X64_SHA256}" in script

    packages = {
        "claude": ("@anthropic-ai/claude-code", "CLAUDE_CODE_VERSION"),
        "deepseek": ("@anthropic-ai/claude-code", "CLAUDE_CODE_VERSION"),
        "codex": ("@openai/codex", "CODEX_VERSION"),
    }
    for _, (package, const) in packages.items():
        assert f"{package}@${{{const}}}" in script
    assert re.search(r'AGENT="\$\{AGENT:-deepseek\}"', script)

    bash = shutil.which("bash")
    assert bash

    def run_with_fake_npm(agent: str | None) -> tuple[subprocess.CompletedProcess[str], str]:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "npm.log"
            fake_npm = Path(tmp) / "npm"
            fake_npm.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{log}"\n')
            fake_npm.chmod(0o755)
            (Path(tmp) / "bash").symlink_to(bash)
            env = os.environ.copy()
            env["PATH"] = tmp
            if agent is None:
                env.pop("AGENT", None)
            else:
                env["AGENT"] = agent
            proc = subprocess.run(
                [bash, str(INSTALL_SCRIPT)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            logged = log.read_text() if log.exists() else ""
            return proc, logged

    unknown_proc, unknown_log = run_with_fake_npm("unknown")
    assert unknown_proc.returncode != 0
    assert unknown_log == "", "unknown AGENT must not invoke npm"
    assert "unknown AGENT" in unknown_proc.stderr

    for agent, (package, const) in packages.items():
        proc, logged = run_with_fake_npm(agent)
        assert proc.returncode == 0, proc.stderr
        assert f"{package}@{versions[const]}" in logged
        assert "--no-audit" in logged and "--no-fund" in logged

    default_proc, default_log = run_with_fake_npm(None)
    assert default_proc.returncode == 0, default_proc.stderr
    assert f"@anthropic-ai/claude-code@{versions['CLAUDE_CODE_VERSION']}" in default_log

    # opencode: pinned official v2 release tarball, SHA-256 verified, no npm/curl-pipe.
    def run_opencode_install(
        tmp_path: Path, sha_exit: int
    ) -> tuple[subprocess.CompletedProcess[str], str, Path, Path]:
        log = tmp_path / "tools.log"
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        home = tmp_path / "home"
        home.mkdir()
        github_path = tmp_path / "github_path"

        def write_tool(name: str, body: str) -> None:
            tool = bin_dir / name
            tool.write_text("#!/usr/bin/env bash\n" + body)
            tool.chmod(0o755)

        write_tool("npm", f'printf "npm %s\\n" "$*" >> "{log}"; exit 1\n')
        write_tool(
            "uname",
            'case "$1" in -s) echo Linux ;; -m) echo x86_64 ;; esac\n',
        )
        write_tool(
            "curl",
            f'printf "curl %s\\n" "$*" >> "{log}"\n'
            'out=""; prev=""\n'
            'for a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done\n'
            '[ -n "$out" ] && printf dummy > "$out"\n',
        )
        write_tool(
            "sha256sum",
            f'printf "sha256sum %s\\n" "$*" >> "{log}"; cat >> "{log}"; '
            f"exit {sha_exit}\n",
        )
        write_tool(
            "tar",
            f'printf "tar %s\\n" "$*" >> "{log}"\n'
            'dest=""; prev=""\n'
            'for a in "$@"; do [ "$prev" = "-C" ] && dest="$a"; prev="$a"; done\n'
            'printf "#!/bin/sh\\nexit 0\\n" > "$dest/opencode"\n',
        )

        env = os.environ.copy()
        env["PATH"] = f"{bin_dir}:{env['PATH']}"
        env["HOME"] = str(home)
        env["GITHUB_PATH"] = str(github_path)
        env["AGENT"] = "opencode"
        proc = subprocess.run(
            [bash, str(INSTALL_SCRIPT)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        logged = log.read_text() if log.exists() else ""
        return proc, logged, home, github_path

    with tempfile.TemporaryDirectory() as tmp:
        proc, logged, home, github_path = run_opencode_install(Path(tmp), sha_exit=0)
        installed = home / ".opencode" / "bin" / "opencode"
        assert proc.returncode == 0, proc.stderr
        assert "npm " not in logged, "opencode must not invoke npm"
        assert (
            "https://github.com/anomalyco/opencode/releases/download/"
            f"v{versions['OPENCODE_VERSION']}/opencode-linux-x64.tar.gz"
        ) in logged
        assert opencode_sha in logged
        assert "sha256sum -c -" in logged
        assert installed.is_file() and os.access(installed, os.X_OK)
        assert str(home / ".opencode" / "bin") in github_path.read_text()

    with tempfile.TemporaryDirectory() as tmp:
        proc, logged, home, _ = run_opencode_install(Path(tmp), sha_exit=1)
        assert proc.returncode != 0, "checksum mismatch must abort the install"
        assert "tar " not in logged, "tarball must not be extracted after bad checksum"
        assert not (home / ".opencode" / "bin" / "opencode").exists()
        assert "npm " not in logged


def test_wrangler_pinned_and_invoked_locally() -> None:
    package_json = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    version = package_json["devDependencies"]["wrangler"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), f"wrangler must be exact: {version!r}"

    lock = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["packages"]["node_modules/wrangler"]["version"] == version

    deploy = (WORKFLOWS / "deploy.yml").read_text(encoding="utf-8")
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    for label, text in (("deploy.yml", deploy), ("Makefile", makefile)):
        assert "frontend/node_modules/.bin/wrangler" in text, (
            f"{label} must invoke the local pinned wrangler binary"
        )
        assert not re.search(
            r"npx\s+(?:--yes\s+)?wrangler", text
        ), f"{label} still invokes npx wrangler"
        assert "--yes" not in text, f"{label} still uses --yes"
    assert deploy.count("frontend/node_modules/.bin/wrangler") == 2
    assert makefile.count("frontend/node_modules/.bin/wrangler") == 3


def test_no_secret_or_token_at_job_level() -> None:
    pattern = re.compile(r"^ {6}[A-Z_]+: \$\{\{ (?:secrets\.|github\.token)", re.MULTILINE)
    offenders = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for match in pattern.finditer(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.name}: {match.group(0)}")
    assert offenders == []


def test_privileged_secrets_scoped_to_needed_steps() -> None:
    def env_for(name: str) -> dict[str, set[str | None]]:
        return _secret_env_by_step(WORKFLOWS / name)

    deploy_steps = {
        "Apply D1 migrations",
        "Deploy Worker (FastAPI API)",
        "Deploy Pages (React SPA + /api proxy)",
    }
    deploy = env_for("deploy.yml")
    assert deploy.get("CLOUDFLARE_API_TOKEN") == deploy_steps
    assert deploy.get("CLOUDFLARE_ACCOUNT_ID") == deploy_steps

    build = env_for("build.yml")
    assert build.get("PUSH_TOKEN") == {
        "Open pull request (with screenshots)",
        "Open pull request (update after revision, with screenshots)",
        "Mark PR ready for review",
    }
    assert build.get("GH_TOKEN") == {
        "Require groomed spec",
        "Mark issue running",
        "Write issue context",
        "Open pull request (with screenshots)",
        "Review loop round 1 (fresh reviewer)",
        "Open pull request (update after revision, with screenshots)",
        "Review loop round 2 (fresh reviewer)",
        "Goal alignment check (goals + knowledge graph)",
        "Mark PR ready for review",
        "Mark issue done",
        "Mark issue needs human (on failure)",
        "Nudge scheduler",
    }

    fix = env_for("fix.yml")
    assert fix.get("GH_TOKEN") == {"Prepare fix context (bounded attempts)"}
    assert fix.get("PUSH_TOKEN") == {"Publish fix result (token-bearing)"}

    conflict = env_for("conflict-repair.yml")
    assert conflict.get("GH_TOKEN") == {
        "Find conflicting open PRs",
        "Repair conflicting PR branches (auto-merge main + agent resolution)",
    }
    assert conflict.get("PUSH_TOKEN") == {
        "Repair conflicting PR branches (auto-merge main + agent resolution)"
    }

    merge = env_for("merge-gate.yml")
    assert merge.get("GH_TOKEN") == {"Evaluate gates and merge low-risk PRs"}
    assert merge.get("MERGE_TOKEN") == {"Evaluate gates and merge low-risk PRs"}

    audit = env_for("security-audit.yml")
    assert audit.get("GH_TOKEN") == {"Run read-only security audit and file findings"}

    monitor = env_for("error-monitor.yml")
    assert monitor.get("GH_TOKEN") == {
        "Fetch error digest and file/update deduped issues"
    }
    assert monitor.get("ERROR_MONITOR_TOKEN") == {
        "Fetch error digest and file/update deduped issues"
    }

    assert env_for("alignment.yml").get("GH_TOKEN") == {
        "Check PR against goals and knowledge graph"
    }
    assert env_for("review.yml").get("GH_TOKEN") == {
        "Fresh review (inline comments + verdict)"
    }
    assert env_for("idea-scout.yml").get("GH_TOKEN") == {
        "Scout for ideas (read-only) and open idea issues"
    }
    assert env_for("ux-sim.yml").get("GH_TOKEN") == {
        "Run persona simulations and file findings"
    }
    assert env_for("user-sim.yml").get("GH_TOKEN") == {
        "Ensure user simulation label exists",
        "Run task-based user simulation and file findings",
    }
    assert env_for("groom.yml").get("GH_TOKEN") == {
        "Write issue context",
        "Post spec comment and update labels",
        "Mark issue needs human (on failure)",
        "Nudge scheduler",
    }
    assert env_for("security.yml").get("GH_TOKEN") == {
        "Open or update a deduped security issue on failure"
    }
    assert env_for("live-smoke.yml").get("GH_TOKEN") == {
        "Resolve expected deployed release",
        "Close resolved live-smoke issue on success",
        "Open or update a deduped bug issue on failure",
    }
    assert env_for("flake-check.yml").get("GH_TOKEN") == {
        "Open or update a deduped flake issue on failure"
    }
    assert env_for("prod-audit.yml").get("GH_TOKEN") == {
        "Ensure production audit label exists",
        "Run read-only production persona audit and file findings",
    }


def test_harness_workflows_copy_from_main() -> None:
    checkout_main = re.compile(
        r"uses:\s+actions/checkout@[0-9a-f]{40}[^\n]*\n"
        r"(?:[ \t]+if:[^\n]*\n)?"
        r"[ \t]+with:\s*\n[ \t]+ref:\s*main\b"
    )
    for name in ("fix.yml", "conflict-repair.yml", "review.yml"):
        text = (WORKFLOWS / name).read_text(encoding="utf-8")
        assert checkout_main.search(text), f"{name} must check out main for /tmp/harness"
        assert text.index("ref: main") < text.index("/tmp/harness")

    # The installer is added by this PR, so workflows that check out main bootstrap from
    # the PR head only until main has the shared script.
    alignment = (WORKFLOWS / "alignment.yml").read_text(encoding="utf-8")
    assert "git show FETCH_HEAD:.github/scripts/install-agent-cli.sh" in alignment
    review = (WORKFLOWS / "review.yml").read_text(encoding="utf-8")
    assert "if [ -f /tmp/harness/scripts/install-agent-cli.sh ]" in review
    assert "bash .github/scripts/install-agent-cli.sh" in review
