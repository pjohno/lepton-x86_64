#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Portrait-only games: the image letterboxes them at 4:3 instead of rotating
# the screen, and LEPTON_PORTRAIT_ASPECT gives a game another shape before it
# opens. Bad values are refused rather than guessed (no Android, no Podman).
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
fail() { echo "FAIL: $*" >&2; exit 1; }

source "$repo/compat_tool/liblepton/utils.sh"
source "$repo/compat_tool/liblepton/properties.sh"

check() {
    local value="$1" expected="$2" got
    got="$(LEPTON_PORTRAIT_ASPECT="$value" lepton_portrait_aspect)" || fail "'$value' refused"
    [[ "$got" == "$expected" ]] || fail "'$value' gave '$got', not '$expected'"
}
refuse() {
    ! (LEPTON_PORTRAIT_ASPECT="$1" lepton_portrait_aspect >/dev/null) || fail "'$1' accepted"
}

check '' ''
check 4:3 1.3333
check 3:4 1.3333
check 16:9 1.7778
check 9:16 1.7778
check 2.5 2.5000
check 21:9 2.3333
check screen 0
for bad in 1 1:1 0.5 0:4 4:0 abc 16x9 -2 '4:3 ' '4:3;reboot' 'screen2' '1e9'; do
    refuse "$bad"
done

# The rc line: none unless set, then before the game's launch.
[[ -z "$(lepton_portrait_aspect_rc)" ]] || fail 'rc line without a setting'
[[ "$(LEPTON_PORTRAIT_ASPECT=16:9 lepton_portrait_aspect_rc)" == \
    '    exec -- /system/bin/cmd window set-letterbox-style --aspectRatio 1.7778' ]] ||
    fail "rc line: $(LEPTON_PORTRAIT_ASPECT=16:9 lepton_portrait_aspect_rc)"
rc_function="$(sed -n '/^function generate_app_launch_rc()/,/^}/p' "$repo/compat_tool/liblepton/mounting.sh")"
[[ "$(grep -c 'lepton_portrait_aspect_rc >>' <<<"$rc_function")" == 2 ]] || fail 'rc line not in both launch paths'
awk '/lepton_portrait_aspect_rc >>/ { seen = 1 } /lepton_launch_commands/ && !seen { exit 1 }' <<<"$rc_function" ||
    fail 'rc line after the launch'
sed -n '/^function setup_props()/,/^}/p' "$repo/compat_tool/liblepton/properties.sh" |
    grep -q 'lepton_portrait_aspect >/dev/null ||' || fail 'setup_props does not refuse bad values'

# The image: portrait requests are letterboxed, at 4:3 by default.
device="$repo/image-14/android_device_valve_lepton"
grep -q 'ignoreOrientationRequest="true"' "$device/configs/display_settings.xml" || fail 'no letterboxing'
grep -q 'name="config_fixedOrientationLetterboxAspectRatio" format="float" type="dimen">1.3333<' \
    "$device/overlay/frameworks/base/core/res/res/values/config.xml" || fail 'no 4:3 default'
echo PASS
