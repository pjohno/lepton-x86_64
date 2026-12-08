#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# The launcher log mirrors logcat, which can contain non-text bytes. Lines
# after such bytes must still reach the log, and the launcher must keep running.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAIL: $*"; exit 1; }
sed -n '/^function log_to_file()/,/^}/p' "$repo/compat_tool/liblepton/utils.sh" > "$work/log_to_file.sh"
grep -q 'function log_to_file' "$work/log_to_file.sh" || fail 'log_to_file not found'
cat > "$work/launcher.sh" <<'SH'
set -Eeuo pipefail
source "$1"
LOG="$2"; lepton_log_file() { printf '%s\n' "$LOG"; }
uninherit_lepton_lock() { :; }
lepton_version() { echo test; }
lepton_rootfs_version() { echo test; }
log_to_file
echo 'before logcat'
printf '12-08 17:19:43.000 1 1 I tag: \0\377\376 binary\n'
echo 'Boot complete!'
echo 'skipping destruction (fork without exec?) filtered'
sleep 0.2
echo 'Exited!'
SH
bash "$work/launcher.sh" "$work/log_to_file.sh" "$work/lepton.log" > /dev/null 2>&1 || fail "launcher exited with $?"
sleep 0.5
for line in 'before logcat' 'Boot complete!' 'Exited!'; do
    grep -aqxF "$line" "$work/lepton.log" || fail "log lost '$line' after non-text logcat bytes"
done
! grep -aq 'skipping destruction' "$work/lepton.log" || fail 'filtered line reached the log'
! grep -aq 'binary file matches' "$work/lepton.log" || fail 'log filter treated logcat as binary'
echo 'PASS: launcher log keeps lines after non-text logcat bytes'
