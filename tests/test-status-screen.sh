#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# The launcher's status screen calls (no Android, no Podman): the image app
# is used only when the rootfs has it, the message names the game the player
# knows, the setting can turn it off, and a failed or impossible call never
# ends the launch.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }

export LEPTON_DIR="$work/tool/compat_tool/liblepton" LEPTON_TEST_ROOTFS="$work/rootfs"
mkdir -p "$LEPTON_DIR" "$LEPTON_TEST_ROOTFS"
source "$repo/compat_tool/liblepton/utils.sh"

calls="$work/calls"
podman_attach() { printf '%s\n' "$*" >> "$calls"; }
get_app_id() { echo com.example.game; }
mode=managed
google_play_mode() { [[ "$mode" == play ]]; }
lepton_managed_app() { [[ "$mode" == managed ]]; }

# Images without the app: nothing is started.
lepton_show_status "Installing the game…"
[[ ! -e "$calls" ]] || fail 'status started on an image without the app'

apk="$LEPTON_TEST_ROOTFS/$LEPTON_STATUS_APK"
mkdir -p "$(dirname "$apk")" && : > "$apk"

# The library's name for the game; quotes and spaces are kept in one argument.
export LEPTON_LIBRARY_ROOT="$work/library"
mkdir -p "$LEPTON_LIBRARY_ROOT/com.example.game"
printf '{"name": "Crossy \\"Road\\" 2"}\n' > "$LEPTON_LIBRARY_ROOT/com.example.game/config.json"
[[ "$(lepton_game_title)" == 'Crossy "Road" 2' ]] || fail "title: $(lepton_game_title)"
podman_attach() { printf '%s\n' "$#" "$@" > "$calls"; }
lepton_show_status "Installing $(lepton_game_title)…"
expected=$'8\n--no-term\nam\nstart\n-n\nlepton.status/.StatusActivity\n--es\nmessage\nInstalling Crossy "Road" 2…'
[[ "$(cat "$calls")" == "$expected" ]] || fail "status call: $(cat "$calls")"

# Control characters in a name never reach Android.
printf '{"name": "Bad\\nName\\u0007"}\n' > "$LEPTON_LIBRARY_ROOT/com.example.game/config.json"
[[ "$(lepton_game_title)" == 'Bad' ]] || fail "control characters kept: $(lepton_game_title | od -c)"

# No library name: "the game"; Google Play launches name the store.
rm "$LEPTON_LIBRARY_ROOT/com.example.game/config.json"
[[ "$(lepton_game_title)" == 'the game' ]] || fail "fallback title: $(lepton_game_title)"
mode=play
[[ "$(lepton_game_title)" == 'Google Play' ]] || fail "Google Play title: $(lepton_game_title)"
mode=managed

# LEPTON_STATUS_SCREEN=false turns it off.
rm -f "$calls"
LEPTON_STATUS_SCREEN=false lepton_show_status "Starting the game…"
[[ ! -e "$calls" ]] || fail 'status shown with LEPTON_STATUS_SCREEN=false'

# A stopped container (podman_attach exits) or a refused start: the launch
# carries on.
podman_attach() { echo "ERROR: not a running context" >&2; exit 1; }
lepton_show_status "Starting the game…" || fail 'exit from podman_attach reached the caller'
podman_attach() { return 7; }
lepton_show_status "Starting the game…" || fail 'failed start reached the caller'

# The launcher shows the steps in order: install or update before the
# library install, Google Play services before preparing them, start when
# Android is released to launch.
grep -q 'lepton_show_status "Updating $(lepton_game_title)…"' "$repo/compat_tool/lepton" || fail 'no update status'
grep -q 'lepton_show_status "Installing $(lepton_game_title)…"' "$repo/compat_tool/lepton" || fail 'no install status'
grep -q 'lepton_show_status "Preparing Google Play services…"' "$repo/compat_tool/lepton" || fail 'no Google services status'
sed -n '/^function continue_boot_after_bake()/,/^}/p' "$repo/compat_tool/liblepton/mounting.sh" |
    grep -q 'lepton_show_status "Starting $(lepton_game_title)…"' || fail 'no start status'

# The image app the launcher looks for is the one the device tree builds.
grep -q 'name: "LeptonStatus"' "$repo/image-14/android_device_valve_lepton/LeptonStatus/Android.bp" || fail 'app module'
grep -q 'system_ext_specific: true' "$repo/image-14/android_device_valve_lepton/LeptonStatus/Android.bp" || fail 'app partition'
[[ "$LEPTON_STATUS_APK" == system/system_ext/app/LeptonStatus/LeptonStatus.apk ]] || fail 'apk path'
grep -q 'package="lepton.status"' "$repo/image-14/android_device_valve_lepton/LeptonStatus/AndroidManifest.xml" || fail 'package'
grep -q 'android:name=".StatusActivity"' "$repo/image-14/android_device_valve_lepton/LeptonStatus/AndroidManifest.xml" || fail 'activity'
grep -q 'android:noHistory="true"' "$repo/image-14/android_device_valve_lepton/LeptonStatus/AndroidManifest.xml" || fail 'page stays behind the game'
grep -q 'LeptonStatus' "$repo/image-14/android_device_valve_lepton/device.mk" || fail 'not in the image'

echo 'PASS: status screen: image app detected, game name (library, fallback, Google Play) as one argument, control characters dropped, off switch, failures never end the launch, launcher steps and image module in step'
