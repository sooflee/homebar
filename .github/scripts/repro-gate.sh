#!/usr/bin/env bash
# Repro gate: prove the PR's primary test fails on the base branch and passes on the branch.
#
# Usage: .github/scripts/repro-gate.sh <agent-result-json>
#
# Reads `test_command` and `test_files` from the agent result JSON. It creates a detached
# worktree at origin/main (BASE_REF), copies ONLY the test files over it, runs test_command and
# requires a non-zero exit (the repro fails on main). Then it runs test_command on the current
# working tree and requires a zero exit.
#
# Skips (exit 0 with a SKIPPED line) when test_command or test_files are empty (e.g. docs,
# refactor, or frontend-only specs).
set -euo pipefail

result="${1:?usage: repro-gate.sh <agent-result-json>}"
base_ref="${BASE_REF:-origin/main}"

test_cmd="$(jq -r '.test_command // ""' "$result")"
test_files=()
while IFS= read -r line; do
  [ -n "$line" ] && test_files+=("$line")
done < <(jq -r '.test_files[]?' "$result")

if [ -z "$test_cmd" ] || [ "${#test_files[@]}" -eq 0 ]; then
  echo "Repro gate: SKIPPED (no test_command/test_files in result)"
  exit 0
fi

echo "Repro gate: base = $base_ref"
echo "Repro gate: command = $test_cmd"
echo "Repro gate: test files = ${test_files[*]}"

base_dir="$(mktemp -d)"
cleanup() {
  git worktree remove --force "$base_dir" >/dev/null 2>&1 || true
}
trap cleanup EXIT

git worktree add --detach "$base_dir" "$base_ref" >/dev/null 2>&1

for f in "${test_files[@]}"; do
  if [ ! -f "$f" ]; then
    echo "Repro gate: FAILED — test file '$f' does not exist in the working tree"
    exit 1
  fi
  mkdir -p "$base_dir/$(dirname "$f")"
  cp "$f" "$base_dir/$f"
done

echo "--- Fail-before: running on $base_ref with only the test files overlaid (expect FAIL)"
(cd "$base_dir" && uv sync --frozen >/dev/null 2>&1 || uv sync >/dev/null 2>&1) || true

set +e
(cd "$base_dir" && bash -c "$test_cmd") > /tmp/repro-base.log 2>&1
base_rc=$?
set -e
tail -n 25 /tmp/repro-base.log
if [ "$base_rc" -eq 0 ]; then
  echo "Repro gate: FAILED — the tests passed on $base_ref, so they do not reproduce the issue"
  exit 1
fi
echo "Fail-before confirmed (exit $base_rc on $base_ref)"

echo "--- Pass-after: running on the PR branch (expect PASS)"
bash -c "$test_cmd"
echo "Repro gate: PASSED (failed on $base_ref with exit $base_rc, passed on branch)"
