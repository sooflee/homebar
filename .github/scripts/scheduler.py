#!/usr/bin/env python3
"""Build scheduler for Homebar's agent pipeline.

Chooses which `spec:approved` issues to build next, respecting:
  * a WIP limit (running + queued builds, default from docs/kb/concurrency.json),
  * file-conflict locks: predicted paths of an issue (spec `Touches:` header + `In scope`
    backticked paths + capability `paths` from docs/kb/graph.json) may not overlap
    files changed in open PRs or predicted paths of other running/planned builds,
  * exclusive "hot" paths (serialize_paths): a build touching one only starts when no other
    build is running and no open PR touches the same path,
  * priority labels (priority:p0 > priority:p1 > default), then issue number.

It dispatches `build.yml` via `gh workflow run` and manages labels:
  agent:queued (dispatched, not started yet), blocked:conflict (waiting on a conflict),
  never touches agent:running (the build workflow owns that).

Usage:
  python3 .github/scripts/scheduler.py            # plan + dispatch
  python3 .github/scripts/scheduler.py --dry-run  # plan only, no mutations
Requires: gh CLI authenticated (GH_TOKEN in Actions), GITHUB_REPOSITORY / GH_REPO env for API
calls. Locally: `GITHUB_REPOSITORY=sooflee/homebar python3 .github/scripts/scheduler.py --dry-run`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "docs" / "kb" / "concurrency.json"
GRAPH_PATH = ROOT / "docs" / "kb" / "graph.json"
REPO = os.environ.get("GITHUB_REPOSITORY") or os.environ.get("GH_REPO") or ""
BUILD_WORKFLOW = "build.yml"

SKIP_LABELS = {"agent:running", "agent:queued", "agent:needs-human"}
SPEC_MARKER = "<!-- homebar-agent:spec -->"
PRIORITY = {"priority:p0": 0, "priority:p1": 1}
# Trusted-author guard for public repos: only issues opened by the owner, members,
# collaborators, or automation may be groomed/built; external issues are ignored.
TRUSTED_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}
TRUSTED_AUTOMATION_LOGINS = {"github-actions[bot]"}


def gh(*args: str, check: bool = True) -> str:
    result = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def gh_json(*args: str) -> Any:
    out = gh(*args)
    return json.loads(out) if out.strip() else None


def api_repo(path: str) -> str:
    return f"repos/{REPO}/{path}"


def is_trusted_issue(issue: dict[str, Any]) -> bool:
    """True for issues from trusted authors/maintainers or repo automation."""
    association = str(
        issue.get("author_association") or issue.get("authorAssociation") or ""
    ).upper()
    if association in TRUSTED_ASSOCIATIONS:
        return True
    author = issue.get("author")
    login = author.get("login") if isinstance(author, dict) else str(author or "")
    return login in TRUSTED_AUTOMATION_LOGINS


def list_trusted_open_issues() -> list[dict[str, Any]]:
    """Open non-PR issues authored by trusted users/automation (REST has author_association)."""
    raw = gh(
        "api",
        f"repos/{REPO}/issues?state=open&per_page=100",
        "--paginate",
        "--slurp",
    )
    pages = json.loads(raw) if raw.strip() else []
    issues: list[dict[str, Any]] = []
    for page in pages:
        for item in page:
            if item.get("pull_request"):
                continue
            normalized = {
                "number": item["number"],
                "title": item.get("title", ""),
                "labels": item.get("labels", []),
                "createdAt": item.get("created_at"),
                "author_association": item.get("author_association", ""),
                "author": item.get("user") or {},
            }
            if is_trusted_issue(normalized):
                issues.append(normalized)
    return issues


def add_label(number: int, label: str, dry_run: bool) -> None:
    if dry_run:
        return
    gh("api", "--method", "POST", api_repo(f"issues/{number}/labels"), "-f", f"labels[]={label}")


def remove_label(number: int, label: str, dry_run: bool) -> None:
    if dry_run:
        return
    gh(
        "api",
        "--method",
        "DELETE",
        api_repo(f"issues/{number}/labels/{label}"),
        check=False,
    )


# --------------------------------------------------------------------------- path parsing


def normalize_path(token: str) -> str:
    token = token.strip().strip("`'\"").rstrip(",.;:")
    while token.startswith("./"):
        token = token[2:]
    return token.strip()


def looks_like_path(token: str) -> bool:
    token = normalize_path(token)
    if not token or " " in token or len(token) > 120:
        return False
    if token.startswith(("http://", "https://", "#")):
        return False
    if any(ch in token for ch in "()<>|"):
        return False
    return "/" in token or "." in token


def extract_spec_paths(spec: str) -> set[str]:
    """Paths named in the spec's `Touches:` header line and `## In scope` section."""
    paths: set[str] = set()

    touches_match = re.search(r"^\s*-\s*Touches:\s*(.+)$", spec, re.MULTILINE)
    if touches_match:
        line = touches_match.group(1)
        for ticked in re.findall(r"`([^`\n]+)`", line):
            token = normalize_path(ticked.split()[0]) if ticked.split() else ""
            if looks_like_path(token):
                paths.add(token)
        # Un-backticked comma-separated paths (e.g. "src/menu.py (new), src/main.py").
        for chunk in line.split(","):
            candidate = normalize_path(chunk.strip().split(" ")[0]) if chunk.strip() else ""
            if looks_like_path(candidate):
                paths.add(candidate)

    scope_match = re.search(
        r"^##\s+In scope\s*$(.*?)(?=^##\s+|\Z)", spec, re.MULTILINE | re.DOTALL
    )
    if scope_match:
        for ticked in re.findall(r"`([^`\n]+)`", scope_match.group(1)):
            token = normalize_path(ticked.split()[0]) if ticked.split() else ""
            if looks_like_path(token):
                paths.add(token)
    return paths


def load_issue_dependencies() -> dict[int, set[int]]:
    """issue:N depends_on issue:M edges from the knowledge graph."""
    try:
        graph = json.loads(GRAPH_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    deps: dict[int, set[int]] = {}
    for edge in graph.get("edges", []):
        if edge.get("rel") != "depends_on":
            continue
        src = re.match(r"^issue:(\d+)$", str(edge.get("from", "")))
        dst = re.match(r"^issue:(\d+)$", str(edge.get("to", "")))
        if src and dst:
            deps.setdefault(int(src.group(1)), set()).add(int(dst.group(1)))
    return deps


def graph_paths_for_issue(issue_number: int) -> set[str]:
    try:
        graph = json.loads(GRAPH_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    caps = {n["id"]: n for n in graph.get("nodes", []) if n.get("type") == "capability"}
    paths: set[str] = set()
    target = f"issue:{issue_number}"
    for edge in graph.get("edges", []):
        if edge.get("rel") == "tracked_by" and edge.get("to") == target:
            cap = caps.get(edge.get("from"))
            if cap:
                paths.update(p for p in cap.get("paths", []) if isinstance(p, str))
    return paths


def paths_overlap(a: str, b: str) -> bool:
    a, b = normalize_path(a).rstrip("/"), normalize_path(b).rstrip("/")
    if not a or not b:
        return False
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def is_shared_path(path: str, shared_ok: set[str]) -> bool:
    return any(paths_overlap(path, shared) for shared in shared_ok)


def same_hot_group(a: str, b: str, hot_groups: list[set[str]]) -> bool:
    """True when two paths belong to the same coupled hot-path group (e.g. package files)."""
    na, nb = normalize_path(a), normalize_path(b)
    for group in hot_groups:
        if (na in group or any(paths_overlap(na, g) for g in group)) and (
            nb in group or any(paths_overlap(nb, g) for g in group)
        ):
            return True
    return False


def conflict_overlap(
    paths: set[str],
    others: set[str],
    shared_ok: set[str],
    serialize_paths: set[str],
    hot_groups: list[set[str]],
) -> str | None:
    """First real overlap between two path sets.

    Two paths conflict when they overlap directly OR belong to the same coupled hot-path
    group. Paths under ``shared_overlap_paths`` (e.g. docs/kb/) may be touched concurrently
    and are ignored — unless either side is a hot/serialized path or in a hot group, which is
    never exempt.
    """
    for p in sorted(paths):
        for o in sorted(others):
            direct = paths_overlap(p, o)
            grouped = same_hot_group(p, o, hot_groups)
            if not direct and not grouped:
                continue
            touches_hot = grouped or any(
                paths_overlap(p, hot) or paths_overlap(o, hot) for hot in serialize_paths
            )
            if not touches_hot and (is_shared_path(p, shared_ok) or is_shared_path(o, shared_ok)):
                continue
            return f"{p} ~ {o}" if p != o else p
    return None


# --------------------------------------------------------------------------- scheduler


def spec_for_issue(issue_number: int) -> str:
    data = gh_json("issue", "view", str(issue_number), "--json", "comments")
    spec = ""
    for comment in (data or {}).get("comments", []):
        body = comment.get("body") or ""
        if SPEC_MARKER in body:
            spec = body
    return spec


def predicted_paths(issue_number: int, spec_cache: dict[int, str]) -> set[str]:
    spec = spec_cache.get(issue_number)
    if spec is None:
        spec = spec_for_issue(issue_number)
        spec_cache[issue_number] = spec
    return extract_spec_paths(spec) | graph_paths_for_issue(issue_number)


def issue_priority(labels: set[str], number: int) -> tuple[int, int]:
    rank = min((PRIORITY[label] for label in labels if label in PRIORITY), default=2)
    return (rank, number)


def open_freeze_issue() -> dict[str, Any] | None:
    """The open Actions budget guard issue, if an `ops:freeze` pause is active."""
    issues = (
        gh_json(
            "issue",
            "list",
            "--state",
            "open",
            "--label",
            "ops:freeze",
            "--limit",
            "1",
            "--json",
            "number,title,url",
        )
        or []
    )
    return issues[0] if issues else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Plan only; no labels/dispatches")
    args = parser.parse_args()
    dry = args.dry_run

    if not REPO and not dry:
        print("scheduler: GITHUB_REPOSITORY (or GH_REPO) must be set", file=sys.stderr)
        return 1
    # Budget circuit breaker: ops-metrics opens an ops:freeze issue at the Actions cap
    # threshold. While it is open, make no label/dispatch/groom mutations at all; a human
    # can resume by closing the guard issue or removing ops:freeze.
    freeze = open_freeze_issue()
    if freeze:
        print(f"scheduler: PAUSED — ops:freeze active (#{freeze['number']})")
        return 0
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    wip_limit = int(os.environ.get("SCHEDULER_WIP_LIMIT") or config.get("wip_limit", 3))
    groom_wip_limit = int(
        os.environ.get("SCHEDULER_GROOM_WIP_LIMIT") or config.get("groom_wip_limit", 2)
    )
    auto_groom_ideas = bool(config.get("auto_groom_ideas", True))
    spec_review_buffer = int(config.get("spec_review_buffer", 3))
    serialize_paths = {normalize_path(p) for p in config.get("serialize_paths", [])}
    shared_ok = {normalize_path(p) for p in config.get("shared_overlap_paths", [])}
    hot_groups = [
        {normalize_path(entry) for entry in group}
        for group in config.get("hot_path_groups", [])
    ]

    # Current state from GitHub. External issues/PRs on a public repo are ignored so they
    # cannot trigger agent grooms/builds or consume LLM budget.
    all_open = list_trusted_open_issues()
    open_prs = [
        pr
        for pr in (
            gh_json(
                "pr", "list", "--state", "open", "--limit", "100", "--json",
                "number,headRefName,files,title,labels,isCrossRepository",
            )
            or []
        )
        if not pr.get("isCrossRepository")
    ]
    open_runs = gh_json("run", "list", "--workflow", BUILD_WORKFLOW, "--limit", "50",
                        "--json", "databaseId,status,displayTitle") or []
    issue_dependencies = load_issue_dependencies()
    all_issue_states = (
        gh_json("issue", "list", "--state", "all", "--limit", "200", "--json", "number,state") or []
    )
    closed_issues = {
        int(item["number"]) for item in all_issue_states if item.get("state") == "CLOSED"
    }

    def unmet_dependencies(number: int) -> list[int]:
        return sorted(
            dep for dep in issue_dependencies.get(number, set()) if dep not in closed_issues
        )

    active_statuses = {"queued", "in_progress", "waiting", "requested", "pending"}
    runs_active = [r for r in open_runs if r.get("status") in active_statuses]
    # Build runs carry `Build #<issue>` in displayTitle (run-name). Treat them as in flight
    # even during the label handoff (agent:queued removed before agent:running added) so the
    # same issue is never dispatched twice.
    active_build_issues: set[int] = set()
    for run in runs_active:
        match = re.match(r"^Build\s+#(\d+)\b", str(run.get("displayTitle") or ""))
        if match:
            active_build_issues.add(int(match.group(1)))

    pr_by_issue: dict[int, int] = {}
    pr_files: dict[int, set[str]] = {}
    for pr in open_prs:
        match = re.match(r"^agent/issue-(\d+)$", pr.get("headRefName") or "")
        if match:
            pr_by_issue[int(match.group(1))] = int(pr["number"])
        pr_files[int(pr["number"])] = {normalize_path(f["path"]) for f in pr.get("files", [])}

    def labels_of(issue: dict[str, Any]) -> set[str]:
        return {label["name"] for label in issue.get("labels", [])}

    inflight = [i for i in all_open if labels_of(i) & {"agent:running", "agent:queued"}]
    inflight_by_number = {int(i["number"]): i for i in inflight}
    for issue in all_open:
        number = int(issue["number"])
        if number in active_build_issues and number not in inflight_by_number:
            inflight_by_number[number] = issue
    inflight = list(inflight_by_number.values())
    wip = len(inflight)
    free_slots = max(0, wip_limit - wip)
    active_grooms = [i for i in all_open if "agent:grooming" in labels_of(i)]
    groom_slots = max(0, groom_wip_limit - len(active_grooms))

    candidates = []
    for issue in all_open:
        labels = labels_of(issue)
        if "spec:approved" not in labels:
            continue
        if labels & SKIP_LABELS:
            continue
        number = int(issue["number"])
        if number in pr_by_issue:
            continue  # PR already open; waiting on review/merge
        if number in active_build_issues:
            continue  # an active/queued Build spec run already exists for this issue
        candidates.append(issue)
    candidates.sort(key=lambda i: issue_priority(labels_of(i), int(i["number"])))

    spec_cache: dict[int, str] = {}
    inflight_paths: dict[int, set[str]] = {
        int(i["number"]): predicted_paths(int(i["number"]), spec_cache) for i in inflight
    }

    candidate_numbers = [int(i["number"]) for i in candidates]
    print(
        f"scheduler: WIP {wip}/{wip_limit} (active workflow runs: {len(runs_active)}, "
        f"active build issues: {sorted(active_build_issues)}), "
        f"open PRs: {sorted(pr_by_issue.items())}, candidates: {candidate_numbers}"
    )

    dispatched: list[int] = []
    blocked_conflict: set[int] = set()
    blocked_capacity: set[int] = set()
    blocked_dependency: set[int] = set()
    missing_spec: set[int] = set()
    auto_groomed: list[int] = []
    raw_groomed: list[int] = []
    grooming_wait: list[int] = []
    planned_paths: list[tuple[int, set[str]]] = []

    for issue in candidates:
        number = int(issue["number"])
        labels = labels_of(issue)
        paths = predicted_paths(number, spec_cache)
        hard_reasons: list[str] = []
        capacity_reasons: list[str] = []

        # Hard dependency gate: an issue starts only after everything it depends_on is closed
        # (merged). Dependencies live in docs/kb/graph.json as `issue:N depends_on issue:M`.
        unmet = unmet_dependencies(number)
        if unmet:
            blocked_dependency.add(number)
            print(f"  #{number}: BLOCKED (depends on {', '.join(f'#{d}' for d in unmet)})")
            continue

        # Approval only means something once a groomed spec comment exists. If there is no
        # spec yet, auto-groom first (bounded by groom_wip_limit). Inherited pre-spec
        # approval is cleared when auto-grooming so the finished spec returns to the human as
        # spec:ready-for-review for confirmation before any build.
        if SPEC_MARKER not in spec_cache.get(number, ""):
            if "agent:grooming" in labels:
                grooming_wait.append(number)
                print(f"  #{number}: GROOMING (spec being drafted)")
                continue
            if groom_slots > 0:
                auto_groomed.append(number)
                groom_slots -= 1
                print(
                    f"  #{number}: AUTO-GROOM (approved without spec — dispatching Groom spec; "
                    "spec returns for human approval)"
                )
                if not dry:
                    remove_label(number, "needs-spec", dry)
                    remove_label(number, "spec:approved", dry)
                    add_label(number, "agent:grooming", dry)
                    try:
                        gh("workflow", "run", "groom.yml", "-f", f"issue_number={number}")
                    except RuntimeError as exc:
                        print(f"  #{number}: groom dispatch failed: {exc}", file=sys.stderr)
                        remove_label(number, "agent:grooming", dry)
                        auto_groomed.remove(number)
                        groom_slots += 1
                continue
            missing_spec.add(number)
            print(f"  #{number}: WAIT (groom capacity — {groom_wip_limit} grooms in flight)")
            continue

        # 1. Conflicts with files changed in open PRs (shared-overlap paths are exempt;
        #    hot paths never are).
        for pr_num, files in sorted(pr_files.items()):
            overlap = conflict_overlap(paths, files, shared_ok, serialize_paths, hot_groups)
            if overlap:
                hard_reasons.append(f"PR #{pr_num} touches {overlap}")

        # 2. Conflicts with paths of builds already running/queued or planned this run
        #    (same shared-overlap exemption — concurrent docs/kb edits are fine).
        for other_num, other_paths in list(inflight_paths.items()) + planned_paths:
            overlap = conflict_overlap(paths, other_paths, shared_ok, serialize_paths, hot_groups)
            if overlap:
                hard_reasons.append(f"overlaps #{other_num} on {overlap}")

        if hard_reasons:
            hard_reasons = list(dict.fromkeys(hard_reasons))
            blocked_conflict.add(number)
            print(f"  #{number}: BLOCKED (conflict): {'; '.join(hard_reasons[:4])}")
            continue
        if free_slots <= 0:
            capacity_reasons.append("WIP limit reached")
            blocked_capacity.add(number)
            print(f"  #{number}: WAIT (capacity): WIP limit {wip_limit} reached")
            continue

        # Dispatch.
        planned_paths.append((number, paths))
        dispatched.append(number)
        free_slots -= 1
        wip += 1
        print(f"  #{number}: DISPATCH (paths: {', '.join(sorted(paths)[:6]) or 'n/a'})")
        if not dry:
            remove_label(number, "blocked:conflict", dry)
            remove_label(number, "needs-spec", dry)
            add_label(number, "agent:queued", dry)
            try:
                gh("workflow", "run", BUILD_WORKFLOW, "-f", f"issue_number={number}")
            except RuntimeError as exc:
                print(f"  #{number}: dispatch failed: {exc}", file=sys.stderr)
                remove_label(number, "agent:queued", dry)
                dispatched.remove(number)

    # Conservatively pre-groom raw `idea` issues into specs for human review, only while the
    # review buffer (spec:ready-for-review not yet approved) is below spec_review_buffer.
    if auto_groom_ideas and groom_slots > 0:
        pending_review = sum(
            1
            for i in all_open
            if "spec:ready-for-review" in labels_of(i) and "spec:approved" not in labels_of(i)
        )
        if pending_review < spec_review_buffer:
            raw_ideas = [
                i
                for i in all_open
                if "idea" in labels_of(i)
                and not (
                    labels_of(i)
                    & {
                        "spec:ready-for-review",
                        "spec:approved",
                        "agent:grooming",
                        "agent:needs-human",
                        "agent:running",
                        "agent:queued",
                    }
                )
                and int(i["number"]) not in pr_by_issue
            ]
            raw_ideas.sort(key=lambda i: issue_priority(labels_of(i), int(i["number"])))
            for idea in raw_ideas:
                if groom_slots <= 0 or pending_review >= spec_review_buffer:
                    break
                n = int(idea["number"])
                idea_unmet = unmet_dependencies(n)
                if idea_unmet:
                    print(
                        f"  #{n}: idea waits on {', '.join(f'#{d}' for d in idea_unmet)} "
                        "(dependency order)"
                    )
                    continue
                if n not in spec_cache:
                    spec_cache[n] = spec_for_issue(n)
                if SPEC_MARKER in spec_cache[n]:
                    continue
                print(
                    f"  #{n}: AUTO-GROOM IDEA "
                    f"(spec review buffer {pending_review}/{spec_review_buffer})"
                )
                raw_groomed.append(n)
                groom_slots -= 1
                pending_review += 1
                if not dry:
                    add_label(n, "agent:grooming", dry)
                    try:
                        gh("workflow", "run", "groom.yml", "-f", f"issue_number={n}")
                    except RuntimeError as exc:
                        print(f"  #{n}: groom dispatch failed: {exc}", file=sys.stderr)
                        remove_label(n, "agent:grooming", dry)
                        raw_groomed.remove(n)
                        groom_slots += 1
                        pending_review -= 1

    # Keep blocked:conflict / needs-spec labels in sync for all candidates we evaluated.
    evaluated = set(candidate_numbers)
    for issue in candidates:
        number = int(issue["number"])
        labels = labels_of(issue)
        for label, should_have in (
            ("blocked:conflict", number in blocked_conflict),
            ("blocked:dependency", number in blocked_dependency),
            ("needs-spec", number in missing_spec),
        ):
            has_label = label in labels
            if should_have and not has_label:
                add_label(number, label, dry)
            elif has_label and not should_have:
                remove_label(number, label, dry)

    print(
        f"scheduler: summary dispatched={dispatched} auto_groomed={auto_groomed} "
        f"idea_groomed={raw_groomed} blocked_conflict={sorted(blocked_conflict)} "
        f"blocked_dependency={sorted(blocked_dependency)} "
        f"missing_spec={sorted(missing_spec)} grooming={grooming_wait} "
        f"waiting_capacity={sorted(blocked_capacity)} remaining_slots={free_slots} "
        f"evaluated={len(evaluated)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
