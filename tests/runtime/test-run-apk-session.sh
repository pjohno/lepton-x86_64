#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# run-apk.sh must not report a setup or app session as passed once Android or
# the Lepton launcher (whose guardian then stops Android) has exited.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
script="$repo/tests/runtime/run-apk.sh"
fail() { echo "FAIL: $*"; exit 1; }
eval "$(sed -n '/^session_end_reason() {/,/^}/p' "$script")"
declare -F session_end_reason > /dev/null || fail 'session_end_reason not found'
STATE=running
podman() { [[ "$STATE" == absent ]] && return 125; echo "$STATE"; }
sleep 30 & LAUNCH_PID=$!; container=lepton-test
! session_end_reason > /dev/null || fail 'live session reported as ended'
STATE=exited; [[ "$(session_end_reason)" == 'Android container is exited' ]] || fail 'exited container not detected'
STATE=absent; [[ "$(session_end_reason)" == 'Android container is absent' ]] || fail 'removed container not detected'
STATE=running; kill "$LAUNCH_PID"; wait "$LAUNCH_PID" 2>/dev/null || true
[[ "$(session_end_reason)" == 'Lepton launcher exited' ]] || fail 'exited launcher not detected'
# Every observation loop checks the session before it can pass.
setup="$(sed -n '/info "Setup profile ready for/,/pass "Setup finished/p' "$script")"
[[ "$(grep -c 'session_end_reason' <<< "$setup")" == 2 ]] || fail 'setup loop and its result must check the session'
app="$(sed -n '/while \[\[ "$UNTIL_EXIT" == true \]\]/,/^    done/p' "$script")"
grep -q 'session_end_reason' <<< "$app" || fail 'app loop must check the session'
echo 'PASS: run-apk fails setup and app sessions that ended early'
