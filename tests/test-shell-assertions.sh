#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
source "$repo/tests/lib/assert-status.sh"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
refusal() { return 1; }
assert_status 1 refusal
# Use fresh shells: testing the assertion itself under if would disable -e.
for body in \
    'missing_workflow_fixture; return 1' \
    'if missing_workflow_fixture; then :; fi; return 1' \
    'false; return 1' \
    '(false; return 1)' \
    'return 0' \
    'return 127'; do
    set +e
    bash -c 'set -Eeuo pipefail; source "$1"; eval "refusal() { $2; }"; assert_status 1 refusal; echo FALSE_PASS' \
        test "$repo/tests/lib/assert-status.sh" "$body" > "$work/output" 2>&1
    status=$?
    set -e
    [[ "$status" == 1 ]] || { cat "$work/output"; exit 1; }
    if grep -q FALSE_PASS "$work/output"; then cat "$work/output"; exit 1; fi
done
echo 'PASS: refusal assertions reject missing commands, conditional command failures, intermediate errors and wrong statuses'
