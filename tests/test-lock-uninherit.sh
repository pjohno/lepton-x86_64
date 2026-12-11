#!/bin/bash
# A background subshell that dropped the launcher's lock (uninherit_lepton_lock)
# and then runs a helper that unlocks before a long command (logcat_container)
# must stay quiet: before, every boot printed "flock: N: Bad file descriptor"
# twice (the two boot-workaround subshells). The parent keeps its lock.
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
eval "$(sed -n '/^function unlock_lepton()/,/^}/p; /^function uninherit_lepton_lock()/,/^}/p' \
    "$repo/compat_tool/liblepton/utils.sh")"
exec {LEPTON_LOCKFD}>"$work/lepton.lock"
LEPTON_LIBRARY_LOCKFD=
flock -n "$LEPTON_LOCKFD"
(
    uninherit_lepton_lock
    unlock_lepton
    uninherit_lepton_lock
    unlock_lepton
) 2>"$work/stderr"
if [[ -s "$work/stderr" ]]; then
    echo "FAIL: the subshell printed: $(cat "$work/stderr")" >&2
    exit 1
fi
# The parent still holds the lock: another process cannot take it.
if flock -n "$work/lepton.lock" true; then
    echo "FAIL: the parent's lock was released by the subshell" >&2
    exit 1
fi
unlock_lepton
flock -n "$work/lepton.lock" true || { echo "FAIL: unlock_lepton did not release the parent's lock" >&2; exit 1; }
echo "PASS: uninherited subshells unlock quietly; the parent's lock is unaffected"
