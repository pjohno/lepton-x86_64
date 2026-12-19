#!/bin/bash

if [[ "${LIBLEPTON_STRICT:-true}" == "true" ]]; then
    set -euo pipefail
fi
LEPTON_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )

# Global storage locations
LEPTON_ENTRYPOINT="${LEPTON_DIR}/../lepton"
LEPTON_DATA_DIR="${HOME}/.local/share/lepton/contexts"

STEAM_PATH="${HOME}/.local/share/Steam"
STEAMAPPS_PATH="${STEAM_PATH}/steamapps"

APK_AUTO_INSTALL_DIR="${HOME}/lepton_auto_install_apks"

ADB="${LEPTON_ADB:-/usr/lib/android-sdk/platform-tools/adb}"

MDNS_PUBLISH_PATH="${LEPTON_DIR}/mdns_publisher/bin/lepton-mdns-publish"

# Include our libraries of functionality
source "${LEPTON_DIR}/utils.sh"
source "${LEPTON_DIR}/networking.sh"
source "${LEPTON_DIR}/mounting.sh"
source "${LEPTON_DIR}/android_library.sh"
source "${LEPTON_DIR}/app_metadata.sh"
source "${LEPTON_DIR}/google_games.sh"
source "${LEPTON_DIR}/properties.sh"
source "${LEPTON_DIR}/baking.sh"
source "${LEPTON_DIR}/vulkan_layers.sh"
source "${LEPTON_DIR}/perfetto.sh"
source "${LEPTON_DIR}/performance_debugging.sh"
source "${LEPTON_DIR}/gdb.sh"
source "${LEPTON_DIR}/strace.sh"
source "${LEPTON_DIR}/debug.sh"

function steamos_devmode_enabled()
{
    [[ -e "/etc/steamos-devkit-enabled" ]]
}

# Never trust an ownership claim inherited from the caller's environment.
LEPTON_PREFIX_OWNED=
export -n LEPTON_PREFIX_OWNED

function create_prefix()
{
    if [[ -z "${LEPTON_PREFIX:-}" ]]; then
        LEPTON_PREFIX=$(mktemp -d -p /tmp lepton-context.XXXXXXXXXX) || return
        export LEPTON_PREFIX
        # Deliberately not exported: only the invocation that made the folder
        # owns it. An inherited LEPTON_PREFIX is never "ours".
        LEPTON_PREFIX_OWNED="${LEPTON_PREFIX}"
    fi
}

# Ordinary cleanup never owns the Android overlays. Deletion is reset-only.
function prepare_baked_data_for_removal()
{
    remove_baked_workdirs "$@"
}

function profile_has_no_mounts()
{
    local MOUNTS
    MOUNTS="$(findmnt -rn -o TARGET,OPTIONS)" || {
        println "WARNING: cannot inspect mounts; cleanup refused" >&2
        return 1
    }
    [[ "$MOUNTS" != *"$1"* ]]
}

function clear_baked_app_data()
{
    local REASON="$1" DIR BASE
    shift
    [[ "${LEPTON_RESET_APP_DATA:-false}" == true ]] || {
        println "ERROR: refusing profile deletion without LEPTON_RESET_APP_DATA=true" >&2
        return 1
    }
    [[ $# == 0 && -n "${STEAM_COMPAT_DATA_PATH:-}" ]] || return 1
    BASE="$(realpath -e -- "${STEAM_COMPAT_DATA_PATH}")" || return 1
    DIR="$(get_baked_app_data_dir)"
    [[ "$BASE" != / && "$BASE" != "$HOME" && "$DIR" == "${STEAM_COMPAT_DATA_PATH}/baked" && ! -L "$DIR" ]] || return 1
    [[ "$(realpath -m -- "$DIR")" == "$BASE/baked" ]] || return 1
    # Fail closed if Podman cannot establish that this profile is inactive.
    local STATE
    STATE="$(podman container inspect -f '{{.State.Running}}' "lepton-${LEPTON_CONTEXT}" 2>/dev/null)" || {
        local EXISTS_STATUS=0
        podman container exists "lepton-${LEPTON_CONTEXT}" || EXISTS_STATUS=$?
        [[ $EXISTS_STATUS == 1 ]] || return 1
        STATE=false
    }
    [[ "$STATE" == false ]] || {
        println "ERROR: stop the game before resetting" >&2
        lepton_tell_player "$(lepton_session_name) is still running, so its data was not reset. Nothing was deleted." \
            "Quit the game, then launch it again."
        return 1
    }
    podman rm "lepton-${LEPTON_CONTEXT}" >/dev/null 2>&1 || true
    local REMAINING_STATUS=0
    podman container exists "lepton-${LEPTON_CONTEXT}" || REMAINING_STATUS=$?
    [[ $REMAINING_STATUS == 1 ]] || {
        println "ERROR: container removal unverified; reset refused" >&2
        return 1
    }
    if ! profile_has_no_mounts "$BASE"; then
        println "ERROR: profile still mounted; reset refused" >&2
        lepton_tell_player "$(lepton_session_name)'s data is still in use, so it was not reset. Nothing was deleted." \
            "Quit the game, then launch it again."
        return 1
    fi
    # The same reset as leptron profiles reset (lepton_reset.launch_reset):
    # Android's data in baked/, internal/ and Android/ in shared storage go;
    # the rest of shared storage, the runtime fingerprint and everything
    # outside this profile (library APKs, artwork, shortcuts) stay. It checks
    # containers and mounts again, and removes this profile's library receipt.
    println "Explicit reset: ${REASON}; profile: $BASE; shared storage outside Android/ retained"
    local OUTPUT STATUS=0
    OUTPUT="$(lepton_library_helper reset-profile ${LEPTON_LIBRARY_ROOT:+--library "$LEPTON_LIBRARY_ROOT"} -- "$BASE" 2>&1)" || STATUS=$?
    [[ -z "$OUTPUT" ]] || println "$OUTPUT"
    if ((STATUS != 0)); then
        println "ERROR: reset of $BASE refused or incomplete; remaining files preserved; do not launch" >&2
        OUTPUT="${OUTPUT##*$'\n'}"
        lepton_tell_player "$(lepton_session_name)'s data was not reset: ${OUTPUT#Android Library: }" \
            "Files that were not deleted are kept. Launch again with the option to retry, or remove
LEPTON_RESET_APP_DATA=true from the launch options to keep the data."
        return 1
    fi
    local ENTRY
    for ENTRY in "$DIR"/* "$DIR"/.[!.]* "$DIR"/..?*; do
        [[ -e "$ENTRY" || -L "$ENTRY" ]] || continue
        [[ "$ENTRY" == "$DIR/lepton-runtime-fingerprint" || "$ENTRY" == "$DIR/profile.json" ]] || return 1
    done
}

# A reset launch option stays in Steam until the player removes it, and
# every launch with it resets the game again. Say so once the game closes.
function lepton_reset_notice()
{
    println "WARNING: LEPTON_RESET_APP_DATA=true reset this game's Android data. Every launch with this option resets it again; remove it from the launch options."
    lepton_notice_player "$(lepton_session_name) started with fresh Android data: LEPTON_RESET_APP_DATA=true
deleted its saves, sign-ins and settings. Your files in its shared storage
(Documents, Download...) were kept.

Remove LEPTON_RESET_APP_DATA=true from the game's launch options now
(Properties > General). While it is there, every launch deletes the game's
data again."
}

function remove_baked_workdirs()
{
    # A stopped container can still own mounted overlays. Retain workdirs until
    # its removal has succeeded; do not chmod any persistent data.
    local DIR BASE
    BASE="$(get_baked_app_data_dir "$@")"
    [[ ! -L "$BASE" ]] || return 0
    if timeout --foreground --kill-after=1s 3s podman container exists "lepton-${LEPTON_CONTEXT}" </dev/null; then
        println "Retaining overlay workdirs: container still exists"
        return 0
    else
        [[ $? == 1 ]] || { println "WARNING: cannot verify overlay inactivity; workdirs retained" >&2; return 0; }
    fi
    for DIR in "$BASE/data_workdir" "$BASE/app_workdir"; do
        [[ -d "$DIR" && ! -L "$DIR" && "$(realpath -m -- "$DIR")" == "$(realpath -m -- "$BASE")/"* ]] || continue
        if ! profile_has_no_mounts "$BASE"; then
            println "WARNING: overlay still mounted; workdirs retained" >&2
            return 0
        fi
        timeout --foreground --kill-after=1s 8s podman unshare rm -rf --one-file-system -- "$DIR" </dev/null || println "WARNING: could not remove scratch directory $DIR" >&2
    done
}

# Keep the legacy digest format so identical released images remain compatible.
function lepton_runtime_fingerprint()
{
    local ROOTFS="${LEPTON_TEST_ROOTFS:-${LEPTON_DIR}/../images/rootfs}" FILE
    for FILE in "$ROOTFS/system/build.prop" "$ROOTFS/vendor/build.prop" \
        "$ROOTFS/system/framework/services.jar" "$BAKED_SYSTEM_DATA_DIR/system/packages.xml"; do
        [[ -r "$FILE" ]] || { println "ERROR: fingerprint input unreadable: $FILE" >&2; return 1; }
    done
    cat "$ROOTFS/system/build.prop" "$ROOTFS/vendor/build.prop" \
        "$ROOTFS/system/framework/services.jar" "$BAKED_SYSTEM_DATA_DIR/system/packages.xml" | sha256sum | cut -d' ' -f1
}

function existing_app_profile()
{
    local DIR="$(get_baked_app_data_dir)" ENTRY
    [[ ! -L "$DIR" ]] || return 0
    [[ -d "$DIR" ]] || return 1
    [[ -r "$DIR" && -x "$DIR" ]] || return 0
    # Even incomplete/unknown state is valuable. Empty scratch directories are
    # harmless, but their contents are not grounds to assume a fresh profile.
    for ENTRY in "$DIR"/* "$DIR"/.[!.]* "$DIR"/..?*; do
        [[ -e "$ENTRY" || -L "$ENTRY" ]] || continue
        # profile.json (lepton_runtime.py) is the profile's identity and pin,
        # not Android data: a reset keeps it, and the next launch starts afresh.
        [[ "$ENTRY" == "$DIR/lepton-runtime-fingerprint" || "$ENTRY" == "$DIR/profile.json" ]] || return 0
    done
    return 1
}

function lepton_runtime_helper()
{
    python3 -E "${LEPTON_RUNTIME_HELPER:-${LEPTON_DIR}/../tools/lepton_runtime.py}" "$@"
}

# The Android image and base this launch uses against the profile's pin
# (lepton_runtime.py launch-check --prepare): sets LEPTON_RUNTIME_STATUS (ok,
# new or refused), _REASON, _MESSAGE and _BASE, the profile's preserved
# sysbake to mount, with _BASE_ID and _BASE_STORE. A profile made by a v0.5.0
# development build acquires its exact base here; LEPTON_RECOVER_BASE=true
# (the player's confirmation) recovers a missing or damaged one from an
# installed tool with the identical base. A failure of the check itself leaves
# STATUS empty, which callers treat as refused.
function lepton_runtime_check()
{
    local DIR="$1" MODE="$2" OUTPUT LINE
    local -a ARGS=(launch-check "$(dirname -- "$DIR")"
                   --rootfs "${LEPTON_TEST_ROOTFS:-${LEPTON_DIR}/../images/rootfs}"
                   --sysbake "$BAKED_SYSTEM_DATA_DIR" --package "$(get_app_id)")
    [[ -z "${LEPTON_LIBRARY_ROOT:-}" ]] || ARGS+=(--library-root "$LEPTON_LIBRARY_ROOT")
    ! lepton_managed_app || ARGS+=(--managed)
    if [[ "$MODE" == new ]]; then
        ARGS+=(--new)
    else
        ARGS+=(--prepare)
        [[ "${LEPTON_RECOVER_BASE:-false}" != true ]] || ARGS+=(--recover)
    fi
    LEPTON_RUNTIME_STATUS= LEPTON_RUNTIME_REASON= LEPTON_RUNTIME_MESSAGE= LEPTON_RUNTIME_BASE=
    LEPTON_RUNTIME_BASE_ID= LEPTON_RUNTIME_BASE_STORE=
    OUTPUT="$(lepton_runtime_helper "${ARGS[@]}" 2>&1)" || true
    while IFS= read -r LINE; do
        case "$LINE" in
            status=*) LEPTON_RUNTIME_STATUS="${LINE#status=}" ;;
            reason=*) LEPTON_RUNTIME_REASON="${LINE#reason=}" ;;
            message=*) LEPTON_RUNTIME_MESSAGE="${LINE#message=}" ;;
            base=*) LEPTON_RUNTIME_BASE="${LINE#base=}" ;;
            base_id=*) LEPTON_RUNTIME_BASE_ID="${LINE#base_id=}" ;;
            base_store=*) LEPTON_RUNTIME_BASE_STORE="${LINE#base_store=}" ;;
            profile_id=*|stored=*|legacy_fingerprint=*) ;;
            '') ;;
            *) println "$LINE" ;;
        esac
    done <<< "$OUTPUT"
}

# Mount the profile's own preserved base (lepton-base/, or the Library's
# store), never the tool's sysbake: its attributes were restored once when it
# was preserved and launch-check verified them. A shared hold on it lasts for
# this launch, so it is never recovered or reclaimed while mounted; other apps
# on the same base hold it too and never wait for each other.
function lepton_use_pinned_base()
{
    local BASE="$1" STORE="$2" BASE_ID="$3" LINE=""
    [[ -n "$STORE" && -n "$BASE_ID" ]] || {
        println "ERROR: no preserved Android base reported for this profile" >&2
        return 1
    }
    if [[ "${LEPTON_BASE_HOLD:-}" != "$STORE/$BASE_ID" ]]; then
        exec {LEPTON_BASE_HOLDFD}< <(exec setsid python3 -E \
            "${LEPTON_RUNTIME_HELPER:-${LEPTON_DIR}/../tools/lepton_runtime.py}" hold-base "$STORE" "$BASE_ID" \
            --pid "$$" 2>&1)
        LEPTON_BASE_HOLD_PID=$!
        IFS= read -r -t 30 -u "$LEPTON_BASE_HOLDFD" LINE || true
        exec {LEPTON_BASE_HOLDFD}<&-
        if [[ "$LINE" != locked ]]; then
            kill "$LEPTON_BASE_HOLD_PID" 2>/dev/null || true
            LEPTON_BASE_HOLD_PID= LEPTON_BASE_HOLD=
            println "ERROR: Android base in use by a Lepton operation (${LINE#busy }): $STORE/$BASE_ID" >&2
            return 1
        fi
        LEPTON_BASE_HOLD="$STORE/$BASE_ID"
    fi
    [[ -d "$BASE" && ! -L "$BASE" && "$BASE" == "$STORE/$BASE_ID/sysbake" ]] || {
        println "ERROR: preserved Android base is incomplete: $BASE" >&2
        return 1
    }
    BAKED_SYSTEM_DATA_DIR="$BASE"
    println "Android base: $BASE"
}

# One launch or Lepton operation per profile at a time, whatever the entry
# point (Steam shortcut, leptron run, desktop entry) and container name. The
# lock is flock on the profile folder, held by a helper that ends with this
# launcher, so containers and other children never inherit it. It also
# refuses while another entry point's container still uses the profile.
function lepton_lock_profile()
{
    is_sysbake && return 0
    [[ -z "${LEPTON_PROFILE_LOCK_PID:-}" ]] || return 0
    local PROFILE LINE=""
    PROFILE="$(dirname -- "$(get_baked_app_data_dir)")"
    mkdir -p -- "$PROFILE"
    exec {LEPTON_PROFILE_LOCKFD}< <(exec setsid python3 -E \
        "${LEPTON_RUNTIME_HELPER:-${LEPTON_DIR}/../tools/lepton_runtime.py}" hold-lock "$PROFILE" \
        --pid "$$" --container "lepton-${LEPTON_CONTEXT}" 2>&1)
    LEPTON_PROFILE_LOCK_PID=$!
    IFS= read -r -t 120 -u "$LEPTON_PROFILE_LOCKFD" LINE || true
    exec {LEPTON_PROFILE_LOCKFD}<&-
    if [[ "$LINE" == locked ]]; then
        println "Profile lock held: $PROFILE"
        return 0
    fi
    kill "$LEPTON_PROFILE_LOCK_PID" 2>/dev/null || true
    LEPTON_PROFILE_LOCK_PID=
    LINE="${LINE#busy }"
    println "ERROR: profile in use (${LINE:-no answer from the lock helper}); nothing was changed: $PROFILE" >&2
    lepton_tell_player "$(lepton_session_name) is already running or being changed by Lepton (${LINE:-the profile lock could not be taken}). Nothing was changed." \
        "Quit the other copy, or wait for the Lepton operation to finish, then launch it again."
    return 1
}

# This tool's own interface (TOOL_ROOT/lepton-runtime), for messages that
# must work without Leptron (R12).
function lepton_runtime_command()
{
    printf '%s/lepton-runtime' "$(realpath -m -- "${LEPTON_DIR}/../..")"
}

# The installed tool with the Android image PROFILE ($1) is pinned to, if any.
function lepton_tool_for_profile()
{
    [[ -d "$1" ]] || return 1
    lepton_runtime_helper resolve "$1" 2>/dev/null | python3 -c '
import json, sys
result = json.load(sys.stdin)
if result.get("status") != "found":
    sys.exit(1)
print(result.get("display_name") or result.get("tool_id") or result["tool"])'
}

# A refused profile otherwise only shows in the log: the game seems to do
# nothing. Tell the player why and what they can do (lepton_tell_player: a
# popup from the Gamescope bridge). It only explains; nothing is deleted.
function lepton_profile_refused()
{
    local REASON="$1" STORED="${2:-}" PROFILE="${3:-}" GAME TOOL MESSAGE
    GAME="$(lepton_session_name)"
    local RESET="To use this tool instead, reset the game's data: add
LEPTON_RESET_APP_DATA=true %command%
to its launch options (Properties > General), launch it once, then remove
the option (while it is there, every launch resets the game). This
permanently deletes the game's Android data (saves, sign-ins, settings) and
installs the game again. The game's APK, its Steam shortcut and your files in
its shared storage (Documents, Download...) are kept. In Desktop Mode,
Leptron: Manage Games can reset it too."
    if google_play_mode; then
        RESET="To use this tool instead, reset Google Play's data: add
LEPTON_RESET_APP_DATA=true %command%
to its launch options (Properties > General), launch it once, then remove
the option (while it is there, every launch resets it). This permanently
deletes ALL of its Android data: every game installed from Google Play, their
saves and the Google sign-in. Your files in its shared storage (Documents,
Download...) are kept."
    fi
    case "$REASON" in
        unsupported)
            MESSAGE="$GAME can't start: its Android data was made by a Lepton build from
before v0.5.0, which this version cannot use or convert. Nothing has been
deleted.

$RESET" ;;
        image)
            if TOOL="$(lepton_tool_for_profile "$PROFILE")"; then
                println "Profile's Android image is in installed tool: $TOOL"
                MESSAGE="$GAME can't start with this Lepton tool. Nothing has been deleted.

Its Android data uses the Android image of another Lepton tool:
$TOOL

To keep your data, select that versioned tool in the game's Properties > Compatibility.
To change Android images, review a migration first (leptron migrate, or for
an Android Library app: lepton-runtime migrate plan, in this tool's folder).

$RESET"
            else
                println "Profile's runtime is not provided by any installed tool"
                MESSAGE="$GAME can't start with this Lepton tool. Nothing has been deleted.

Its Android data was created by a different Lepton Android build, which is not
installed. To keep your data, reinstall that Lepton version and select it in
the game's Properties > Compatibility.

$RESET"
            fi ;;
        runtime)
            MESSAGE="$GAME can't start with this Lepton tool. Nothing has been deleted.

$STORED" ;;
        base-missing|base-corrupt)
            MESSAGE="$GAME can't start: its own copy of the Android system it was made with
is $([[ "$REASON" == base-missing ]] && echo missing || echo damaged). Nothing has been deleted, and a different Android system is
never used instead.

${STORED}" ;;
        base-busy|base-space|base-unavailable)
            MESSAGE="$GAME can't start: ${STORED:-Lepton could not prepare its Android system.}
Nothing has been deleted.

Close other games and Lepton windows, free some disk space if needed, then
launch it again." ;;
        installation)
            MESSAGE="$GAME can't start: its APK no longer matches the copy installed in its
Android data, for example because the game was updated. Lepton can't update an
installed game yet. Nothing has been deleted.

To keep your data, put back the original APK.

$RESET" ;;
        *)
            MESSAGE="$GAME can't start: its Lepton data folder is not in the expected form.
Nothing has been deleted." ;;
    esac
    lepton_tell_player "$MESSAGE"
}

# A confirmed reset adopts this tool's base: preserve it where the profile
# keeps its base before anything is deleted, so a failure (no space, a busy
# base) leaves the profile as it was.
function lepton_prepare_reset_base()
{
    local DIR="$1" OUTPUT
    local -a ARGS=(prepare-reset "$(dirname -- "$DIR")"
                   --rootfs "${LEPTON_TEST_ROOTFS:-${LEPTON_DIR}/../images/rootfs}"
                   --sysbake "$BAKED_SYSTEM_DATA_DIR")
    [[ -z "${LEPTON_LIBRARY_ROOT:-}" ]] || ARGS+=(--library-root "$LEPTON_LIBRARY_ROOT")
    ! lepton_managed_app || ARGS+=(--managed)
    if ! OUTPUT="$(lepton_runtime_helper "${ARGS[@]}" 2>&1)"; then
        println "ERROR: reset refused; this tool's Android base could not be prepared ($(tail -n 1 <<< "$OUTPUT")); nothing was deleted: $DIR" >&2
        lepton_tell_player "$(lepton_session_name)'s data was not reset: Lepton could not prepare this tool's Android base for it ($(tail -n 1 <<< "$OUTPUT")). Nothing was deleted." \
            "Free some disk space or close other games, then try again."
        return 1
    fi
    println "Android base prepared for the reset: $(tail -n 1 <<< "$OUTPUT")"
}

function check_kept_app_data()
{
    is_sysbake && return 0
    local DIR FINGERPRINT_FILE CURRENT
    # Checks start from this tool's own sysbake; the launch then mounts the
    # profile's preserved copy of its base (lepton_use_pinned_base).
    BAKED_SYSTEM_DATA_DIR="${LEPTON_TOOL_SYSBAKE:-$BAKED_SYSTEM_DATA_DIR}"
    DIR="$(get_baked_app_data_dir)"
    FINGERPRINT_FILE="$DIR/lepton-runtime-fingerprint"
    APP_REUSE_VALIDATED=""
    if [[ -L "$DIR" || -L "$DIR/data_overlay" || -L "$DIR/app_overlay" ]]; then
        println "ERROR: unexpected profile symlink; profile preserved but not mounted: $DIR" >&2
        lepton_profile_refused layout
        return 1
    fi
    println "Profile: Steam AppID=${SteamAppId:-unknown}; package=$(get_app_id)${LEPTON_LAUNCH_PACKAGE:+(launcher: ${LEPTON_LAUNCH_PACKAGE})}; tool=${LEPTON_ENTRYPOINT:-$LEPTON_DIR}; data=$DIR"
    [[ "${LEPTON_KEEP_APP_DATA:-true}" != false ]] || println "WARNING: LEPTON_KEEP_APP_DATA=false ignored; use an explicit per-game reset"
    if [[ "${LEPTON_RESET_APP_DATA:-false}" == true ]]; then
        lepton_managed_check_reset
        lepton_prepare_reset_base "$DIR" || return 1
        clear_baked_app_data "LEPTON_RESET_APP_DATA=true" || return 1
        lepton_reset_notice
    fi
    if existing_app_profile; then
        println "Existing profile detected: yes"
        # profile.json decides (R13): the image ID covers the whole image and
        # the base ID the whole preserved base, so the legacy fingerprint
        # file is no longer compared; it is still written for new profiles.
        lepton_runtime_check "$DIR" existing
        case "${LEPTON_RUNTIME_STATUS}:${LEPTON_RUNTIME_REASON}" in
            ok:*) ;;
            # Not this tool's image: the refusal names the installed tool
            # that has it (lepton_tool_for_profile).
            refused:image)
                println "ERROR: ${LEPTON_RUNTIME_MESSAGE}; profile preserved but not mounted: $DIR" >&2
                lepton_profile_refused image "" "$(dirname -- "$DIR")"
                return 1 ;;
            refused:unsupported)
                println "ERROR: ${LEPTON_RUNTIME_MESSAGE}; profile preserved but not mounted: $DIR" >&2
                lepton_profile_refused unsupported
                return 1 ;;
            refused:base-*)
                println "ERROR: ${LEPTON_RUNTIME_MESSAGE:-the preserved Android base cannot be used}; profile preserved but not mounted: $DIR" >&2
                lepton_profile_refused "$LEPTON_RUNTIME_REASON" "$LEPTON_RUNTIME_MESSAGE"
                return 1 ;;
            *)
                println "ERROR: ${LEPTON_RUNTIME_MESSAGE:-the runtime identity check failed}; profile preserved but not mounted: $DIR" >&2
                lepton_profile_refused runtime "${LEPTON_RUNTIME_MESSAGE:-Lepton could not check which Android runtime the data of this game needs.}"
                return 1 ;;
        esac
        lepton_use_pinned_base "$LEPTON_RUNTIME_BASE" "$LEPTON_RUNTIME_BASE_STORE" "$LEPTON_RUNTIME_BASE_ID" || {
            lepton_profile_refused base-busy "Lepton could not use this game's preserved Android base."
            return 1
        }
        println "Runtime pin matches this tool's image; preserved base verified"
        lepton_managed_profile "$DIR" existing || return 1
        if ! lepton_managed_app && is_app && ! is_app_baked; then
            println "ERROR: installation validation failed; profile preserved but not mounted. Restore the original APK or diagnose the installed code/metadata after backup. Automatic repair is not yet validated for this overlay." >&2
            lepton_profile_refused installation
            return 1
        fi
        println "Existing profile validated for reuse"
        APP_REUSE_VALIDATED=yes
    else
        CURRENT="$(lepton_runtime_fingerprint)" || return 1
        println "Existing profile detected: no; creating new profile; runtime fingerprint=$CURRENT"
        mkdir -p "$DIR"
        print "$CURRENT" > "$FINGERPRINT_FILE"
        local RECORD BASE
        local -a ARGS=(record-new "$(dirname -- "$DIR")"
                       --rootfs "${LEPTON_TEST_ROOTFS:-${LEPTON_DIR}/../images/rootfs}"
                       --sysbake "$BAKED_SYSTEM_DATA_DIR" --package "$(get_app_id)")
        [[ -z "${LEPTON_LIBRARY_ROOT:-}" ]] || ARGS+=(--library-root "$LEPTON_LIBRARY_ROOT")
        ! lepton_managed_app || ARGS+=(--managed)
        # Preserves this tool's base for the profile (verified, before any
        # Android data exists), then pins the profile to it.
        if RECORD="$(lepton_runtime_helper "${ARGS[@]}" 2>&1)"; then
            println "Profile pinned to this runtime: $(tail -n 1 <<< "$RECORD")"
            BASE="$(sed -n 's/^base=//p' <<< "$RECORD" | tail -n 1)"
            lepton_use_pinned_base "$BASE" "$(dirname -- "$(dirname -- "$BASE")")" "$(basename -- "$(dirname -- "$BASE")")" || {
                lepton_profile_refused base-busy "Lepton could not use this game's preserved Android base."
                return 1
            }
        else
            # Without profile.json the data could never be launched again:
            # stop before Android creates any. The folder (fingerprint only)
            # still counts as new on the next launch.
            println "ERROR: profile.json not written ($(tail -n 1 <<< "$RECORD")); not starting Android: $DIR" >&2
            lepton_profile_refused runtime "Lepton could not record which Android runtime this game's data uses: $(tail -n 1 <<< "$RECORD")"
            return 1
        fi
        lepton_managed_profile "$DIR" new || return 1
    fi
}

function remove_prefix()
{
    if [[ -n "${LEPTON_PREFIX:-}" ]]; then
        remove_baked_workdirs
        remove_owned_prefix
    fi
}

function remove_prefix_dir()
{
    local DIR="$1" EXISTS_STATUS=0 LABEL
    # Ownership is process-local, not inferred from a name or container label.
    [[ -n "${LEPTON_PREFIX_OWNED:-}" && "$DIR" == "$LEPTON_PREFIX_OWNED" ]] || return 0
    [[ -e "$DIR" || -L "$DIR" ]] || return 0
    if [[ -L "$DIR" || "$(realpath -m -- "$DIR")" != "$DIR" || ! "$DIR" =~ ^/tmp/lepton-context\.[A-Za-z0-9]+$ ]]; then
        println "WARNING: retaining unrecognised prefix: $DIR" >&2
        return 0
    fi
    # A stopped container can still retain mounts. Fail closed on Podman errors.
    timeout --foreground --kill-after=1s 3s podman container exists "lepton-${LEPTON_CONTEXT}" </dev/null >/dev/null 2>&1 || EXISTS_STATUS=$?
    case "$EXISTS_STATUS" in
        1) ;;
        0)
            if ! LABEL="$(timeout --foreground --kill-after=1s 3s podman inspect -f '{{ index .Config.Labels "PREFIX" }}' "lepton-${LEPTON_CONTEXT}" </dev/null 2>/dev/null)" ||
               [[ "$LABEL" != /* ]] ||
               ! LABEL="$(realpath -m -- "$LABEL")" || [[ "$LABEL" == "$DIR" ]]; then
                println "Temporary prefix retained (container lepton-${LEPTON_CONTEXT} may use it): $DIR" >&2
                return 0
            fi
            ;;
        *) println "WARNING: cannot inspect lepton-${LEPTON_CONTEXT}; temporary prefix retained: $DIR" >&2; return 0 ;;
    esac
    if ! profile_has_no_mounts "$DIR"; then
        println "WARNING: temporary prefix may be mounted; retained: $DIR" >&2
        return 0
    fi
    rm -rf --one-file-system -- "$DIR" || println "WARNING: temporary prefix cleanup failed" >&2
}

# Shared by failed-start EXIT cleanup and normal teardown. Only directories
# created in this process qualify; persistent profiles are handled separately.
function remove_owned_prefix()
{
    [[ -z "${LEPTON_PREFIX_OWNED:-}" ]] || remove_prefix_dir "$LEPTON_PREFIX_OWNED"
    LEPTON_PREFIX_OWNED=
}

function prefix()
{
    if [[ -z "${LEPTON_PREFIX:-}" ]]; then
        export LEPTON_PREFIX="$(podman inspect -f '{{ index .Config.Labels "PREFIX" }}' "lepton-${1:-${LEPTON_CONTEXT}}" 2>/dev/null || true)"
    fi

    if [[ -z "${LEPTON_PREFIX:-}" ]]; then
        die "${1:-${LEPTON_CONTEXT}}: no prefix!"
    fi

    print "${LEPTON_PREFIX}"
}

function data_mount_path()
{
    print "$(get_baked_app_data_dir "$@")/data_overlay"
}

# The workdir must be in the same filesystem as the upperdir
function data_workdir()
{
    print "$(get_baked_app_data_dir "$@")/data_workdir"
}

function app_workdir()
{
    print "$(get_baked_app_data_dir "$@")/app_workdir"
}

function app_datadir()
{
    print "$(get_baked_app_data_dir "$@")/app_overlay"
}

function setup_container()
{
    check_host_gpu
    if google_signin_mode && ! rootfs_has_google_services; then
        die "Google sign-in needs a Lepton tool with Google services (a GApps bundle)."
    fi
    if ! is_sysbake; then
        lepton_library_resolve
    fi
    if ! is_sysbake && [[ "${STEAM_COMPAT_DATA_PATH:-}" == /* ]]; then
        local RECOVERY_HELPER="${LEPTON_DIR}/../tools/lepton_session_recovery.py" RECOVERY_STATUS=0
        local -a RECOVERY_ARGS=(--name "lepton-${LEPTON_CONTEXT}" --data "$STEAM_COMPAT_DATA_PATH"
                               --application-directory "${LEPTON_MANAGED_APP:-}" --package "$(get_app_id)")
        python3 -E "$RECOVERY_HELPER" "${RECOVERY_ARGS[@]}" --check || RECOVERY_STATUS=$?
        if (( RECOVERY_STATUS == 10 )); then
            # Never hold the global lifecycle lock while asking the player or
            # while central stop waits for the old launcher to finish teardown.
            unlock_lepton
            RECOVERY_STATUS=0
            python3 -E "$RECOVERY_HELPER" "${RECOVERY_ARGS[@]}" || RECOVERY_STATUS=$?
            lock_lepton
            if (( RECOVERY_STATUS == 2 )); then
                println 'Recovery cancelled; previous session and app data kept'
                exit 0
            fi
            (( RECOVERY_STATUS == 0 )) || die 'Managed profile is already running or recovery was cancelled; no second instance started'
            RECOVERY_STATUS=0
            python3 -E "$RECOVERY_HELPER" "${RECOVERY_ARGS[@]}" --check || RECOVERY_STATUS=$?
        fi
        (( RECOVERY_STATUS == 0 )) || die "Profile availability could not be verified; no second instance started. The message above names the container using the profile; $(lepton_runtime_command) sessions shows them all (or Leptron: Manage Games → Running games and containers)"
    elif lepton_managed_app && is_context_live; then
        die "Managed profile is already running. Run: $(lepton_runtime_command) stop lepton-${LEPTON_CONTEXT} (or use Leptron: Manage Games → Running games and containers)"
    fi
    lepton_lock_profile || die "Profile is in use; existing data preserved"
    check_kept_app_data || die "Profile safety check failed; existing data preserved"
    cleanup_container

    # Mount in vulkan layers, if requested by certain environment variables
    enable_vulkan_layers

    setup_mounts

    export WAYLAND_DISPLAY="${GAMESCOPE_WAYLAND_DISPLAY:-gamescope-0}"
    export PULSE_RUNTIME_PATH="$XDG_RUNTIME_DIR/pulse"

    # Workaround for users who are stuck on older OS versions; drop this
    # once everyone is post https://swarm.valve.org/changes/9821351
    # Once that is true, also drop explicit `PULSE_RUNTIME_PATH` and just
    # assume it'll always be relative to `XDG_RUNTIME_DIR`.  This will require
    # a change to `mounting.sh` as well.
    if [[ ! -e "${XDG_RUNTIME_DIR}/${WAYLAND_DISPLAY}" ]]; then
        if [[ -e "/home/$(id -u -n)/xdg/${WAYLAND_DISPLAY}" ]]; then
            export XDG_RUNTIME_DIR="/home/$(id -u -n)/xdg"
        fi
    fi
    if [[ ! -e "${PULSE_RUNTIME_PATH}" ]]; then
        if [[ -e "/run/user/$(id -u)/pulse" ]]; then
            export PULSE_RUNTIME_PATH="/run/user/$(id -u)/pulse"
        fi
    fi

    setup_podman_base
    setup_podman_mounts
    setup_podman_network
    setup_props
}

function onexit_path()
{
    print "$(data_mount_path)/lepton-on-app-exit"
}

function start_container()
{
    local CONTEXT="${1:-${LEPTON_CONTEXT}}"
    println "Launching lepton-${CONTEXT}"

    rm -f "$(onexit_path)"
    if lepton_managed_app; then
        rm -f -- "$(data_mount_path)/lepton-on-app-start"
    fi

    ROOTFS="$(readlink -f "${LEPTON_DIR}"/../images/rootfs)"
    # --init=false is used to make sure our container init runs as PID=1,
    # and to avoid spawning multiple "init" processes.
    # --read-only and --rootfs with the :O option make sure that we don't
    # accidentally modify the rootfs storage itself.
    USERNS_ARGS=(--userns=keep-id:uid=0,gid=0 --user 0:0 --group-add keep-groups)
    LOG_LEVEL_ARGS=()
    if [[ "${LEPTON_DEBUG:-false}" != "false" ]]; then
        LOG_LEVEL_ARGS=(--log-level=debug)
    fi

    (
        uninherit_lepton_lock

        exec stdbuf -o0 podman events \
            --filter container="lepton-${CONTEXT}" \
            --filter event=create | head -n0 >/dev/null 2>/dev/null || true
    ) &
    WAIT_CONTAINER_CREATION_PID="$!"

    # We need to remove the container now, before starting the new one
    # otherwise our podman commands running simultaneously would get
    # the wrong state
    podman rm -fi "lepton-${CONTEXT}" 2>/dev/null || true

    (
        uninherit_lepton_lock

        podman run \
            "${LOG_LEVEL_ARGS[@]}" \
            --replace \
            --read-only \
            --env-host=false \
            --init=false \
            --name "lepton-${CONTEXT}" \
            "${USERNS_ARGS[@]}" \
            "${PODMAN_CMDLINE[@]}" \
            --label lepton=true \
            --label lepton_pid="$$" \
            --label lepton_lifecycle_token="${LEPTON_LIFECYCLE_TOKEN:-}" \
            --label gdb_port=$(gdb_port) \
            --label lldb_port=$(lldb_port) \
            --label adb_port=$(adb_port) \
            --label port_offset="${LEPTON_PORT_OFFSET:-}" \
            --label STEAM_COMPAT_DATA_PATH="${STEAM_COMPAT_DATA_PATH:-}" \
            --label PREFIX="${LEPTON_PREFIX:-}" \
            --label IP="$(podman_ip)" \
            --rootfs "${ROOTFS}":O \
                /init
    ) &
    local PODMAN_RUN_PID="$!"

    # Fallback for when the above podman events was executed after podman run.
    (
        uninherit_lepton_lock

        while ! podman container exists "lepton-${CONTEXT}"; do
            sleep 0.1
        done

        kill "${WAIT_CONTAINER_CREATION_PID}" 2>/dev/null >/dev/null || true
    ) &
    local CREATION_FALLBACK_PID="$!"

    # Wait for the container to be created, or for podman run to end without
    # creating it (a missing mount source, for example). Waiting only for the
    # creation would hang forever after such a failure, holding the per-user
    # lock and so blocking every later Lepton launch.
    while kill -0 "${WAIT_CONTAINER_CREATION_PID}" 2>/dev/null; do
        kill -0 "${PODMAN_RUN_PID}" 2>/dev/null || break
        sleep 0.1
    done
    if ! podman container exists "lepton-${CONTEXT}"; then
        pkill -P "${WAIT_CONTAINER_CREATION_PID}" 2>/dev/null || true
        kill "${WAIT_CONTAINER_CREATION_PID}" "${CREATION_FALLBACK_PID}" 2>/dev/null || true
        local PODMAN_RUN_STATUS=0
        wait "${PODMAN_RUN_PID}" 2>/dev/null || PODMAN_RUN_STATUS=$?
        die "Podman could not create container lepton-${CONTEXT} (podman run exit status ${PODMAN_RUN_STATUS}). Podman's error is shown above."
    fi
    wait "${WAIT_CONTAINER_CREATION_PID}" 2>/dev/null >/dev/null || true

    # When the container has been created, we can safely unlock, since the
    # labels will be inspectable.
    unlock_lepton

    ONBOOT_PATH="/data/lepton-onboot"

    # This waits for our `lepton_onboot.rc` to trigger, then deletes the file
    println "Waiting for boot..."
    (
        uninherit_lepton_lock

        wait_for_container_file "${ONBOOT_PATH}"
    ) &
    WAIT_FILE_PID="$!"

    (
        uninherit_lepton_lock
        while [[ -z "$(podman_attach pidof logd)" ]]; do
            sleep 1
        done
        # Check if CryptKeeper failed to start (bug!)
        logcat_container "${CONTEXT}" | grep -a --line-buffered "Killing.*CryptKeeper.*start timeout" |
            while IFS= read -r line; do
                podman_attach am start -n com.android.settings/.CryptKeeper
            done
    ) &
    START_WORKAROUND_PID="$!"

    (
        uninherit_lepton_lock
        while [[ -z "$(podman_attach pidof logd)" ]]; do
            sleep 1
        done
        # Check if a service failed to start (bug!)
        logcat_container "${CONTEXT}" | grep -a --line-buffered "Forcing bringing down service" |
            while IFS= read -r line; do
                FAILED_SERVICE="$(printf '%s\n' "$line" |
                    grep -o 'ServiceRecord{[^}]*}' |
                    awk '{print $3}' |
                    sed 's/}//')"

                [[ -n "$FAILED_SERVICE" ]] &&
                    podman_attach am start -n "${FAILED_SERVICE}"
            done
    ) &
    START_WORKAROUND2_PID="$!"

    # If the container exits before the file lepton-onboot has been created
    # it may have been stopped before it finished booting and we need to
    # handle that
    (
        uninherit_lepton_lock

        podman wait "lepton-${CONTEXT}" 2>/dev/null >/dev/null || true
        pkill -P "${WAIT_FILE_PID}" 2>/dev/null || true
    ) &
    WAIT_PID="$!"

    wait "${WAIT_FILE_PID}" 2>/dev/null >/dev/null
    kill "${WAIT_PID}" 2>/dev/null || true
    kill "${START_WORKAROUND_PID}" 2>/dev/null || true
    kill "${START_WORKAROUND2_PID}" 2>/dev/null || true

    rm -f "$(data_mount_path)/${ONBOOT_PATH#/data/}"
    println "Boot complete!"

    (
        # Wait 10s for app to start up, so that we can filter to only our PID's messages, if possible.
        local T_START=$(date "+%s")
        while [[ -z "$(guess_app_pid)" ]] && (( $(date "+%s") < ${T_START} + 10)); do
            sleep 0.1
        done
        logcat_container | tee -a "$(lepton_log_file)"
    ) &

    # Advertising adbd over mDNS is opt-in, and only meaningful when the adb
    # port is reachable from the network.
    if ! is_sysbake && [[ "${LEPTON_ADB_MDNS:-false}" == true ]] && [[ "$(debug_ports_exposure)" != lan ]]; then
        echo "WARNING: LEPTON_ADB_MDNS=true ignored: the adb port is reachable from this computer only (LEPTON_DEBUG_PORTS_EXPOSURE=loopback)."
    elif ! is_sysbake && [[ "${LEPTON_ADB_MDNS:-false}" == true ]]; then
        (
            uninherit_lepton_lock

            if ! "${MDNS_PUBLISH_PATH}" "lepton-${CONTEXT}" _adb._tcp "$(adb_port)" device=Lepton model=Valve version=\"$(android_sdk_version)\" >/dev/null 2>/dev/null; then
                if command -v avahi-publish-service > /dev/null; then
                    echo "WARNING: Activating mdns via avahi-publish-service fallback."
                    exec "avahi-publish-service" "lepton-${CONTEXT}" _adb._tcp "$(adb_port)" device=Lepton model=Valve version="$(android_sdk_version)" >/dev/null 2>/dev/null
                else
                    echo "WARNING: Could not publish mdns service, with either systemd-resolved or avahi-publish-service"
                fi
            fi
        ) &
    fi
}

function wait_for_container()
{
    local CONTEXT="${1:-${LEPTON_CONTEXT}}"
    local WAIT_FILE_PID=""

    unlock_lepton

    # x86_64 port: during Google sign-in the Play Store (and Play services,
    # which update themselves) restart several times; only Done (SIGTERM) or the
    # container stopping ends the session, not the observed app exiting.
    if is_app && ! google_signin_mode; then
        println "Waiting for app $(get_app_id) to exit..."

        (
            uninherit_lepton_lock

            if lepton_managed_app && ! google_play_mode && [[ "${LEPTON_LIBRARY_APPLY_ONLY:-false}" != true ]]; then
                lepton_library_helper launched "$LEPTON_LIBRARY_ROOT" "$(get_app_id)" "$(get_baked_app_data_dir)" ||
                    println "WARNING: could not save the launched Runtime for $(get_app_id)" >&2
            fi
            wait_for_file "$(onexit_path)"
        ) &

        WAIT_FILE_PID="$!"
    else
        # (The Google game window also waits for this line in sign-in mode.)
        println "Waiting for ${CONTEXT} to exit..."
    fi

    # NOTE: We intentionally do this `background-then-wait` pattern to ensure that SIGINT still works.
    (
        uninherit_lepton_lock

        podman wait "lepton-${CONTEXT}" 2>/dev/null >/dev/null || true
        touch "$(onexit_path)"
    ) &
    WAIT_PID="$!"

    if [[ -n "${WAIT_FILE_PID}" ]]; then
        wait "${WAIT_FILE_PID}" 2>/dev/null >/dev/null

        pkill -P "${WAIT_PID}" 2>/dev/null || true
    else
        wait "${WAIT_PID}" 2>/dev/null >/dev/null
    fi

    # A guardian owns lifecycle mutations for current game launches. Let it
    # acquire the lock; legacy launchers retain the original acquisition path.
    if [[ -z "${LEPTON_LIFECYCLE_RECORD:-}" ]]; then
        lock_lepton
    fi

    println "Exited!"
}

function start_early_debug_container()
{
    local ROOTFS="$(readlink -f "${LEPTON_DIR}"/../images/rootfs)"
    # Manually symlink com.android.runtime so that `sh` can startup
    ln -vs "../system/apex/com.android.runtime" "${ROOTFS}/apex/com.android.runtime"
    trap "rm -f ${ROOTFS}/apex/com.android.runtime 2>/dev/null" INT TERM ERR EXIT

    unlock_lepton
    podman run \
        --replace \
        --env-host=false \
        --init=false \
        --name "lepton-${LEPTON_CONTEXT}" \
        --userns=keep-id:uid=0,gid=0 \
        --user 0:0 \
        --group-add keep-groups \
        --label lepton=true \
        --label lepton_pid="$$" \
        --label PREFIX="${LEPTON_PREFIX:-}" \
        "${PODMAN_CMDLINE[@]}" \
        -it \
        --rootfs "${ROOTFS}"\
            /system/bin/sh
}

# Podman's own settings: where it finds its configuration, storage, runtime
# directory and helpers. Commands run in Android get Android's PATH via
# --env; the game's environment (Steam's LD_PRELOAD and runtime library
# paths) stays out of Podman.
function lepton_podman_environment()
{
    local NAME
    LEPTON_PODMAN_ENV=()
    for NAME in PATH HOME USER LOGNAME TMPDIR XDG_RUNTIME_DIR XDG_CONFIG_HOME XDG_DATA_HOME XDG_CACHE_HOME \
                DBUS_SESSION_BUS_ADDRESS $(compgen -e | grep -E '^(CONTAINERS|CONTAINER|PODMAN)_'); do
        if [[ -v "$NAME" ]]; then
            LEPTON_PODMAN_ENV+=("$NAME=${!NAME}")
        fi
    done
}

function podman_attach_no_context_check()
{
    local -a LEPTON_PODMAN_ENV
    lepton_podman_environment
    ANDROID_PATH=(
        /product/bin
        /apex/com.android.runtime/bin
        /apex/com.android.art/bin
        /system_ext/bin
        /system/bin
        /system/xbin
        /odm/bin
        /vendor/bin
        /vendor/xbin
    )

    # --no-term prevents extra \r to be appended to the output.
    # Allocate a terminal only for an interactive caller. Launches from Steam,
    # scripts and background jobs have none. On some hosts (seen with Podman
    # 5.8) such an exec's terminal is hung up at once: Podman returns 255,
    # set -e silently ends the launcher and its guardian then stops Android.
    if [[ "${1:-}" == "--no-term" ]]; then
        TERM_ARGS="-i"
        shift
    elif [[ -t 0 && -t 1 ]]; then
        TERM_ARGS="-it"
    else
        TERM_ARGS="-i"
    fi

    function join_by { local IFS="$1"; shift; println "$*"; }
    env -i "${LEPTON_PODMAN_ENV[@]}" podman exec "${TERM_ARGS}" \
        --env "PATH=$(join_by ":" "${ANDROID_PATH[@]}")" "lepton-${LEPTON_CONTEXT}" "$@"
}

function podman_attach()
{
    if ! is_context_live "${LEPTON_CONTEXT}"; then
        println "ERROR: '${LEPTON_CONTEXT}' is not a running context, use 'lepton ps' to list them, like this:" >&2
        println >&2
        list_containers >&2
        exit 1
    fi
    podman_attach_no_context_check "$@"
}

function guess_app_pid()
{
    local PID="$(podman_attach --no-term sh -c "getprop ro.lepton.application_pid" 2>/dev/null)"
    if [[ -n "${PID}" ]]; then
         echo -n "${PID}"
         return
    fi
    local APP_ID="$(podman_attach --no-term sh -c "getprop lepton.active_app_id" 2>/dev/null)"
    if [[ -n "${APP_ID}" ]]; then
         local PID=$(podman_attach --no-term sh -c "pgrep -f ${APP_ID}" | head -1 | awk '{ print $1 }')
         echo -n "${PID}"
    fi
}

function attach_container()
{
    println "Attaching to lepton-${LEPTON_CONTEXT}"
    # During long running commands, we cannot hold the lock
    unlock_lepton
    podman_attach sh
}

function run_in_container()
{
    # Even if this is not a long running command, unlock, as the user might run
    # sh or logcat through the run/exec command.
    unlock_lepton
    podman_attach --no-term "$@"
}

function auto_install_apps()
{
    # Only auto-install apps if this is a dev context
    if is_app || google_play_mode; then
        return;
    fi

    shopt -s globstar
    local APK_PATHS=( $(compgen -G "${APK_AUTO_INSTALL_DIR}/**/*.apk") )
    shopt -u globstar

    for APK_PATH in "${APK_PATHS[@]}"; do
        if ! test -r "${APK_PATH}"; then
            println "ERROR: ${APK_PATH} is not readable!  Skipping..." >&2
        else
            println "Installing $(lepton_basename "${APK_PATH}")"
            install_app "${APK_PATH}"
        fi
    done
}

# x86_64 port: true if PATH is inside a host directory that setup_mounts
# bind-mounts at the same path (STEAM_COMPAT_CLIENT_INSTALL_PATH and
# STEAM_COMPAT_LIBRARY_PATHS), i.e. Android can read it directly.
function apk_path_in_container()
{
    host_path_in_container "$@"
}

function host_path_in_container()
{
    local path root roots=()
    # Callers pass the path Android must see exactly (install_app: the resolved APK).
    path="$(realpath -s -m -- "$1")"
    [[ -z "${STEAM_COMPAT_CLIENT_INSTALL_PATH:-}" ]] || roots+=("${STEAM_COMPAT_CLIENT_INSTALL_PATH}")
    local library_paths=()
    IFS=: read -ra library_paths <<< "${STEAM_COMPAT_LIBRARY_PATHS:-}"
    roots+=("${library_paths[@]}")
    for root in "${roots[@]}"; do
        [[ -n "${root}" ]] || continue
        # Mount targets keep the path as given, so do not resolve symlinks here.
        root="$(realpath -s -m -- "${root}")"
        [[ "${path}" == "${root}/"* ]] && return 0
    done
    return 1
}

function install_app()
{
    local APK_PATH="${1:-$(get_apk_path)}"
    APK_PATH="$(realpath "${APK_PATH}")"
    local APP_ID_FILE="$(dirname "${APK_PATH}")/steam_appid.txt"
    local UE_COMMANDLINE_FILE="$(dirname "${APK_PATH}")/UECommandLine.txt"
    local OBB_DIR="$(dirname "${APK_PATH}")/obb"
    local OBB_DIR_IS_APK_DIR=false

    if [[ ! -d "${OBB_DIR}" ]]; then
        OBB_DIR="$(dirname "${APK_PATH}")"
        OBB_DIR_IS_APK_DIR=true
    fi

    println "Installing ${APK_PATH}..."

    podman_attach sh -c "setprop lepton.active_app_id $(extract_app_id "${APK_PATH}")" 2>/dev/null

    # Android networking can be unavailable during the first launch. A local
    # Steam sideload can use the package manager through the running container.
    if is_steamlaunch && rootfs_has_leptronator; then
        local -a LOCAL_SPLITS=()
        mapfile -t LOCAL_SPLITS < <(apkm_split_paths)
        lepton_library_helper sideload "$LEPTON_CONTEXT" "$APK_PATH" "${LOCAL_SPLITS[@]}"
        return $?
    fi

    # Standalone development installation: use Podman directly instead of
    # relying on the host-to-container ADB connection.
    # x86_64 port: split bundles always use the adb route below.
    if [[ -z "${LEPTON_APKM_DIR:-}" ]] && [[ "${LEPTON_CONTEXT}" == "dev" || "${LEPTON_CONTEXT}" == *.apk || "${LEPTON_CONTEXT}" == "steamlaunch-0" ]]; then
        local CONTAINER_APK="/data/local/tmp/$(basename "${APK_PATH}")"
        # Android's early boot marker can precede package-manager readiness.
        # Do not wait for sys.boot_completed: Lepton releases startup after installation.
        local READY_DEADLINE=$((SECONDS + 60))
        println "Waiting for Android package manager and Settings provider..."
        until podman exec "lepton-${LEPTON_CONTEXT}" /system/bin/sh -c \
            'pm path android >/dev/null 2>&1 && settings get global airplane_mode_on >/dev/null 2>&1'; do
            if (( SECONDS >= READY_DEADLINE )); then
                println "ERROR: Android package services not ready within 60 seconds"
                return 1
            fi
            sleep 1
        done

        podman cp "${APK_PATH}" "lepton-${LEPTON_CONTEXT}:${CONTAINER_APK}"
        podman_attach --no-term pm install -r -g "${CONTAINER_APK}"
        return $?
    fi

    (
        uninherit_lepton_lock

        ret=0

        # Deliberately using a different port as to not mess with the users
        # adb server.
        local ADB_PORT="$(adb_port)"
        local TEMP_PORT=$((ADB_PORT + 10000))
        # Installing copies the .apk several times and can take minutes on slow
        # storage. Give up if it takes far longer than that instead of hanging.
        local INSTALL_TIMEOUT="${LEPTON_APP_INSTALL_TIMEOUT:-600}"
        # adbd only accepts known keys; the server reads this when it starts.
        export ADB_VENDOR_KEYS="$(lepton_adb_key)"
        if [[ ! -s "${ADB_VENDOR_KEYS}" ]]; then
            println "WARNING: no adb client (LEPTON_ADB) was found at launch to create Lepton's adb key; adbd will refuse this installation"
        fi
        # user-build images leave adbd off; start it for this installation.
        podman_attach --no-term /system/bin/sh -c \
            '[ "$(getprop init.svc.adbd)" = running ] || setprop sys.usb.config adb' 2>/dev/null || true
        # Kill first to remove old connections
        "$ADB" -P "${TEMP_PORT}" kill-server 2>/dev/null
        "$ADB" -P "${TEMP_PORT}" connect localhost:"${ADB_PORT}" >/dev/null 2>/dev/null
        if ! timeout "${INSTALL_TIMEOUT}" "$ADB" -P "${TEMP_PORT}" -s "localhost:${ADB_PORT}" wait-for-device; then
            println "Device did not become available, installation will likely fail!"
        fi
        if ! is_steamlaunch; then
            if [[ -f "${APP_ID_FILE}" ]]; then
                "$ADB" -P "${TEMP_PORT}" -s localhost:"${ADB_PORT}" push "${APP_ID_FILE}" /data/steam_app
            fi
            if [[ -f "${UE_COMMANDLINE_FILE}" ]]; then
                "$ADB" -P "${TEMP_PORT}" -s localhost:"${ADB_PORT}" push "${UE_COMMANDLINE_FILE}" /data/steam_app
            fi
            if [[ -z "${LEPTON_MOUNT_OBB_DIR:-}" ]]; then
                if [[ -n "${OBB_DIR_IS_APK_DIR}" ]]; then
                    "$ADB" -P "${TEMP_PORT}" -s localhost:"${ADB_PORT}" push "${OBB_DIR}/"*.obb /data/steam_app 2>/dev/null || true
                else
                    "$ADB" -P "${TEMP_PORT}" -s localhost:"${ADB_PORT}" shell mkdir /data/steam_app/obb
                    "$ADB" -P "${TEMP_PORT}" -s localhost:"${ADB_PORT}" push "${OBB_DIR}/"*.obb /data/steam_app/obb 2>/dev/null || true
                fi
            fi
        fi
        local INSTALL_RET=0
        # x86_64 port: the shortcut only works when the APK lies in a folder
        # mounted into the container (Steam client or library paths). Non-Steam
        # shortcuts usually point at ~/Downloads etc., so stream those via adb.
        local SPLITS=()
        mapfile -t SPLITS < <(apkm_split_paths)
        if ((${#SPLITS[@]})); then
            # x86_64 port: split-APK bundle (.apkm): install base and splits
            # together; the post-install hook keeps every installed file.
            timeout "${INSTALL_TIMEOUT}" "$ADB" -P "${TEMP_PORT}" -s localhost:"${ADB_PORT}" install-multiple -g "${APK_PATH}" "${SPLITS[@]}" || INSTALL_RET=$?
        elif is_steamlaunch && apk_path_in_container "${APK_PATH}" &&
                podman_attach --no-term /system/bin/test -r "${APK_PATH}"; then
            # Android can hide some host mounts during boot (for example /mnt).
            # Only use the shortcut if the running guest can read the APK.
            timeout "${INSTALL_TIMEOUT}" "$ADB" -P "${TEMP_PORT}" -s localhost:"${ADB_PORT}" shell pm install -g "\"${APK_PATH}\"" || INSTALL_RET=$?
        else
            timeout "${INSTALL_TIMEOUT}" "$ADB" -P "${TEMP_PORT}" -s localhost:"${ADB_PORT}" install -g "${APK_PATH}" || INSTALL_RET=$?
        fi
        if [[ "${INSTALL_RET}" != "0" ]]; then
            if [[ "${INSTALL_RET}" == "124" ]]; then
                println "App installation timed out after ${INSTALL_TIMEOUT} seconds!"
            fi
            println "App installation failed!"
            # We dump logcat if the container exits in less than <30s but just to
            # be safe (in case the startup took longer for some reason), we set
            # LEPTON_DUMP_LOGCAT here, to make sure the logcat is dumped in this
            # error situation.
            export LEPTON_DUMP_LOGCAT=1
            kill_container "${LEPTON_CONTEXT}"

            # Installation failure never authorises deleting the profile.
            println "Installation failed; existing profile preserved; no data reset performed"
            ret=1
        fi
        # Can't leave processes around, otherwise we'd break closing the app.
        "$ADB" -P "${TEMP_PORT}" kill-server 2>/dev/null

        return $ret
    )

    return $?
}

function logcat_container()
{
    local filtered=()

    FULL_LOGCAT=false
    for arg in "$@"; do
        if [[ "$arg" != "--full" ]]; then
            filtered+=("$arg")
        else
            FULL_LOGCAT=true
        fi
    done

    APP_PID="$(guess_app_pid)"

    unlock_lepton
    if [[ "${FULL_LOGCAT}" == "true" ]] || [[ -z "${APP_PID}" ]]; then
        podman_attach logcat -v threadtime,color "${filtered[@]}"
    else
        podman_attach logcat -v threadtime,color --pid="${APP_PID}" "${filtered[@]}"
    fi
}


function parent_pid()
{
    awk '/PPid:/ {print $2}' "/proc/${1}/status" 2>/dev/null
}

function is_ancestor_of()
{
    local PARENT="$1"
    local CHILD="$2"

    if [[ -z "${PARENT}" ]] || [[ ! -d "/proc/${PARENT}" ]] || [[ -z "${CHILD}" ]] || [[ ! -d "/proc/${CHILD}" ]]; then
        return 1
    fi

    while [[ -n "${CHILD}" ]] && [[ "${CHILD}" -gt 1 ]]; do
        if [[ "${CHILD}" == "${PARENT}" ]]; then
            return 0
        fi
        CHILD="$(parent_pid "${CHILD}" || true)"
    done
    return 1
}


function container_running()
{
    local STATE STATUS=0
    STATE="$(timeout --foreground --kill-after=1s 3s podman container inspect -f '{{.State.Running}}' "lepton-${1}" </dev/null 2>/dev/null)" || STATUS=$?
    case "$STATUS:$STATE" in
        0:true) return 0 ;;
        0:false) return 1 ;;
    esac
    local EXISTS=0
    timeout --foreground --kill-after=1s 3s podman container exists "lepton-${1}" </dev/null >/dev/null 2>&1 || EXISTS=$?
    [[ "$EXISTS" != 1 ]] || return 1
    println "WARNING: Podman state unavailable for lepton-${1}; shutdown incomplete, profile retained" >&2
    return 2
}

# x86_64 port: CHANGE TO VALVE'S STOP SEQUENCE (check when merging Valve's
# kill_container). Valve runs `reboot -p` and then `podman stop -t 0` straight
# away. `reboot -p` returns at once, leaving little opportunity for games
# that save on backgrounding to finish. Send HOME first, allow Android to
# shut down, then use Valve's instant-stop fallback. Each game controls its
# save triggers: 2048 needs an in-game save (Exit or going back through moves)
# to commit new progress; HOME does not guarantee that it writes a save.
#   LEPTON_STOP_SAVE_WAIT=<s>      wait after HOME (default 3; 0 skips HOME)
#   LEPTON_STOP_SHUTDOWN_WAIT=<s>  wait for Android to power off (default 5)
# Both 0 gives Valve's behaviour. sysbake keeps Valve's behaviour unchanged.
function graceful_stop_container()
{
    local CONTEXT="$1"
    local SAVE_WAIT="${LEPTON_STOP_SAVE_WAIT:-3}"
    local SHUTDOWN_WAIT="${LEPTON_STOP_SHUTDOWN_WAIT:-5}"
    [[ "${SAVE_WAIT}" =~ ^[0-9]+$ ]] || SAVE_WAIT=3
    [[ "${SHUTDOWN_WAIT}" =~ ^[0-9]+$ ]] || SHUTDOWN_WAIT=5
    # Bound user-supplied waits as well as every Podman client.
    [[ ${#SAVE_WAIT} -lt 3 ]] || SAVE_WAIT=10
    [[ ${#SHUTDOWN_WAIT} -lt 3 ]] || SHUTDOWN_WAIT=10
    SAVE_WAIT=$((10#$SAVE_WAIT)); SHUTDOWN_WAIT=$((10#$SHUTDOWN_WAIT))
    (( SAVE_WAIT <= 10 )) || SAVE_WAIT=10
    (( SHUTDOWN_WAIT <= 10 )) || SHUTDOWN_WAIT=10

    if [[ "${CONTEXT}" == sysbake ]]; then
        return 0
    fi
    local RUNNING=0
    container_running "${CONTEXT}" || RUNNING=$?
    if (( RUNNING == 2 )); then return 1; fi
    if (( RUNNING == 1 )); then
        println "Stopping ${CONTEXT}: container already stopped"
        return 0
    fi

    if (( SAVE_WAIT > 0 )); then
        println "Stopping ${CONTEXT}: sending HOME so the game can save (${SAVE_WAIT}s)..."
        # No interactive stdin: timeout's background process group used to
        # stop podman with SIGTTIN while it held the container lock.
        timeout --foreground --kill-after=1s 5s podman exec "lepton-${CONTEXT}" /system/bin/input keyevent KEYCODE_HOME </dev/null >/dev/null 2>&1 || true
        sleep "${SAVE_WAIT}"
    fi

    STOP_OUTPUT+="$(timeout --foreground --kill-after=1s 5s podman exec "lepton-${CONTEXT}" /system/bin/reboot -p </dev/null 2>&1 || true)"
    local end=$((SECONDS + SHUTDOWN_WAIT))
    while true; do
        RUNNING=0
        container_running "${CONTEXT}" || RUNNING=$?
        (( RUNNING != 2 )) || return 1
        if (( RUNNING == 1 )); then
            println "Stopping ${CONTEXT}: Android powered off cleanly"
            return 0
        fi
        if (( SECONDS >= end )); then
            println "Stopping ${CONTEXT}: Android did not power off within ${SHUTDOWN_WAIT}s, forcing stop"
            return 0
        fi
        sleep 0.5
    done
}

function kill_container()
{
    local CONTEXT="${1:-${LEPTON_CONTEXT}}"

    local LEPTON_PID=$(timeout --foreground --kill-after=1s 3s podman inspect -f '{{ index .Config.Labels "lepton_pid" }}' "lepton-${CONTEXT}" </dev/null 2>/dev/null || true)

    STOP_OUTPUT=""
    graceful_stop_container "${CONTEXT}" || return 1
    if [[ "${CONTEXT}" == sysbake ]]; then
        STOP_OUTPUT+="$(timeout --foreground --kill-after=1s 5s podman exec "lepton-${CONTEXT}" /system/bin/reboot -p </dev/null 2>&1 || true)"
    fi
    local STOP_STATUS=0 STOP_RESULT
    STOP_RESULT="$(timeout --foreground --kill-after=1s 8s podman stop --ignore -t 0 "lepton-${CONTEXT}" </dev/null 2>&1)" || STOP_STATUS=$?
    STOP_OUTPUT+="$STOP_RESULT"
    if (( STOP_STATUS != 0 )); then
        println "WARNING: Podman stop failed (status ${STOP_STATUS}); container state unknown, profile retained. See compat_tool/container-recovery.md" >&2
        return 1
    fi

    # Can't wait for ourselves:
    if ! is_ancestor_of "${LEPTON_PID}" "$$"; then
        unlock_lepton

        end=$((SECONDS + 15))
        while [[ $SECONDS -lt $end ]] && kill -0 "${LEPTON_PID}" 2>/dev/null; do
            println "Waiting for ""${CONTEXT}"" (PID '${LEPTON_PID}') to exit..."
            sleep 1
        done

        lock_lepton
    fi

    timeout --foreground --kill-after=1s 3s systemctl --user stop "lepton-${CONTEXT}.slice" 2>/dev/null || true
}

function kill_all()
{
    for CONTEXT in $(list_live_contexts); do
        kill_container "${CONTEXT}"
    done
}

function dump_logcat()
{
    if ! container_running "${LEPTON_CONTEXT}"; then
        println "Logcat unavailable: ${LEPTON_CONTEXT} is no longer running"
        return 0
    fi
    local OUTPUT_DIR="$1" BUFFER_NAME PID
    local -a LOGCAT_PIDS=()
    mkdir -p "$OUTPUT_DIR" || return 1
    # No TTY: Steam shutdown diagnostics run without an interactive terminal.
    # All five captures run concurrently, bounded to 2s plus a 1s kill grace.
    for BUFFER_NAME in main system kernel crash radio; do
        (
            if ! timeout --foreground --kill-after=1 2 podman exec "lepton-${LEPTON_CONTEXT}" \
                /system/bin/logcat -b "$BUFFER_NAME" -d \
                > "$OUTPUT_DIR/logcat-${BUFFER_NAME}.log" \
                2> "$OUTPUT_DIR/logcat-${BUFFER_NAME}.stderr"; then
                println "WARNING: logcat $BUFFER_NAME capture incomplete (timeout or container stopped); partial log retained"
            fi
        ) &
        LOGCAT_PIDS+=( "$!" )
    done
    for PID in "${LOGCAT_PIDS[@]}"; do
        wait "$PID" || true
    done
}

function list_android_games()
{
    STEAMAPPS_PATH="${HOME}/.local/share/Steam/steamapps"
    for GAME in ${STEAMAPPS_PATH}/appmanifest_*.acf; do
        INSTALLDIR="$(grep "\"installdir\"" "${GAME}" | cut -d'"' -f4)"
        if compgen -G "${STEAMAPPS_PATH}/common/${INSTALLDIR}/*.apk" >/dev/null; then
            println "\"$(grep "\"name\"" "${GAME}" | cut -d'"' -f4)\""
        fi
    done
}

function list_live_android_games()
{
    STEAMAPPS_PATH="${HOME}/.local/share/Steam/steamapps"
    for GAME in ${STEAMAPPS_PATH}/appmanifest_*.acf; do
        GAMENAME="$(grep "\"name\"" "${GAME}" | cut -d'"' -f4)"
        if [[ "${GAMENAME}" == "${1:-}"* ]]; then
            INSTALLDIR="$(grep "\"installdir\"" "${GAME}" | cut -d'"' -f4)"
            APPID="$(grep "\"appid\"" "${GAME}" | cut -d'"' -f4)"
            if is_context_live steamlaunch-"${APPID}" && compgen -G "${STEAMAPPS_PATH}/common/${INSTALLDIR}/*.apk" >/dev/null; then
                println "\"${GAMENAME}\""
            fi
        fi
    done
}

function list_contexts()
{
    podman ps -a \
        --filter label=lepton=true \
        --format "{{.Names}}" | sed "s/^lepton-//"
}

function list_live_contexts()
{
    podman ps -a \
      --filter label=lepton=true \
      --format "{{.Names}} {{.Status}}" | grep "Up" | awk '{print $1}' | sed "s/^lepton-//" || true
}

function is_context_live()
{
    local CONTEXT="${1:-${LEPTON_CONTEXT}}"

    list_live_contexts | grep -Fxq "${CONTEXT}" && return 0

    if ! is_steamlaunch "${CONTEXT}"; then
        for GAME in ${STEAMAPPS_PATH}/appmanifest_*.acf; do
            if [[ "$(grep "\"name\"" "${GAME}" | cut -d'"' -f4)" == "${CONTEXT}" ]]; then
                local STEAMLAUNCH_CONTEXT="steamlaunch-$(grep "\"appid\"" "${GAME}" | cut -d'"' -f4)"
                list_live_contexts | grep -Fxq "${STEAMLAUNCH_CONTEXT}"
                return $?
            fi
        done
    fi

    return 1
}

function list_containers()
{
    for CONTEXT in $(list_contexts); do
        if is_context_live "${CONTEXT}"; then
            IP=$(podman_ip "${CONTEXT}" || print "<?>")
            PACKAGES="$(LEPTON_CONTEXT="${CONTEXT}" podman_attach_no_context_check pm list packages -3 2>/dev/null |grep -o "package:.*" || true)"
            if [[ -n "${PACKAGES}" ]]; then
                APP_STR="packages: $(println "${PACKAGES}" | sed "s/package://g" | sed -z 's/\r/,/g' | sed "s/,$//g")"
            else
                APP_STR=""
            fi
            ADB_PORT="$(adb_port "${CONTEXT}")"
            GDB_PORT="$(gdb_port "${CONTEXT}")"
            LLDB_PORT="$(lldb_port "${CONTEXT}")"
            IP_STR="(${IP}, "
            if [[ -n "${ADB_PORT}" ]]; then
                IP_STR+="adb on ${ADB_PORT}, "
            fi
            if [[ -n "${GDB_PORT}" ]]; then
                IP_STR+="gdb on ${GDB_PORT}, "
            fi
            if [[ -n "${LLDB_PORT}" ]]; then
                IP_STR+="lldb on ${LLDB_PORT}, "
            fi
            IP_STR+="${APP_STR})"
            println "${_GREEN}${CONTEXT} ${IP_STR}${_PLAIN}"
        else
            println "${_RED}${CONTEXT}${_PLAIN}"
        fi
    done
}

function cleanup_container()
{
    local CONTEXT="${1:-${LEPTON_CONTEXT}}"

    local EXISTS_STATUS=0 REMOVE_OUTPUT
    timeout --foreground --kill-after=1s 3s podman container exists "lepton-${CONTEXT}" </dev/null || EXISTS_STATUS=$?
    case "$EXISTS_STATUS" in
        0) ;;
        1) println "Container already absent: lepton-${CONTEXT}"; return 0 ;;
        *) println "WARNING: cannot inspect lepton-${CONTEXT}; container and profile retained" >&2; return 0 ;;
    esac
    kill_container "${CONTEXT}" || return 0

    # Removing the stopped container releases its overlay mounts. Android's
    # Settings provider state belongs to the profile and must remain intact.
    if REMOVE_OUTPUT="$(timeout --foreground --kill-after=1s 8s podman rm "lepton-${CONTEXT}" </dev/null 2>&1)"; then
        println "Stopped container removed: lepton-${CONTEXT}; profile retained"
    else
        println "WARNING: stopped container retained: lepton-${CONTEXT}: ${REMOVE_OUTPUT}" >&2
    fi
}

function cleanup_all()
{
    println "Cleaning stopped containers; all Android profiles are retained"
    local CONTEXT
    for CONTEXT in $(list_contexts); do
        cleanup_container "$CONTEXT"
    done
    if [[ " $* " != *" --keep-logcats "* ]]; then
        logcat_debug_clear_all
    fi
}

function extract_file()
{
    local CONTEXT="${1}"
    local FILE_PATH="${2}"
    local DEST_DIR="${3}"

    local DATA_DIR="$(data_mount_path "${CONTEXT}")"

    if [[ "${FILE_PATH}" == "/data/"* ]] && [[ -e "${DATA_DIR}/${FILE_PATH#/data/}" ]]; then
        # File already in `/data`? Copy it out now
        cp -r "${DATA_DIR}/${FILE_PATH#/data/}" "${DEST_DIR}/"
    else
        # Otherwise, get it into `/data`, then copy it out
        podman_attach sh -c "mkdir -p /data/extracted; cp -r '${FILE_PATH}' /data/extracted/"
        cp -r "${DATA_DIR}/extracted/$(lepton_basename "${FILE_PATH}")" "${DEST_DIR}/"
    fi
}

function determine_app()
{
    IS_START=false
    if [[ "$1" == "--start" ]]; then
        IS_START=true
        shift
    fi

    local APP="${1}"

    # If STEAM_COMPAT_CLIENT_INSTALL_PATH is still unset, "guess" it now, to
    # make sure we mount libsteamclient.so if the guessed path is right.
    # Only where Steam is installed: standalone launches work without Steam.
    if [[ -z "${STEAM_COMPAT_CLIENT_INSTALL_PATH:-}" && -d "${STEAM_PATH}" ]]; then
        export STEAM_COMPAT_CLIENT_INSTALL_PATH="${STEAM_PATH}"
    fi

    if ! is_sysbake && [[ "${LEPTON_CONTEXT}" != "dev" ]] && ! is_steamlaunch "${LEPTON_CONTEXT}" && [[ "${LEPTON_CONTEXT}" != *".apk" ]]; then
        # Might be the name of a game, let's see.
        # This might be slow when there's a ton of games, but it's kind of a debug option anyways.
        for GAME in ${STEAMAPPS_PATH}/appmanifest_*.acf; do
            if [[ "$(grep "\"name\"" "${GAME}" | cut -d'"' -f4)" == "${LEPTON_CONTEXT}" ]]; then
                export SteamAppId="$(grep "\"appid\"" "${GAME}" | cut -d'"' -f4)"
                export STEAM_COMPAT_INSTALL_PATH="${STEAMAPPS_PATH}/common/$(grep "\"installdir\"" "${GAME}" | cut -d'"' -f4)"
                export STEAM_COMPAT_DATA_PATH="${STEAMAPPS_PATH}/compatdata/${SteamAppId}"
                # We don't know what the library paths would be, so just make sure we mount everything
                export STEAM_COMPAT_LIBRARY_PATHS="${STEAMAPPS_PATH}"
                export STEAM_COMPAT_SHADER_PATH="${STEAMAPPS_PATH}/shadercache/${SteamAppId}"
                export STEAM_FOSSILIZE_DUMP_PATH="${STEAMAPPS_PATH}/shadercache/${SteamAppId}/fozpipelinesv6/steamapp_pipeline_cache"
                if [[ -n "${APP}" ]]; then
                    export APP_PATH="${STEAM_COMPAT_INSTALL_PATH}/${APP}"
                else
                    APK_FILES=("${STEAM_COMPAT_INSTALL_PATH}"/*.apk)
                    export APP_PATH="$(println "${APK_FILES[0]}")"
                fi
                LEPTON_CONTEXT="steamlaunch-${SteamAppId}"
                break
            fi
        done
    elif [[ "${LEPTON_CONTEXT}" == *".apk" ]]; then
        local APK_FULL_PATH="${LEPTON_CONTEXT}"
        export LEPTON_CONTEXT="$(basename "${APK_FULL_PATH}" | sed 's/[^a-zA-Z0-9_.-]/_/g')"

        if [[ "${IS_START}" == "true" ]]; then
            create_prefix
            local LEPTON_APK_TMPDIR="${LEPTON_PREFIX}/tmp"
            mkdir -p "${LEPTON_APK_TMPDIR}"
            cp "${APK_FULL_PATH}" "${LEPTON_APK_TMPDIR}/"
            cp "$(dirname "${APK_FULL_PATH}")"/steam_appid.txt "${LEPTON_APK_TMPDIR}/" 2>/dev/null || true
            cp "$(dirname "${APK_FULL_PATH}")"/UECommandLine.txt "${LEPTON_APK_TMPDIR}/" 2>/dev/null || true

            if [[ ! -d "$(dirname "${APK_FULL_PATH}")/obb" ]]; then
                echo "WARNING: lepton start foo.apk cannot mount obbs from the same directory as the apk due to overlayfs limitations."
                echo "If you need any obb files, put them into "$(dirname "${APK_FULL_PATH}")/obb", otherwise ignore this message."
            else
                export LEPTON_MOUNT_OBB_DIR="$(cd "$(dirname "${APK_FULL_PATH}")/obb" && pwd)"
            fi

            export APP_PATH="${LEPTON_APK_TMPDIR}/$(basename "${APK_FULL_PATH}")"
            export STEAM_COMPAT_DATA_PATH="${LEPTON_DATA_DIR}/${1:-${LEPTON_CONTEXT}}/compatdata/${LEPTON_CONTEXT}"
            export STEAM_COMPAT_LIBRARY_PATHS="${LEPTON_DATA_DIR}/${1:-${LEPTON_CONTEXT}}/compatdata/${LEPTON_CONTEXT}"
            export STEAM_COMPAT_SHADER_PATH="${LEPTON_DATA_DIR}/${1:-${LEPTON_CONTEXT}}/shadercache/${LEPTON_CONTEXT}"
            export STEAM_FOSSILIZE_DUMP_PATH="${LEPTON_DATA_DIR}/${1:-${LEPTON_CONTEXT}}/shadercache/${LEPTON_CONTEXT}/fozpipelinesv6/steamapp_pipeline_cache"
            mkdir -p "${STEAM_COMPAT_DATA_PATH}"
            mkdir -p "${STEAM_COMPAT_SHADER_PATH}"
        elif is_context_live; then
            export STEAM_COMPAT_DATA_PATH="$(podman inspect -f '{{ index .Config.Labels "STEAM_COMPAT_DATA_PATH" }}' "lepton-${LEPTON_CONTEXT}" 2>/dev/null || true)"
            export STEAM_COMPAT_SHADER_PATH="$(readlink -f "${STEAM_COMPAT_DATA_PATH:-}/../shadercache/${LEPTON_CONTEXT}")"
        fi
    fi

    # A replacement launch must never borrow the old session's temporary
    # resources: confirmed recovery lets its launcher/guardian remove them.
    # Retain any prefix already allocated for this invocation's APK preparation.
    if [[ "${IS_START}" == "true" ]]; then
        create_prefix
    elif is_context_live; then
        export LEPTON_PREFIX="$(podman inspect -f '{{ index .Config.Labels "PREFIX" }}' "lepton-${LEPTON_CONTEXT}" 2>/dev/null || true)"
    fi
}

function remove_context()
{
    local CONTEXT="${1:-${LEPTON_CONTEXT}}"
    # Cleanup already stops first. Never force removal or unmount a profile
    # after an uncertain shutdown; a stopped container can be cleaned later.
    timeout --foreground --kill-after=1s 8s podman rm --ignore "lepton-${CONTEXT}" </dev/null || true
}

function print_apk_info()
{
    if [[ -n "${APP_PACKAGE_ID:-}" ]]; then
        echo "APP ID: ${APP_PACKAGE_ID}"
    else
        echo "APP ID: $("${APK_INFO_EXTRACTOR_PATH}" --print-app-id "$1")"
    fi
    echo "ACTIVITY NAME: $("${APK_INFO_EXTRACTOR_PATH}" --print-activity-name "$1")"
    echo "APP VERSION: $("${APK_INFO_EXTRACTOR_PATH}" --print-app-version "$1")"
    echo "MIN SDK VERSION: $("${APK_INFO_EXTRACTOR_PATH}" --print-min-sdk-version "$1")"
}
