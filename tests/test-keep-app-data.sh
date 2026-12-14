#!/usr/bin/env bash
# Disposable host fixtures: exercise real persistence functions, no Android boot.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
source "$repo/tests/lib/assert-status.sh"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"; [[ -z "${LEPTON_PREFIX:-}" ]] || rm -rf -- "$LEPTON_PREFIX"' EXIT
for fn in profile_has_no_mounts remove_baked_workdirs lepton_runtime_fingerprint existing_app_profile check_kept_app_data \
          lepton_runtime_helper lepton_runtime_check lepton_use_pinned_base lepton_prepare_reset_base \
          remove_prefix remove_prefix_dir remove_owned_prefix clear_baked_app_data prepare_baked_data_for_removal data_mount_path data_workdir app_workdir app_datadir cleanup_container install_app \
          lepton_tool_for_profile lepton_profile_refused lepton_reset_notice lepton_runtime_command; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/liblepton.sh")"
done
for fn in get_baked_app_data_dir app_install_complete_path app_apk_set_matches is_app_baked app_install_needed; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/baking.sh")"
done
for fn in extract_app_mount_dir extract_app_hash; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/app_metadata.sh")"
done
for fn in lepton_tell_player lepton_notice_player lepton_game_title; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/utils.sh")"
done
eval "$(grep '^LEPTON_NOTICE_LINE=' "$repo/compat_tool/liblepton/utils.sh")"
for fn in lepton_managed_app lepton_managed_profile lepton_managed_check_reset; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/android_library.sh")"
done
for fn in google_play_mode lepton_session_name lepton_rootfs_dir rootfs_has_leptronator; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/google_games.sh")"
done
for fn in safe_storage_link lepton_tell_player_shared continue_boot_after_bake; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/mounting.sh")"
done
print() { printf '%s' "$*"; }
# Never scan the real installed tools. Refusal messages go to the file the
# Gamescope bridge would pass (LEPTON_MESSAGE_FILE), only when a test sets it.
unset LEPTON_MESSAGE_FILE
mkdir -p "$work/data"
export XDG_DATA_HOME="$work/data" XDG_CACHE_HOME="$work/cache"
export LEPTON_RUNTIME_HELPER="$repo/compat_tool/tools/lepton_runtime.py"
msg() { : > "$work/dialog"; LEPTON_MESSAGE_FILE="$work/dialog" "$@"; }
println() { printf '%s\n' "$*" >> "$work/messages"; }
is_app() { true; }
# The status page runs inside the container; record what it would show.
lepton_show_status() { printf 'status: %s\n' "$1" >> "$work/messages"; }
is_sysbake() { return 1; }
is_steamlaunch() { [[ "$LEPTON_CONTEXT" == steamlaunch-* ]]; }
extract_app_id() { echo com.example.game; }
get_app_id() { echo com.example.game; }
get_apk_path() { echo "$work/game.apk"; }
get_app_mount_dir() { extract_app_mount_dir; }
kill_container() { :; }
findmnt() { if [[ "${MOUNTED:-no}" == yes ]]; then echo "$work overlay upperdir=$baked"; fi; }
timeout() { while [[ "$1" == --* ]]; do shift; done; shift; "$@"; }
lepton_try_acquire_lock() { :; }
podman() {
    echo "$*" >> "$work/podman.log"
    case "$1 ${2:-}" in
        'container exists') return "${CONTAINER_EXISTS:-1}" ;;
        'container inspect') [[ "${CONTAINER_EXISTS:-1}" == 0 ]] || return 125; echo "${RUNNING:-false}" ;;
        'unshare rm') [[ "${UNSHARE_FAIL:-no}" != yes ]] || return 1; shift; "$@" ;;
        'rm -f'|'rm lepton-'*) return 0 ;;
        *) return 0 ;;
    esac
}
# The reset itself runs in the real runtime helper (android_profiles.py) with
# a stand-in Podman: no containers, no mounts in its namespace.
lepton_library_helper() { python3 -E "$repo/compat_tool/tools/android-library-runtime" "$@"; }
cat > "$work/podman-fake" <<'PODMAN'
#!/bin/sh
case "$1 $2" in
    'ps '*) echo '[]' ;;
    'unshare cat') exit 0 ;;
    'unshare '*) shift; exec "$@" ;;
    *) exit 125 ;;
esac
PODMAN
chmod +x "$work/podman-fake"
export LEPTON_PODMAN="$work/podman-fake"
export LEPTON_DIR="$work/tool/liblepton" LEPTON_CONTEXT=steamlaunch-123 SteamAppId=123
export LEPTON_TEST_ROOTFS="$work/rootfs" STEAM_COMPAT_DATA_PATH="$work/compatdata/123"
LEPTON_TOOL_SYSBAKE="$work/sysbake" BAKED_SYSTEM_DATA_DIR="$work/sysbake"
baked="$STEAM_COMPAT_DATA_PATH/baked"
mkdir -p "$LEPTON_DIR" "$LEPTON_TEST_ROOTFS/system/framework" "$LEPTON_TEST_ROOTFS/vendor" "$BAKED_SYSTEM_DATA_DIR/system" "$STEAM_COMPAT_DATA_PATH"
echo android > "$LEPTON_TEST_ROOTFS/system/build.prop"
echo vendor > "$LEPTON_TEST_ROOTFS/vendor/build.prop"
echo services > "$LEPTON_TEST_ROOTFS/system/framework/services.jar"
echo packages > "$LEPTON_TOOL_SYSBAKE/system/packages.xml"
echo apk > "$work/game.apk"
code='/data/app/~~92IMBVGz9LPLyu0rqw6EQA==/com.example.game-eL88PbfLTRbkvc0bFKfWAQ=='
check_kept_app_data
# A new profile is pinned to the runtime it starts on (image and base ids).
profile_field() { python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(eval(sys.argv[2], {"d": d}))' "$baked/profile.json" "$1"; }
[[ "$(profile_field 'd["state"]')" == ready && "$(profile_field 'd["app"]["package"]')" == com.example.game ]]
[[ "$(profile_field 'd["runtime"]["legacy_fingerprint"]')" == "$(cat "$baked/lepton-runtime-fingerprint")" ]]
profile_id="$(profile_field 'd["profile_id"]')"
grep -q 'Profile pinned to this runtime: profile_id=' "$work/messages"
# Its own verified copy of this tool's base is preserved in lepton-base/
# before any Android data exists, and the launch mounts that copy, held
# shared for the launch's lifetime.
base_id="$(profile_field 'd["runtime"]["base_id"]')"
preserved="$STEAM_COMPAT_DATA_PATH/lepton-base/$base_id/sysbake"
[[ "$(profile_field 'd["base"]["store"]')" == profile && "$BAKED_SYSTEM_DATA_DIR" == "$preserved" ]]
[[ "$(cat "$preserved/system/packages.xml")" == packages && -f "$STEAM_COMPAT_DATA_PATH/lepton-base/$base_id/base.json" ]]
[[ "$LEPTON_BASE_HOLD" == "$STEAM_COMPAT_DATA_PATH/lepton-base/$base_id" ]] && kill -0 "$LEPTON_BASE_HOLD_PID"
grep -qx "Android base: $preserved" "$work/messages"
mkdir -p "$baked/data_overlay/system/users/0" "$baked/data_overlay/user/0/com.example.game/shared_prefs" "$baked/app_overlay" "$STEAM_COMPAT_DATA_PATH/external"
save="$baked/data_overlay/user/0/com.example.game/shared_prefs/KorgeNativeStorage.xml"
echo 'board=2048;level=7' > "$save"
echo shared > "$STEAM_COMPAT_DATA_PATH/external/save"
printf 'ABX\0\x2fR%s/\x00' "$code" > "$baked/data_overlay/system/packages.xml"
cp "$work/game.apk" "$baked/app_overlay/base.apk"
# Single-APK installs overlay the game's whole folder, rename its APK to base.apk
# and delete the other APKs, leaving overlay whiteouts (0:0 character devices)
# in app_overlay, as on the Deck. They are not installed code.
mknod "$baked/app_overlay/game.apk" c 0 0
mknod "$baked/app_overlay/OtherGame-arm64.apk" c 0 0
extract_app_hash > "$baked/app_hash"
touch "$baked/app_install_complete"
assert_saved() { [[ "$(cat "$save")" == 'board=2048;level=7' && "$(cat "$STEAM_COMPAT_DATA_PATH/external/save")" == shared ]]; }
refuses() {
    assert_status 1 check_kept_app_data
    # Also check the process-local reuse flag. The strict invocation above
    # verifies failures before this intentional status capture disables -e.
    local status=0
    check_kept_app_data || status=$?
    [[ "$status" == 1 && -z "$APP_REUSE_VALIDATED" ]]
    assert_saved
}
# Exercise the launcher's actual teardown body for session lengths and a signal.
eval "$(sed -n '/^        function teardown()/,/^        }/p' "$repo/compat_tool/lepton")"
eval "$(sed -n '/^        function handle_signal()/,/^        }/p' "$repo/compat_tool/lepton")"
strace_enabled() { return 1; }
uninherit_lepton_lock() { :; }
logcat_debug_dir() { echo "$work/logcat"; }
dump_logcat() { :; }
ndk_note_early_exit() { echo early >> "$work/early"; }
stop_lepton_hotplug_watcher() { :; }
logcat_debug() { :; }
log_moved_dirs() { :; }
kill_descendants() { :; }
MOVED_INACCESSIBLE=''
check_kept_app_data
# Android 14 renames packages.xml aside while rewriting it at boot. A post-start
# re-check during that window must not reinstall over a validated profile.
mv "$baked/data_overlay/system/packages.xml" "$work/packages-booting"
if app_install_needed; then echo 'FAIL: validated profile reinstalled after start'; exit 1; fi
if (APP_REUSE_VALIDATED=''; ! app_install_needed); then echo 'FAIL: unvalidated missing install not detected'; exit 1; fi
mv "$work/packages-booting" "$baked/data_overlay/system/packages.xml"
[[ -e "$baked/app_install_complete" ]]; assert_saved
for scenario in normal short long crash invalid-short; do
    LEPTON_PREFIX="$(mktemp -d /tmp/lepton-context.XXXXXXXXXX)"
    LEPTON_PREFIX_OWNED=$LEPTON_PREFIX
    mkdir -p "$baked/data_workdir/work" "$baked/app_workdir/work"
    app_start_time=$(( $(date +%s) - 90 ))
    case "$scenario" in short|crash|invalid-short) app_start_time=$(( $(date +%s) - 10 ));; esac
    [[ "$scenario" != invalid-short ]] || mv "$baked/app_install_complete" "$work/marker"
    if [[ "$scenario" == crash ]]; then (handle_signal SIGTERM); else (teardown); fi
    [[ ! -e "$LEPTON_PREFIX" && ! -e "$baked/data_workdir" ]]
    assert_saved
    [[ "$scenario" != invalid-short ]] || mv "$work/marker" "$baked/app_install_complete"
done
[[ "$(wc -l < "$work/early")" == 3 ]]
# Legacy opt-out cannot authorise a reset; release metadata never invalidates.
LEPTON_KEEP_APP_DATA=false check_kept_app_data
printf 'compat_tool:new,rootfs:new,sdk:34' > "$baked/app_last_depot_version"
check_kept_app_data; assert_saved
# Identical APK, newer mtime; changed content refuses without touching saves.
touch -d '+2 days' "$work/game.apk"; check_kept_app_data
echo update >> "$work/game.apk"; refuses
sed -i '$d' "$work/game.apk"; check_kept_app_data
# Missing marker, unknown binary metadata, missing code path, missing code.
mv "$baked/app_install_complete" "$work/marker"; refuses
mv "$work/marker" "$baked/app_install_complete"
cp "$baked/data_overlay/system/packages.xml" "$work/packages"
printf 'ABX\0unknown' > "$baked/data_overlay/system/packages.xml"; refuses
cp "$work/packages" "$baked/data_overlay/system/packages.xml"
mv "$baked/app_overlay/base.apk" "$work/code"; refuses
mv "$work/code" "$baked/app_overlay/base.apk"
# profile.json decides, not the legacy fingerprint file (R13): a missing or
# different one is no reason to refuse, and the launch leaves it as it is.
# Another image is refused, and both bytes and old identity are preserved.
stored="$(cat "$baked/lepton-runtime-fingerprint")"
mv "$baked/lepton-runtime-fingerprint" "$work/fingerprint"; check_kept_app_data
[[ ! -e "$baked/lepton-runtime-fingerprint" ]]
echo 0000 > "$baked/lepton-runtime-fingerprint"; check_kept_app_data
[[ "$(cat "$baked/lepton-runtime-fingerprint")" == 0000 ]]
mv "$work/fingerprint" "$baked/lepton-runtime-fingerprint"
echo different >> "$LEPTON_TEST_ROOTFS/system/build.prop"; refuses
[[ "$(cat "$baked/lepton-runtime-fingerprint")" == "$stored" ]]
sed -i '$d' "$LEPTON_TEST_ROOTFS/system/build.prop"; check_kept_app_data
# A refusal tells the player why, inside the game's window, and what to do.
# Another installed tool with the profile's runtime is named; nothing deleted.
old_tool="$work/data/lepton_x86_64_v0_1_0_alpha"
mkdir -p "$old_tool/compat_tool/images/rootfs" "$old_tool/compat_tool/sysbake/system"
cp -a "$LEPTON_TEST_ROOTFS/." "$old_tool/compat_tool/images/rootfs/"
cp "$LEPTON_TOOL_SYSBAKE/system/packages.xml" "$old_tool/compat_tool/sysbake/system/"
echo '{"display_name": "Lepton x86_64 (community) - v0.1.0-alpha"}' > "$old_tool/BUNDLE.json"
mkdir -p "$work/data/unrelated/compat_tool"; echo '{}' > "$work/data/unrelated/BUNDLE.json"
echo different >> "$LEPTON_TEST_ROOTFS/system/build.prop"
rm -f "$work/dialog"; refuses; [[ ! -e "$work/dialog" ]]   # no bridge: log only
msg refuses
grep -q 'com.example.game can.t start with this Lepton tool. Nothing has been deleted.' "$work/dialog"
grep -qx 'Lepton x86_64 (community) - v0.1.0-alpha' "$work/dialog"
grep -q "select that versioned tool in the game's Properties > Compatibility" "$work/dialog"
grep -qx 'LEPTON_RESET_APP_DATA=true %command%' "$work/dialog"
grep -q 'permanently deletes' "$work/dialog"
grep -q "Profile's Android image is in installed tool: Lepton x86_64 (community) - v0.1.0-alpha" "$work/messages"
[[ "$(cat "$baked/lepton-runtime-fingerprint")" == "$stored" && -d "$old_tool/compat_tool/sysbake" ]]
# The creating tool is not installed: reinstall it, or reset (with the warning).
rm -rf "$old_tool"
msg refuses
grep -q 'different Lepton Android build, which is not' "$work/dialog"
if grep -q 'another Lepton tool' "$work/dialog"; then echo 'FAIL: uninstalled tool named'; exit 1; fi
grep -q 'permanently deletes' "$work/dialog"
# After leptron migrate the stored fingerprint names no single tool: the tool
# with the profile's pinned image is named instead (lepton_runtime.py resolve).
cat > "$work/resolve-helper" <<EOF_HELPER
#!/usr/bin/env python3
import json, os, sys
if sys.argv[1:2] == ["resolve"]:
    assert sys.argv[2] == "$(dirname -- "$baked")", sys.argv
    print(json.dumps(dict(status="found", display_name="Lepton v0.5.0 (migrated)", tool="/nowhere")))
    sys.exit(0)
os.execv(sys.executable, [sys.executable, "-E", "$repo/compat_tool/tools/lepton_runtime.py", *sys.argv[1:]])
EOF_HELPER
LEPTON_RUNTIME_HELPER="$work/resolve-helper" msg refuses
grep -qx 'Lepton v0.5.0 (migrated)' "$work/dialog"
grep -q 'select that versioned tool' "$work/dialog"
grep -q 'leptron migrate' "$work/dialog"
grep -q "Profile's Android image is in installed tool: Lepton v0.5.0 (migrated)" "$work/messages"
[[ "$(cat "$baked/lepton-runtime-fingerprint")" == "$stored" ]]
# Only a regular file is written, never through a symlink.
ln -s "$work/elsewhere" "$work/dialog-link"
LEPTON_MESSAGE_FILE="$work/dialog-link" refuses; [[ ! -e "$work/elsewhere" ]]; rm "$work/dialog-link"
sed -i '$d' "$LEPTON_TEST_ROOTFS/system/build.prop"; check_kept_app_data
# Changed APK: explains the mismatch and the same two choices.
echo update >> "$work/game.apk"
msg refuses
grep -q 'its APK no longer matches the copy installed' "$work/dialog"
grep -q 'put back the original APK' "$work/dialog" && grep -q 'permanently deletes' "$work/dialog"
sed -i '$d' "$work/game.apk"
msg check_kept_app_data; [[ ! -s "$work/dialog" ]]   # valid profile: no message
# Android data made before profile.json (before v0.5.0) is unsupported: it is
# refused with an explanation and the explicit reset, never adopted; damaged
# metadata or an unfinished operation never mounts either.
mv "$baked/profile.json" "$work/profile.json"
msg refuses
grep -q 'made by a Lepton build from' "$work/dialog" && grep -q 'Nothing has been' "$work/dialog"
grep -qx 'LEPTON_RESET_APP_DATA=true %command%' "$work/dialog"
[[ ! -e "$baked/profile.json" && "$(cat "$baked/lepton-runtime-fingerprint")" == "$stored" ]]
mv "$work/profile.json" "$baked/profile.json"
echo '{"schema": 1' > "$work/damaged.json"; cp "$baked/profile.json" "$work/profile.json"
cp "$work/damaged.json" "$baked/profile.json"
msg refuses; grep -q 'cannot be read' "$work/dialog"
python3 - "$work/profile.json" "$baked/profile.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1])); data["state"] = "migrating"
json.dump(data, open(sys.argv[2], "w"))
PY
msg refuses; grep -q 'leptron profiles recover' "$work/dialog"
cp "$work/profile.json" "$baked/profile.json"; check_kept_app_data
cp "$LEPTON_TOOL_SYSBAKE/system/packages.xml" "$work/sys-packages"
# Another base in the tool (same image) no longer matters: the profile
# launches from its own preserved copy, unchanged.
echo new-sysbake > "$LEPTON_TOOL_SYSBAKE/system/packages.xml"; check_kept_app_data; assert_saved
[[ "$BAKED_SYSTEM_DATA_DIR" == "$preserved" && "$(cat "$preserved/system/packages.xml")" == packages ]]
# A missing or damaged preserved base is refused, told apart, and never
# replaced by a different base; nothing is deleted.
mv "$STEAM_COMPAT_DATA_PATH/lepton-base/$base_id" "$work/kept-base"
msg refuses; grep -q 'is missing' "$work/dialog"; grep -q 'A different base is never used' "$work/dialog"
LEPTON_RECOVER_BASE=true msg refuses   # the tool's base is not identical: no recovery
[[ ! -e "$preserved" ]]
cp "$work/sys-packages" "$LEPTON_TOOL_SYSBAKE/system/packages.xml"
msg refuses; grep -q 'LEPTON_RECOVER_BASE=true %command%' "$work/dialog"
# Recovery while this launch still holds the base is refused (busy); in a new
# launch, confirmed, it copies the identical base from the installed tool.
mv "$work/kept-base" "$STEAM_COMPAT_DATA_PATH/lepton-base/$base_id"
echo damaged >> "$preserved/system/packages.xml"
msg refuses; grep -q '^is damaged' "$work/dialog"
LEPTON_RECOVER_BASE=true msg refuses; grep -qi 'in use' "$work/dialog"
kill "$LEPTON_BASE_HOLD_PID"; wait "$LEPTON_BASE_HOLD_PID" 2>/dev/null || true; LEPTON_BASE_HOLD=
LEPTON_RECOVER_BASE=true check_kept_app_data; assert_saved
[[ "$(cat "$preserved/system/packages.xml")" == packages ]]
ls -d "$STEAM_COMPAT_DATA_PATH/lepton-base/.damaged-"* >/dev/null   # kept aside, never deleted
check_kept_app_data
mv "$LEPTON_TEST_ROOTFS/system/framework/services.jar" "$work/services"; refuses
mv "$work/services" "$LEPTON_TEST_ROOTFS/system/framework/services.jar"
# Actual install_app failure via fake ADB (the existing profile remains intact).
cat > "$work/adb" <<'ADB'
#!/bin/bash
case "$*" in *'install -g'*) exit 1;; esac
exit 0
ADB
chmod +x "$work/adb"
ADB="$work/adb"
apkm_split_paths() { :; }
uninherit_lepton_lock() { :; }
adb_port() { echo 5555; }
lepton_adb_key() { echo "$work/adbkey"; }
apk_path_in_container() { return 1; }
podman_attach() { :; }
assert_status 1 install_app
assert_saved
# continue_boot must never reset private storage.
continue_boot_after_bake; assert_saved
grep -qx 'status: Starting the game…' "$work/messages" || { echo "FAIL: resumed boot did not show the starting status"; exit 1; }
# Settings are persistent too; cleanup doesn't unlink them.
echo settings > "$baked/data_overlay/system/users/0/settings_secure.xml"
cleanup_container
[[ "$(cat "$baked/data_overlay/system/users/0/settings_secure.xml")" == settings ]]
# Workdirs retained while container exists, is active, or Podman status unknown.
mkdir -p "$baked/data_workdir/work"
CONTAINER_EXISTS=0 RUNNING=true remove_baked_workdirs
[[ -d "$baked/data_workdir/work" ]]
CONTAINER_EXISTS=125 remove_baked_workdirs
[[ -d "$baked/data_workdir/work" ]]
MOUNTED=yes remove_baked_workdirs
[[ -d "$baked/data_workdir/work" ]]; assert_saved
# Shared links: recognised link is idempotent; unknown link and real directory
# are retained. No recursive deletion or symlink following.
safe_storage_link "$STEAM_COMPAT_DATA_PATH/external" "$work/link"
safe_storage_link "$STEAM_COMPAT_DATA_PATH/external" "$work/link"
msg assert_status 1 safe_storage_link /other "$work/link"
grep -q "a link in its Android shared storage" "$work/dialog"
[[ "$(readlink -- "$work/link")" == "$STEAM_COMPAT_DATA_PATH/external" ]]
mkdir "$work/real"; echo irreplaceable > "$work/real/save"
msg assert_status 1 safe_storage_link /other "$work/real"
grep -q "a file or folder is in the way" "$work/dialog"
[[ "$(cat "$work/real/save")" == irreplaceable ]]
# No implicit reset, no active reset; explicit reset only targets this baked dir.
assert_status 1 clear_baked_app_data error
CONTAINER_EXISTS=0 RUNNING=true LEPTON_RESET_APP_DATA=true msg assert_status 1 check_kept_app_data
grep -q "is still running, so its data was not reset. Nothing was deleted." "$work/dialog"
assert_saved
# The shared reset refuses a profile it cannot certainly reset (here a link
# where Lepton keeps a folder): nothing is deleted, the launch stops.
mkdir -p "$work/elsewhere-internal"; echo precious > "$work/elsewhere-internal/keep"
ln -s "$work/elsewhere-internal" "$STEAM_COMPAT_DATA_PATH/internal"
LEPTON_RESET_APP_DATA=true msg assert_status 1 check_kept_app_data
grep -q "data was not reset: .*not a real folder" "$work/dialog"
assert_saved
[[ "$(cat "$work/elsewhere-internal/keep")" == precious ]]
rm "$STEAM_COMPAT_DATA_PATH/internal"
[[ "$(cat "$baked/lepton-runtime-fingerprint")" == "$stored" ]]
# The reset's new base is prepared before anything is deleted: when it
# cannot be (here no space), nothing is.
cat > "$work/prepare-fails" <<EOF_HELPER
#!/usr/bin/env python3
import os, sys
if sys.argv[1:2] == ["prepare-reset"]:
    print("ERROR: Not enough free space to preserve the Android base", file=sys.stderr)
    sys.exit(1)
os.execv(sys.executable, [sys.executable, "-E", "$repo/compat_tool/tools/lepton_runtime.py", *sys.argv[1:]])
EOF_HELPER
chmod +x "$work/prepare-fails"
LEPTON_RUNTIME_HELPER="$work/prepare-fails" LEPTON_RESET_APP_DATA=true msg assert_status 1 check_kept_app_data
grep -q "was not reset: .*Not enough free space" "$work/dialog" && grep -q 'Nothing was deleted' "$work/dialog"
assert_saved; [[ -d "$preserved" ]]
# A failure in the helper is a failed reset, never a launch.
lepton_library_helper() { return 1; }
LEPTON_RESET_APP_DATA=true msg assert_status 1 check_kept_app_data
grep -q "data was not reset" "$work/dialog"
assert_saved
lepton_library_helper() { python3 -E "$repo/compat_tool/tools/android-library-runtime" "$@"; }
mkdir -p "$work/compatdata/456/baked"; echo neighbour > "$work/compatdata/456/baked/save"
mkdir -p "$STEAM_COMPAT_DATA_PATH/external/Android/data/com.example.game" "$STEAM_COMPAT_DATA_PATH/internal/com.example.game"
echo app-files > "$STEAM_COMPAT_DATA_PATH/external/Android/data/com.example.game/save.dat"
: > "$work/dialog"
LEPTON_MESSAGE_FILE="$work/dialog" LEPTON_RESET_APP_DATA=true check_kept_app_data
[[ ! -e "$save" && "$(cat "$work/compatdata/456/baked/save")" == neighbour ]]
# Same scope as leptron profiles reset: Android/ in shared storage and
# internal/ go; the rest of shared storage stays.
[[ ! -e "$STEAM_COMPAT_DATA_PATH/external/Android" && ! -e "$STEAM_COMPAT_DATA_PATH/internal" ]]
[[ "$(cat "$STEAM_COMPAT_DATA_PATH/external/save")" == shared ]]
[[ "$(head -n 1 "$work/dialog")" == '#lepton-notice' ]] && grep -q 'Remove LEPTON_RESET_APP_DATA=true' "$work/dialog"
# A reset keeps the profile's identity and pins it again to the tool in use.
[[ "$(profile_field 'd["profile_id"]')" == "$profile_id" && "$(profile_field 'd["history"][-1]["event"]')" == reset ]]
[[ -d "$preserved" ]]
# profile.json cannot be written for a new profile: Android is not started
# (data it created could never be launched again) and the folder, holding
# only the fingerprint, still counts as new on the next launch.
cat > "$work/record-fails" <<EOF_HELPER
#!/usr/bin/env python3
import os, sys
if sys.argv[1:2] == ["record-new"]:
    print("ERROR: disk full", file=sys.stderr)
    sys.exit(1)
os.execv(sys.executable, [sys.executable, "-E", "$repo/compat_tool/tools/lepton_runtime.py", *sys.argv[1:]])
EOF_HELPER
STEAM_COMPAT_DATA_PATH="$work/compatdata/789" LEPTON_RUNTIME_HELPER="$work/record-fails" msg assert_status 1 check_kept_app_data
grep -q 'could not record which Android runtime' "$work/dialog" && grep -q 'disk full' "$work/dialog"
[[ ! -e "$work/compatdata/789/baked/profile.json" ]]
! STEAM_COMPAT_DATA_PATH="$work/compatdata/789" existing_app_profile
# Source invariant: a single deletion caller, solely under explicit reset.
[[ "$(rg -c 'clear_baked_app_data "' "$repo/compat_tool/liblepton/liblepton.sh")" == 1 ]]
! rg -q 'clear_baked_app_data|rm -rf /data/data' "$repo/compat_tool/lepton" "$repo/compat_tool/liblepton/mounting.sh"
echo 'PASS: preservation, validation refusal explained to the player (installed original tool named; reset warning), timestamp/version independence, failed install, fingerprint switch-back, storage paths, settings, explicit reset isolation'
