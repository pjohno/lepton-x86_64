#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# What TV images turn on by default, and the keyboard check before hotplug.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
LEPTON_DIR="$ROOT/compat_tool/liblepton"
print() { printf '%s' "$*"; }
println() { printf '%s\n' "$*"; }
source "$LEPTON_DIR/properties.sh"
unset LEPTON_VIDEO_HWACCEL LEPTON_GAMEPAD_HOTPLUG LEPTON_GAMEPAD_PASSTHROUGH LEPTON_MEDIA_CONTROLS

grep -Fqx "TV_MARKER = '$LEPTON_TV_MARKER'" "$ROOT/compat_tool/tools/lepton_bundle_lib.py" ||
    fail 'the launcher and lepton_bundle_lib.py disagree about the TV marker'

# Keyboard check: fake devices and groups.
groups=users
id() { [[ "$*" == -nG ]] || fail "unexpected: id $*"; echo "$groups"; }
device() { # event, mode, key bits
    mkdir -p "$work/input" "$work/sys/$1/device/capabilities"
    : > "$work/input/$1"
    echo "$3" > "$work/sys/$1/device/capabilities/key"
    chmod "$2" "$work/input/$1"
}
readable() { lepton_keyboard_readable "$work/input" "$work/sys"; }
readable && fail 'no devices at all'
device event1 600 '7cdb000000000000 0 0 0 0'          # a controller
device event2 600 '0'
device event3 600 '1000000000000 0 10000000000000 c000000000000000'  # media keys only
: > "$work/input/event4"                              # nothing known about it
device event5 000 '10000 7 ff9f207ac14057ff febeffdfffefffff fffffffffffffffe'
if [[ -r "$work/input/event5" ]]; then
    echo 'SKIP: root can read every file'
else
    readable && fail 'a keyboard this account cannot open'
fi
groups='users input'
readable || fail 'members of input can read keyboards connected later'
groups='users inputs my-input'
[[ -r "$work/input/event5" ]] || { readable && fail 'similar group names'; }
chmod 600 "$work/input/event5"
readable || fail 'a keyboard this account can open'

# Defaults. Each case is a subshell: settings do not leak.
mkdir -p "$work/phone" "$work/tv/$(dirname "$LEPTON_TV_MARKER")"
: > "$work/tv/$LEPTON_TV_MARKER"
keyboard=1
lepton_keyboard_readable() { return "$keyboard"; }
result() { # rootfs
    LEPTON_TEST_ROOTFS="$work/$1" lepton_tv_defaults > "$work/log"
    echo "${LEPTON_VIDEO_HWACCEL-unset} ${LEPTON_GAMEPAD_HOTPLUG-unset} ${LEPTON_MEDIA_CONTROLS-unset}"
}
expect() { [[ "$2" == "$3" ]] || fail "$1: expected '$3', got '$2'"; }
expect 'standard image' "$(result phone)" 'unset unset unset'
[[ ! -s "$work/log" ]] || fail 'a standard image says nothing'
expect 'TV image' "$(result tv)" 'true true true'
grep -q 'desktop media controls are on by default' "$work/log" || fail 'the log must say media controls are on'
expect 'choices win' "$(LEPTON_VIDEO_HWACCEL=false; LEPTON_GAMEPAD_HOTPLUG=false; LEPTON_MEDIA_CONTROLS=false; result tv)" 'false false false'
expect 'media controls chosen on a standard image' "$(LEPTON_MEDIA_CONTROLS=true; result phone)" 'unset unset true'
expect 'no controllers' "$(LEPTON_GAMEPAD_PASSTHROUGH=false; result tv)" 'true unset true'
expect 'readable keyboard' "$(keyboard=0; result tv)" 'true unset true'
grep -q 'hotplug stays off' "$work/log" || fail 'the log must say why hotplug is off'
expect 'readable keyboard, chosen anyway' "$(keyboard=0; LEPTON_GAMEPAD_HOTPLUG=true; result tv)" 'true true true'

# The launcher applies them after a Library app's saved switches, and before
# anything that uses them.
order="$(grep -nE '^ +(lepton_library_resolve |lepton_tv_defaults$|setup_container$|start_lepton_hotplug_watcher$|start_lepton_media_controls$)' "$ROOT/compat_tool/lepton" |
    sed -E 's/^[0-9]+: +//; s/ .*//' | awk '/lepton_library_resolve/ { on = 1 } on' | head -5 | tr '\n' ' ')"
expect 'launcher order' "$order" 'lepton_library_resolve lepton_tv_defaults setup_container start_lepton_hotplug_watcher start_lepton_media_controls '
echo 'PASS: TV defaults (hardware video, controller hotplug, media controls), overrides and the keyboard check'
