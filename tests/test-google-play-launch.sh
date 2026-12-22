#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Google services on the host side, with disposable fixtures only (no Android
# boot, no Podman, no Steam): the old Google Play launcher's shortcut (a
# .lepton-launch file) is refused with directions and nothing deleted;
# Google sign-in launches open the Play Store; first-launch Play Services
# readiness.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
not() { if "$@"; then fail "unexpectedly succeeded: $*"; fi; }

export LEPTON_DIR="$work/tool/liblepton" LEPTON_CONTEXT=steamlaunch-3000000001 SteamAppId=3000000001
export STEAM_COMPAT_DATA_PATH="$work/compatdata/3000000001"
export STEAM_COMPAT_INSTALL_PATH="$work/launcher"
export LEPTON_TEST_ROOTFS="$work/rootfs"
mkdir -p "$LEPTON_DIR" "$STEAM_COMPAT_DATA_PATH" "$STEAM_COMPAT_INSTALL_PATH" "$LEPTON_TEST_ROOTFS"
source "$repo/compat_tool/liblepton/utils.sh"
source "$repo/compat_tool/liblepton/app_metadata.sh"
source "$repo/compat_tool/liblepton/google_games.sh"
source "$repo/compat_tool/liblepton/android_library.sh"
eval "$(sed -n '/^function get_baked_app_data_dir()/,/^}/p' "$repo/compat_tool/liblepton/baking.sh")"
mkdir -p "$LEPTON_TEST_ROOTFS/system/product/priv-app/PrebuiltGmsCore"
touch "$LEPTON_TEST_ROOTFS/system/product/priv-app/PrebuiltGmsCore/PrebuiltGmsCore.apk"

launch="$STEAM_COMPAT_INSTALL_PATH/google-play.lepton-launch"
printf '# comment\npackage=com.android.vending\n' > "$launch"
is_launch_file_path "$launch"
is_launch_file_path /x/GOOGLE.LEPTON-LAUNCH
not is_launch_file_path /x/game.apk
not is_launch_file_path /x/google-play.lepton-launch.apk

# The old launcher is refused, on a GApps tool too, and its data is kept.
mkdir -p "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/data/com.yodo1.crossyroad"
echo 'top=42' > "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/data/com.yodo1.crossyroad/save"
status=0
: > "$work/popup"
( LEPTON_MESSAGE_FILE="$work/popup" refuse_launch_file ) 2> "$work/stderr" || status=$?
[[ "$status" != 0 ]] || fail 'the old Google Play launcher was accepted'
grep -q 'Google Play launcher was removed' "$work/popup"
grep -q 'Play Store APK (com.android.vending) to your Android Library in Leptron' "$work/popup"
grep -q 'has not been deleted' "$work/popup"
[[ "$(cat "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/data/com.yodo1.crossyroad/save")" == top=42 ]]
# The launcher script refuses it before anything else happens.
grep -Fq 'if [[ -z "${APP_PATH}" ]] && is_launch_file_path "${3:-}"; then
            refuse_launch_file' "$repo/compat_tool/lepton"
not grep -q 'google_play_mode\|LEPTON_LAUNCH_PACKAGE\|prepare_launch_file' \
    "$repo/compat_tool/lepton" "$repo"/compat_tool/liblepton/*.sh "$repo/compat_tool/lepton-x86_64-entry"
# Sign-in sessions wait for the Play Store, not for the game.
grep -Fq 'if is_app && ! google_signin_mode; then' "$repo/compat_tool/liblepton/liblepton.sh"
grep -Fq 'if is_app; then
        # x86_64 port: in Google sign-in mode' "$repo/compat_tool/liblepton/properties.sh"

# Sign-in mode (LEPTON_GOOGLE_SIGNIN=true) opens the Play Store.
get_app_id() { echo com.example.game; }
get_app_activity() { echo .Main; }
[[ "$(LEPTON_GOOGLE_SIGNIN=true lepton_launch_commands)" == *'-p com.android.vending' ]]
[[ "$(lepton_launch_commands)" == 'am start com.example.game/.Main' ]]
(
    LEPTON_MANAGED_APP="$work/game"
    command="$(lepton_launch_commands)"
    am() { [[ "$*" == 'start -W com.example.game/.Main' ]] && echo "Status: $status"; }
    touch() { [[ "$1" == /data/lepton-on-app-start ]] && printf 'started'; }
    status=timeout
    [[ -z "$(eval "$command" || true)" ]]
    status=ok
    [[ "$(eval "$command")" == $'Status: ok\nstarted' ]]
)
[[ "$(lepton_observed_app_id)" == com.example.game ]]

# Simulate the first online Play Services replacement. A new APK path appears
# before Package Manager allows clients to start the package.
(
    stock_path=package:/system/product/priv-app/PrebuiltGmsCore/PrebuiltGmsCore.apk
    updated_path=package:/data/app/com.google.android.gms/base.apk
    trace="$work/gms-trace"
    mkdir -p "$LEPTON_TEST_ROOTFS/system/product/priv-app/Phonesky"
    touch "$LEPTON_TEST_ROOTFS/system/product/priv-app/Phonesky/Phonesky.apk"
    lock_lepton() { echo lock >> "$trace"; }
    unlock_lepton() {
        google_services_wait_pending || fail 'readiness wait has no retry marker'
        echo unlock >> "$trace"
    }
    sleep() {
        echo poll >> "$trace"
        SECONDS=$((SECONDS + $1))
    }
    timeout() {
        [[ "$scenario" != vanilla ]] || fail 'Vanilla probed for Play Services'
        [[ "$1" == --kill-after=1 && "$2" -gt 0 && "$2" -le 5 ]] || fail 'Play Services probe is unbounded'
        case "$6" in
            /system/bin/pm)
                if [[ "$scenario" == updated || ( "$scenario" != stalled && -s "$trace" ) ]]; then
                    [[ "$scenario" != unavailable ]] || return 1
                    echo "$updated_path"
                else
                    echo "$stock_path"
                fi ;;
            /system/bin/dumpsys)
                if [[ "$7" == connectivity ]]; then
                    printf 'Active default network: 100\n'
                    if [[ "$scenario" == offline ]]; then
                        printf 'NetworkAgentInfo{network{100} Capabilities: INTERNET\n'
                        printf 'NetworkAgentInfo{network{101} Capabilities: INTERNET&VALIDATED\n'
                    else
                        printf 'NetworkAgentInfo{network{100} Capabilities: INTERNET&VALIDATED\n'
                    fi
                else
                    echo 'Frozen packages:'
                    if [[ "$scenario" == replacing && "$(cat "$trace")" == unlock ]]; then
                        echo '  package=com.google.android.gms, refCounts=1'
                    else
                        echo '  (none)'
                    fi
                fi ;;
            *) fail "unexpected Play Services probe: $*" ;;
        esac
    }
    for scenario in offline updated; do
        : > "$trace"
        prepare_google_services_for_game
        [[ ! -s "$trace" ]] || fail "unexpected Play Services wait for $scenario"
    done
    scenario=replacing
    : > "$trace"
    prepare_google_services_for_game
    [[ "$(cat "$trace")" == $'unlock\npoll\npoll\nlock' ]] || fail 'Play Services replacement did not settle before launch'
    scenario=unavailable
    : > "$trace"
    prepare_google_services_for_game
    [[ "$(cat "$trace")" == $'unlock\nlock' ]] || fail 'Play Services probe did not restore the launcher lock'
    scenario=stalled
    SECONDS=0
    : > "$trace"
    prepare_google_services_for_game > "$work/stalled-log"
    ((SECONDS >= 88 && SECONDS <= 90)) || fail 'Play Services did not stop waiting at the deadline'
    grep -Fq 'readiness timed out' "$work/stalled-log"
    [[ "$(tail -1 "$trace")" == lock ]] || fail 'Play Services timeout did not restore the launcher lock'
    not google_services_wait_pending

    # A stopped first launch keeps its installed APKs. If Play Services
    # finishes before the next boot, clear the retry marker promptly.
    touch "$(google_services_wait_marker)"
    google_services_wait_pending
    scenario=updated
    : > "$trace"
    prepare_google_services_for_game
    [[ ! -s "$trace" ]] || fail 'already provisioned profile waited after cancellation'
    not google_services_wait_pending

    scenario=vanilla
    rm "$LEPTON_TEST_ROOTFS/system/product/priv-app/PrebuiltGmsCore/PrebuiltGmsCore.apk"
    : > "$trace"
    prepare_google_services_for_game
    [[ ! -s "$trace" ]] || fail 'Vanilla waited for Play Services'
)

echo 'PASS: old Google Play launcher refused with data kept; sign-in launches; first-launch Play Services readiness'
