#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# start_container: when podman run fails before creating the container (here
# a missing mount source, as with an absent ~/.steam/steam.pipe), the launch
# stops promptly with Podman's status. It used to wait forever for the
# creation event while holding the per-user lepton.lock, which blocked every
# later Lepton launch. A container that is created still goes on to boot.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
cleanup() { pkill -f "$work/bin/podman" 2>/dev/null || true; rm -rf -- "$work"; }
trap cleanup EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
mkdir -p "$work/bin" "$work/tool" "$work/images"
# Fake Podman: events waits like the real one; run either fails before
# creating the container or creates it and keeps running.
cat > "$work/bin/podman" <<'SH'
#!/usr/bin/env bash
case "$1" in
    events) exec sleep 61 ;;
    rm) exit 0 ;;
    run)
        if [[ -n "${FAKE_RUN_FAILS:-}" ]]; then
            echo "Error: statfs $WORK/home/.steam/steam.pipe: no such file or directory" >&2
            exit 125
        fi
        touch "$WORK/created"; exec sleep 60 ;;
    container)
        echo x >> "$WORK/exists-calls"
        [[ -e "$WORK/created" ]] ;;
    *) exit 0 ;;
esac
SH
chmod +x "$work/bin/podman"

run_start() {
    rm -f "$work/created" "$work/exists-calls"
    env PATH="$work/bin:$PATH" WORK="$work" LEPTON_CONTEXT=steamlaunch-1 LEPTON_DIR="$work/tool" "$@" \
        timeout 20 bash -c '
set -euo pipefail
eval "$(sed -n "/^function start_container()/,/^}/p" "$1")"
println() { printf "%s\n" "$*"; }
die() { printf "%s\n" "$@" >&2; exit 1; }
uninherit_lepton_lock() { :; }
# The step after creation: the container exists, so the launch carries on.
unlock_lepton() { echo "container created; lock released"; exit 0; }
data_mount_path() { printf "%s" "$WORK"; }
onexit_path() { printf "%s" "$WORK/onexit"; }
gdb_port() { :; }; lldb_port() { :; }; adb_port() { :; }; podman_ip() { :; }
PODMAN_CMDLINE=()
start_container' bash "$repo/compat_tool/liblepton/liblepton.sh" > "$work/out" 2> "$work/err"
}

# podman run fails: the launch stops with Podman's status, within seconds.
start=$SECONDS
status=0; run_start FAKE_RUN_FAILS=1 || status=$?
(( SECONDS - start < 10 )) || fail "failed podman run still waited $((SECONDS - start))s"
[[ "$status" == 1 ]] || fail "failed podman run: exit status $status, expected 1 (124 means it hung)"
grep -q 'steam.pipe: no such file or directory' "$work/err" || fail "Podman's error not shown"
grep -qx 'Podman could not create container lepton-steamlaunch-1 (podman run exit status 125). Podman'"'"'s error is shown above.' "$work/err" ||
    fail "no clear failure message: $(cat "$work/err")"
! grep -q 'lock released' "$work/out" || fail 'carried on as if the container existed'
# Nothing keeps polling Podman afterwards.
calls="$(wc -l < "$work/exists-calls")"; sleep 0.5
[[ "$(wc -l < "$work/exists-calls")" == "$calls" ]] || fail 'creation poller left running'
! pgrep -u "$(id -u)" -fx 'sleep 61' > /dev/null || fail 'Podman event watcher left running'

# podman run creates the container: the launch carries on as before.
status=0; run_start || status=$?
[[ "$status" == 0 ]] || fail "created container: exit status $status ($(cat "$work/err"))"
grep -qx 'container created; lock released' "$work/out" || fail 'created container: launch did not carry on'

echo "PASS: podman create failure: launch stops promptly with Podman's status (no hang holding lepton.lock); a created container still carries on"
