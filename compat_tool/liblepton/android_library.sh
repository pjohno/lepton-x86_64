#!/bin/bash
# SPDX-License-Identifier: MIT
#
# Android Library support for the launcher. Two installation routes exist:
#
#   managed  an APK in the configured Android Library. Android's package
#            manager installs it natively in the profile (/data/app), so
#            Android verifies and updates it and keeps its data.
#   legacy   any other APK, Steam-distributed games and existing profiles:
#            Valve's baked overlay route in liblepton.sh/baking.sh.
#
# The rest of the launcher asks lepton_managed_app and calls the
# lepton_managed_* functions below instead of testing library variables.
#
# A launch is a managed launch when its target is a library app's APK,
# ROOT/PACKAGE/PACKAGE.apk(m) with a valid ROOT/.lepton-library.json: the
# shortcut itself says so. No settings are read, so library games start
# without Leptron (or with Leptron's settings missing or naming another
# library). Nothing is shared from the library automatically.

LEPTON_LIBRARY_ROOT=        # the library of a managed launch
LEPTON_MANAGED_APP=         # library directory of a managed launch
LEPTON_MANAGED_OBB=
LEPTON_MANAGED_ACTIVITY=
LEPTON_LIBRARY_LOCKFD=
LEPTON_LIBRARY_RESOLVED=

function lepton_library_helper()
{
    python3 -E "${LEPTON_DIR}/../tools/android-library-runtime" "$@"
}

function lepton_managed_app()
{
    [[ -n "${LEPTON_MANAGED_APP:-}" ]]
}

# Decide, once per launch, whether TARGET is a library app. A damaged
# library marker, or a missing game file, stops the launch: neither is
# guessed past.
function lepton_library_resolve()
{
    local TARGET="${1:-}" DETAILS MESSAGE MESSAGE_FILE
    [[ -z "$LEPTON_LIBRARY_RESOLVED" ]] || return 0
    LEPTON_LIBRARY_RESOLVED=1
    is_sysbake && return 0
    [[ -n "$TARGET" ]] || return 0
    MESSAGE_FILE="$(mktemp)"
    if ! DETAILS="$(lepton_library_helper recognise -- "$TARGET" 2>"$MESSAGE_FILE")"; then
        MESSAGE="$(tail -n 1 -- "$MESSAGE_FILE")"
        rm -f -- "$MESSAGE_FILE"
        die "${MESSAGE#Android Library: }"
    fi
    rm -f -- "$MESSAGE_FILE"
    [[ -n "$DETAILS" ]] || return 0
    LEPTON_LIBRARY_ROOT="$DETAILS"
    lepton_managed_resolve "$TARGET"
}

function lepton_managed_resolve()
{
    local DETAILS
    exec {LEPTON_LIBRARY_LOCKFD}<"$LEPTON_LIBRARY_ROOT"
    flock -sn "$LEPTON_LIBRARY_LOCKFD" ||
        die "The Android Library is busy (another Lepton operation is changing it). Try again when it has finished."
    # Values come on stdout, one per line; messages on stderr are logged
    # (for example a finished interrupted update), and the last one explains
    # a failure.
    local MESSAGES MESSAGE_FILE
    MESSAGE_FILE="$(mktemp)"
    if ! DETAILS="$(lepton_library_helper app -- "$LEPTON_LIBRARY_ROOT" "$1" 2>"$MESSAGE_FILE")"; then
        MESSAGES="$(cat -- "$MESSAGE_FILE")"
        rm -f -- "$MESSAGE_FILE"
        die "The Android Library could not check this game. Nothing was changed." "${MESSAGES##*$'\n'}"
    fi
    MESSAGES="$(cat -- "$MESSAGE_FILE")"
    rm -f -- "$MESSAGE_FILE"
    [[ -z "$MESSAGES" ]] || println "$MESSAGES"
    [[ -n "$DETAILS" ]] || return 0
    {
        IFS= read -r LEPTON_MANAGED_APP
        IFS= read -r LEPTON_MANAGED_OBB
        IFS= read -r LEPTON_MANAGED_ACTIVITY || true
        local OPTIONAL_SHARING SWITCHES SWITCH
        IFS= read -r OPTIONAL_SHARING || true
        if [[ ! -v LEPTON_SHARED_FOLDERS && -n "$OPTIONAL_SHARING" ]]; then
            LEPTON_SHARED_FOLDERS="$OPTIONAL_SHARING"
        fi
        # The app's saved switches (hardware video, controller hotplug); a
        # launch option the person set wins. An older helper prints none.
        IFS= read -r SWITCHES || true
        for SWITCH in $SWITCHES; do
            case "$SWITCH" in
                LEPTON_VIDEO_HWACCEL=true|LEPTON_VIDEO_HWACCEL=false|\
                LEPTON_GAMEPAD_HOTPLUG=true|LEPTON_GAMEPAD_HOTPLUG=false)
                    if [[ ! -v "${SWITCH%%=*}" ]]; then
                        printf -v "${SWITCH%%=*}" '%s' "${SWITCH#*=}"
                        println "Android Library: the app's saved setting ${SWITCH}"
                    fi ;;
            esac
        done
    } <<< "${DETAILS}"$'\n'
    # Start the launcher activity of the version this launch installs; an
    # update can rename it.
    [[ -z "$LEPTON_MANAGED_ACTIVITY" ]] || APP_ACTIVITY="$LEPTON_MANAGED_ACTIVITY"
    println "Android Library: managed launch of $LEPTON_MANAGED_APP"
}

# Profile safety (check_kept_app_data): a managed profile keeps a receipt of
# what Android verified; an unmanaged launch must not reuse that profile.
function lepton_managed_profile()
{
    local DIR="$1" MODE="$2"
    if ! lepton_managed_app; then
        [[ ! -e "$DIR/lepton-managed.json" ]] && return 0
        die "This profile belongs to an Android Library app, but the launch is not a library launch. Nothing was changed." \
            "Launch it from its library shortcut (its APK in the Android Library), or check that the library's drive is connected."
    fi
    lepton_library_helper profile "$DIR" "$(get_app_id)" "$MODE"
}

# LEPTON_RESET_APP_DATA for a library app resets only its profile, like any
# other (clear_baked_app_data). The library is available and this launch
# holds its shared lock, so no leptron operation runs meanwhile; the APK,
# OBBs, metadata, artwork and Steam shortcut are outside the profile. The
# next steps create a new receipt and install the library version afresh.
# leptron apply only updates an installed profile, so it never resets one.
function lepton_managed_check_reset()
{
    lepton_managed_app || return 0
    [[ "${LEPTON_LIBRARY_APPLY_ONLY:-false}" != true ]] ||
        die "Applying an update (leptron apply, lepton-runtime launch --apply-only) does not reset game data, and LEPTON_RESET_APP_DATA=true is set. Nothing was changed." \
            "Unset LEPTON_RESET_APP_DATA, or reset the profile with: $(lepton_runtime_command) reset --profile PROFILE"
    [[ -n "${LEPTON_LIBRARY_LOCKFD:-}" ]] ||
        die "The Android Library is not locked for this launch, so its game data was not reset. Nothing was changed."
    println "Android Library: resetting the profile of $LEPTON_MANAGED_APP; the library files are kept"
}

# Mount entries of a managed launch: Android owns the code in /data/app, so
# there is no app overlay. Library OBBs are mounted read-only.
function lepton_managed_mounts()
{
    [[ -z "$LEPTON_MANAGED_OBB" ]] || podman_mount_entry "$LEPTON_MANAGED_OBB" /lepton/managed-obb ro
}

# Launch rc lines run once the managed install finished (app_baked=1).
function lepton_managed_launch_rc()
{
    println "    exec -- /system/bin/cmd lepton mount_vulkan_layers"
}

# After the session: a normal one counts towards deleting the profile's
# migration backups (#79). The helper checks that the game started and ran
# 30 s or more; a session shorter than that since the container started
# cannot qualify, so it is not asked. Never fails a launch.
function lepton_managed_session_ended()
{
    local STARTED="$1"
    lepton_managed_app || return 0
    [[ "${LEPTON_LIBRARY_APPLY_ONLY:-false}" != true ]] || return 0
    [[ -n "$STARTED" ]] && (( EPOCHSECONDS >= STARTED + 30 )) || return 0
    lepton_library_helper ended "$LEPTON_LIBRARY_ROOT" "$(get_app_id)" "$(get_baked_app_data_dir)" ||
        println "WARNING: could not update the migration backups of $(get_app_id)" >&2
    return 0
}

# Will this launch install or replace the app's code? An install is followed
# by NDK preparation, so the previous translator choice does not apply.
function lepton_managed_install_pending()
{
    lepton_library_helper pending "$LEPTON_LIBRARY_ROOT" "$(get_app_id)" "$(get_baked_app_data_dir)"
}

# Install or update the app with Android's package manager, then prepare its
# installed ARM64 libraries for NDK translation.
function lepton_managed_install()
{
    local -a OPTIONS=() RESULT=()
    local OUT ERR STATUS=0 REASON
    [[ -z "$LEPTON_MANAGED_OBB" ]] || OPTIONS+=(--obb)
    OUT="$(mktemp)" && ERR="$(mktemp)" || return 1
    lepton_library_helper install "${OPTIONS[@]}" "$LEPTON_LIBRARY_ROOT" "$(get_app_id)" \
        "$(get_baked_app_data_dir)" "$LEPTON_CONTEXT" > "$OUT" 2> "$ERR" || STATUS=$?
    cat -- "$ERR" >&2
    mapfile -t RESULT < "$OUT"
    REASON="$(sed -n 's/^Android Library: //p' "$ERR" | tail -n 1)"
    rm -f -- "$OUT" "$ERR"
    if ((STATUS != 0 || ${#RESULT[@]} != 2)); then
        println "ERROR: Android Library installation failed; profile preserved (the reason is above)." >&2
        lepton_tell_player "$(get_app_id) can't start: ${REASON:-its installation failed}" \
            "Nothing has been deleted. The game's launch log has the details."
        return 1
    fi
    if declare -F ndk_prepare_managed_app >/dev/null; then
        ndk_prepare_managed_app "${RESULT[0]}" "${RESULT[1]}"
    fi
}
