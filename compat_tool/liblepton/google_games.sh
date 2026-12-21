#!/bin/bash
# SPDX-License-Identifier: MIT
# x86_64 port: Google games and split-APK bundles on the normal Steam launch
# path (Valve's flow, kept app data in the game's compatdata):
#   - .apkm bundles: unpacked once into compatdata and installed in one package
#     session; Valve's post-install hook keeps all splits;
#   - LEPTON_GOOGLE_SIGNIN=true: install the game but open the Play Store
#     (sign-in is kept with the game's data);
#   - games marked as needing Google services refuse non-GApps tools;
#   - Google Play launcher: a Steam shortcut whose target is a *.lepton-launch
#     file starts Android without an APK and opens Google Play. Games installed
#     from the Play Store live in that shortcut's Android data (compatdata),
#     and Android keeps running, whatever app is open, until Steam's Stop.

PLAY_STORE_PACKAGE="com.android.vending"

# Set only by prepare_launch_file for this launch; never inherited.
LEPTON_LAUNCH_PACKAGE=""
export -n LEPTON_LAUNCH_PACKAGE

function lepton_rootfs_dir() { print "${LEPTON_TEST_ROOTFS:-${LEPTON_DIR}/../images/rootfs}"; }

function rootfs_has_google_services()
{
    [[ -f "$(lepton_rootfs_dir)/system/product/priv-app/PrebuiltGmsCore/PrebuiltGmsCore.apk" ]]
}

function google_services_query()
{
    local deadline="$1" remaining
    shift
    remaining=$((deadline - SECONDS))
    # Leave one second for timeout to kill a probe that ignores SIGTERM.
    ((remaining > 1)) || return 1
    ((remaining > 6)) && remaining=6
    timeout --kill-after=1 "$((remaining - 1))" podman exec "$@"
}

function google_services_package_unfrozen()
{
    local frozen
    frozen="$(google_services_query "$2" "$1" /system/bin/dumpsys package frozen)" || return 1
    [[ "$frozen" == *'Frozen packages:'* && "$frozen" != *'package=com.google.android.gms,'* ]]
}

function google_services_wait_marker()
{
    print "$(get_baked_app_data_dir)/lepton-google-services-wait"
}

function google_services_wait_pending()
{
    [[ -f "$(google_services_wait_marker)" ]]
}

function prepare_google_services_for_game()
{
    wait_for_initial_google_services_update
    if google_services_wait_pending; then
        rm -f -- "$(google_services_wait_marker)"
    fi
}

# Play Store updates the bundled Play Services on a clean, online profile.
# Clients that already loaded its code can terminate during that replacement.
# Keep the game behind Android's existing app-baked gate until provisioning
# settles. Offline, storeless and already provisioned profiles skip the wait.
function wait_for_initial_google_services_update()
{
    rootfs_has_google_services &&
        [[ -f "$(lepton_rootfs_dir)/system/product/priv-app/Phonesky/Phonesky.apk" ]] &&
        ! google_signin_mode || return 0

    local container="lepton-${LEPTON_CONTEXT}" package_path stable_path="" deadline=$((SECONDS + 90))
    package_path="$(google_services_query "$deadline" "$container" /system/bin/pm path com.google.android.gms)" || return 0
    case "$package_path" in
        package:/system/product/priv-app/PrebuiltGmsCore/*)
            google_services_query "$deadline" "$container" /system/bin/dumpsys connectivity |
                awk '/^Active default network: [0-9]+$/ { network = $NF }
                     network && index($0, "NetworkAgentInfo{network{" network "}") &&
                         /[& ]VALIDATED([& ]|$)/ { validated = 1 }
                     END { exit !validated }' || return 0 ;;
        package:/data/app/*)
            if google_services_package_unfrozen "$container" "$deadline"; then return 0; fi ;;
        *) return 0 ;;
    esac

    # The APK install is already committed. Keep the game behind the launch
    # gate if Steam stops Android before this readiness check completes.
    touch -- "$(google_services_wait_marker)"
    println "Waiting for the initial Google Play Services update (up to 90 seconds)"
    unlock_lepton
    while ((SECONDS + 1 < deadline)); do
        package_path="$(google_services_query "$deadline" "$container" /system/bin/pm path com.google.android.gms)" || break
        # Package Manager can publish the new path before unfreezing the
        # package. Starting a client then can force-stop the client too.
        if [[ "$package_path" == package:/data/app/* ]] && google_services_package_unfrozen "$container" "$deadline"; then
            if [[ "$package_path" == "$stable_path" ]]; then
                println "Google Play Services update installed and ready"
                lock_lepton
                return 0
            fi
            stable_path="$package_path"
        else
            stable_path=""
        fi
        ((SECONDS + 1 < deadline)) || break
        sleep 2
    done
    lock_lepton
    if ((SECONDS + 1 >= deadline)); then
        println "Google Play Services readiness timed out before launch (90-second limit)"
    else
        println "Google Play Services update was not confirmed before launch"
    fi
}

function rootfs_has_leptronator()
{
    local rootfs
    rootfs="$(lepton_rootfs_dir)"
    [[ -f "$rootfs/system/lib64/libberberis_arm64.so" ]] &&
        grep -qx 'ro.dalvik.vm.native.bridge=libberberis_arm64.so' "$rootfs/system/build.prop"
}

function rootfs_has_arm_translation()
{
    [[ -f "$(lepton_rootfs_dir)/system/lib64/libndk_translation.so" ]] || rootfs_has_leptronator
}

function is_apkm_path() { [[ "${1,,}" == *.apkm ]]; }

function google_signin_mode() { [[ "${LEPTON_GOOGLE_SIGNIN:-false}" == true ]]; }

function is_launch_file_path() { [[ "${1,,}" == *.lepton-launch ]]; }

# True for a Google Play launcher session (no APK; is_app is false).
function google_play_mode() { [[ -n "${LEPTON_LAUNCH_PACKAGE:-}" ]]; }

# Name used in messages when there is no game package.
function lepton_session_name()
{
    if google_play_mode; then print "Google Play"; else print "$(get_app_id)"; fi
}

# Read a launch file (written by leptron steam add --google-play): KEY=VALUE
# lines, '#' comments. Only "package=com.android.vending" is supported. The
# Android data belongs to the Steam shortcut (compatdata), not to the package.
function prepare_launch_file()
{
    local FILE="$1" PACKAGE
    [[ -n "${STEAM_COMPAT_DATA_PATH:-}" ]] ||
        die "The Google Play launcher needs a Steam launch (STEAM_COMPAT_DATA_PATH)."
    [[ -f "${FILE}" && -r "${FILE}" ]] ||
        die "Cannot read the Google Play launch file: ${FILE}" \
            "Add Google Play to Steam again with \"Leptron: Add Google Play to Steam\"."
    PACKAGE="$(sed -n 's/^package=\([A-Za-z0-9_.]*\)[[:space:]]*$/\1/p' -- "${FILE}" | head -n 1)"
    [[ "${PACKAGE}" == "${PLAY_STORE_PACKAGE}" ]] ||
        die "Unsupported launch file (only Google Play can be opened this way): ${FILE}"
    rootfs_has_google_services ||
        die "Google Play needs a Lepton tool with Google services (a GApps bundle)." \
            "Select a Lepton GApps tool in the shortcut's Properties > Compatibility. Nothing has been deleted."
    LEPTON_LAUNCH_PACKAGE="${PACKAGE}"
}

# Package whose process decides when the session ends (process observer).
function lepton_observed_app_id()
{
    if google_signin_mode; then print "${PLAY_STORE_PACKAGE}"; else print "$(get_app_id)"; fi
}

# The command the app-launch rc runs once the app is installed (or, for the
# Google Play launcher, once Android is ready).
function lepton_launch_commands()
{
    if google_play_mode || google_signin_mode; then
        print "am start -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p ${LEPTON_LAUNCH_PACKAGE:-${PLAY_STORE_PACKAGE}}"
    elif [[ -n "${LEPTON_MANAGED_APP:-}" ]]; then
        # Android can reject a launch even after a successful installation.
        # Only signal a successful Activity Manager start to the host.
        print "am start -W $(get_app_id)/$(get_app_activity) | grep -Fx 'Status: ok' && touch /data/lepton-on-app-start"
    else
        print "$(run_app_commands "$(get_app_id)" "$(get_app_activity)" no-force-stop)"
    fi
}

# Unpack an .apkm into ${STEAM_COMPAT_DATA_PATH}/lepton-apkm/<hash>/ (base.apk,
# the chosen ABI split, language/density/feature splits). Kept between
# launches so the installed app counts as unchanged; a new bundle replaces it.
function prepare_apkm()
{
    local APKM="$1" KEY CACHE_ROOT CACHE ABI
    [[ -n "${STEAM_COMPAT_DATA_PATH:-}" ]] || die "Split-APK bundles (.apkm) need a Steam launch (STEAM_COMPAT_DATA_PATH)."
    LEPTON_APKM_HASH="$(sha256sum "${APKM}" | cut -d' ' -f1)" || die "Cannot read ${APKM}"
    export LEPTON_APKM_HASH
    KEY="${LEPTON_APKM_HASH:0:16}"
    CACHE_ROOT="${STEAM_COMPAT_DATA_PATH}/lepton-apkm"
    CACHE="${CACHE_ROOT}/${KEY}"
    if [[ ! -f "${CACHE}/base.apk" ]]; then
        mkdir -p -- "${CACHE_ROOT}"
        # Only this key's unfinished scratch copy; completed caches are kept.
        rm -rf -- "${CACHE}.tmp"
        lepton_library_helper unpack "${APKM}" "${CACHE}.tmp" ||
            die "Cannot unpack ${APKM} (expected an APKMirror-style bundle with base.apk)."
        mv -T -- "${CACHE}.tmp" "${CACHE}"
    fi
    ABI="$(cat "${CACHE}/lepton-abi" 2>/dev/null || echo none)"
    if [[ "${ABI}" == arm64-v8a ]] && ! rootfs_has_arm_translation; then
        die "This game only contains ARM64 code. Select a Lepton tool with ARM translation in the game's Properties > Compatibility."
    fi
    export LEPTON_APKM_DIR="${CACHE}"
    export APP_PATH="${CACHE}/base.apk"
}

# The split APKs to install next to base.apk (one per line).
function apkm_split_paths()
{
    [[ -n "${LEPTON_APKM_DIR:-}" ]] || return 0
    compgen -G "${LEPTON_APKM_DIR}/*.apk" | grep -v '/base\.apk$' || true
}
