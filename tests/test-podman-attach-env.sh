#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# podman_attach runs Podman with its own settings only. The game's
# environment (Steam's LD_PRELOAD, runtime library paths) is not passed to
# Podman, Android's PATH goes into the container with --env, and a Podman
# wrapper found through the host PATH (#!/usr/bin/env) still works.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/bin"
cat > "$work/bin/podman" <<'SH'
#!/usr/bin/env bash
{ printf 'ARGS'; printf ' %q' "$@"; printf '\n'; env | sort; } > "$PODMAN_TEST_RECORD"
SH
chmod +x "$work/bin/podman"
for fn in lepton_podman_environment podman_attach_no_context_check; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/liblepton.sh")"
    declare -F "$fn" > /dev/null || { echo "FAIL: $fn not found"; exit 1; }
done
println() { printf '%s\n' "$*"; }
fail() { echo "FAIL: $*"; exit 1; }
export PATH="$work/bin:$PATH" PODMAN_TEST_RECORD="$work/record" LEPTON_CONTEXT=game
export LD_PRELOAD=libc.so.6 LD_LIBRARY_PATH=/steam/runtime SteamAppId=123
export CONTAINERS_STORAGE_CONF="$work/storage.conf" XDG_RUNTIME_DIR="$work/run"
podman_attach_no_context_check --no-term getprop ro.build.version.sdk
record="$(cat "$work/record")"
grep -q '^ARGS exec -i --env PATH=/product/bin:.*:/system/bin:.*:/vendor/xbin lepton-game getprop ro.build.version.sdk$' <<< "$record" ||
    fail "unexpected podman arguments: $(head -1 <<< "$record")"
for kept in "CONTAINERS_STORAGE_CONF=$work/storage.conf" "XDG_RUNTIME_DIR=$work/run" "HOME=$HOME" "PATH=$PATH"; do
    grep -qxF "$kept" <<< "$record" || fail "Podman setting not passed: $kept"
done
for dropped in LD_PRELOAD LD_LIBRARY_PATH SteamAppId SteamAppId; do
    ! grep -q "^$dropped=" <<< "$record" || fail "game environment passed to Podman: $dropped"
done
echo "PASS: podman_attach passes Podman's own settings and Android's PATH, not the game's environment"

# A terminal is requested only when the caller has one. Steam, scripts and
# background launches have none; asking for one there ended launches on hosts
# where Podman's exec then fails.
podman_attach_no_context_check sh -c 'setprop ro.lepton.app_baked 1' < /dev/null > "$work/out"
grep -q '^ARGS exec -i --env ' "$work/record" || fail "terminal requested without one: $(head -1 "$work/record")"
podman_attach_no_context_check sh < /dev/null | cat > /dev/null
grep -q '^ARGS exec -i --env ' "$work/record" || fail "terminal requested for piped output: $(head -1 "$work/record")"
declare -f lepton_podman_environment podman_attach_no_context_check println > "$work/functions.sh"
# Supply a private terminal without pty.spawn(), which puts the caller's
# stdin in raw mode and can receive SIGTTOU when run as a background job.
# Check the child status as well as the recorded Podman arguments.
python3 - "$PATH" "$work/functions.sh" <<'PYTTY'
import os
import pty
import subprocess
import sys
master, slave = pty.openpty()
try:
    subprocess.run(['bash', '-c', 'source "$0"; podman_attach_no_context_check sh', sys.argv[2]],
                   env={**os.environ, 'PATH': sys.argv[1]}, stdin=slave, stdout=slave,
                   stderr=slave, start_new_session=True, check=True, timeout=10)
finally:
    os.close(slave)
    os.close(master)
PYTTY
grep -q '^ARGS exec -it --env ' "$work/record" || fail "interactive terminal not requested: $(head -1 "$work/record")"
echo "PASS: podman_attach requests a terminal only for an interactive caller"
