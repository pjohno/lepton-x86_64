#!/bin/bash

function println()
{
    printf '%s\n' "$@"
}

function print()
{
    printf '%s' "$@"
}

# x86_64 port: during a game launch the Gamescope bridge passes
# LEPTON_MESSAGE_FILE and shows its contents as a popup once Lepton exits,
# so failures are not silent. The first (most specific) message wins, but a
# notice (lepton_notice_player) gives way to any failure.
LEPTON_NOTICE_LINE='#lepton-notice'
function lepton_tell_player()
{
    [[ -n "${LEPTON_MESSAGE_FILE:-}" && -f "$LEPTON_MESSAGE_FILE" && ! -L "$LEPTON_MESSAGE_FILE" ]] || return 0
    if [[ -s "$LEPTON_MESSAGE_FILE" ]]; then
        local FIRST=""
        IFS= read -r FIRST < "$LEPTON_MESSAGE_FILE" || true
        [[ "$FIRST" == "$LEPTON_NOTICE_LINE" ]] || return 0
    fi
    printf '%s\n' "$@" > "$LEPTON_MESSAGE_FILE" 2>/dev/null || true
}

# Something the player should know although the game started: shown, like a
# failure, once the game has closed (the bridge titles it as a notice).
function lepton_notice_player()
{
    [[ -n "${LEPTON_MESSAGE_FILE:-}" && -f "$LEPTON_MESSAGE_FILE" && ! -L "$LEPTON_MESSAGE_FILE" &&
       ! -s "$LEPTON_MESSAGE_FILE" ]] || return 0
    printf '%s\n' "$LEPTON_NOTICE_LINE" "$@" > "$LEPTON_MESSAGE_FILE" 2>/dev/null || true
}

# Status screen (v0.5.0 images): one line over the Leptron wallpaper while a
# game is installed, updated or started. Images without the app, a stopped
# container or a failed start leave the launch unchanged.
LEPTON_STATUS_APK='system/system_ext/app/LeptonStatus/LeptonStatus.apk'
function lepton_status_screen_available()
{
    [[ "${LEPTON_STATUS_SCREEN:-true}" != false ]] || return 1
    local FILE
    for FILE in "${LEPTON_DIR}/../images/rootfs_overlay/${LEPTON_STATUS_APK}" \
                "${LEPTON_TEST_ROOTFS:-${LEPTON_DIR}/../images/rootfs}/${LEPTON_STATUS_APK}"; do
        [[ -f "${FILE}" ]] && return 0
    done
    return 1
}

# The name the player knows: the library's name for the app, else "the game".
function lepton_game_title()
{
    local NAME=""
    if declare -F google_play_mode >/dev/null && google_play_mode; then
        printf '%s\n' "Google Play"
        return
    fi
    if declare -F lepton_managed_app >/dev/null && lepton_managed_app && [[ -n "${LEPTON_LIBRARY_ROOT:-}" ]]; then
        NAME="$(python3 -E -c 'import json, sys; print(json.load(open(sys.argv[1])).get("name") or "")' \
            "${LEPTON_LIBRARY_ROOT}/$(get_app_id)/config.json" 2>/dev/null | head -n 1 | tr -d '\000-\037')" || NAME=""
    fi
    printf '%s\n' "${NAME:-the game}"
}

function lepton_show_status()
{
    lepton_status_screen_available || return 0
    # A subshell: podman_attach exits when the container has gone.
    ( podman_attach --no-term am start -n lepton.status/.StatusActivity --es message "$1" ) \
        </dev/null >/dev/null 2>&1 || true
}

function die()
{
    printf '%s\n' "$@" >&2
    lepton_tell_player "$@"
    exit 1
}

function container_pid()
{
    print "$(podman inspect -f '{{.State.Pid}}' "lepton-${LEPTON_CONTEXT}" 2>/dev/null || true)"
}

function gdb_port()
{
    if [[ -n "${LEPTON_GDB_PORT:-}" ]]; then
        print "${LEPTON_GDB_PORT}"
        return
    fi
    podman inspect -f '{{ index .Config.Labels "gdb_port" }}' "lepton-${1:-${LEPTON_CONTEXT}}" 2>/dev/null || true
}

function lldb_port()
{
    if [[ -n "${LEPTON_LLDB_PORT:-}" ]]; then
        print "${LEPTON_LLDB_PORT}"
        return
    fi
    podman inspect -f '{{ index .Config.Labels "lldb_port" }}' "lepton-${1:-${LEPTON_CONTEXT}}" 2>/dev/null || true
}

function adb_port()
{
    if [[ -n "${LEPTON_ADB_PORT:-}" ]]; then
        print "${LEPTON_ADB_PORT}"
        return
    fi
    podman inspect -f '{{ index .Config.Labels "adb_port" }}' "lepton-${1:-${LEPTON_CONTEXT}}" 2>/dev/null || true
}

# Faster alternative to invoking $(basename foo)
function lepton_basename()
{
    print "${1##*/}"
}

function wait_for_file()
{
    local FILE="$(lepton_basename "${1}")"
    local DIR="$(dirname "${1}")"
    local ALLOW_PREEXIST="${2:-}"
    mkdir -p "${DIR}"
    (
        uninherit_lepton_lock

        inotifywait -qq -e modify -e moved_to -e create -e delete_self --include="^${DIR}/(${FILE})?\$" "${DIR}"
    ) 2>/dev/null >/dev/null &
    local INOTIFY_PID="$!"

    if [[ "${ALLOW_PREEXIST}" != "--allow-preexist" ]] && [[ -e "${1}" ]]; then
        kill "${INOTIFY_PID}" 2>/dev/null >/dev/null || true
    fi
    wait "${INOTIFY_PID}" 2>/dev/null >/dev/null || true
}

function wait_for_container_file()
{
    if [[ "${1}" == "/data/"* ]]; then
        wait_for_file "$(data_mount_path)/${1#/data/}" "${2:-}"
    else
        die "Can't wait for file outside of /data: \"${1}\"."
    fi
}

# Lepton's logs sit beside Steam's when Steam is installed. Without Steam
# (or with a dangling ~/.steam/steam after Steam was removed) they go to a
# Lepton folder: creating ~/.steam/steam/logs would put a fake Steam folder
# where Steam installs itself.
if [[ -d "$HOME/.steam/steam" ]]; then
    STEAM_LOG_PATH="$HOME/.steam/steam/logs"
else
    STEAM_LOG_PATH="${XDG_STATE_HOME:-$HOME/.local/state}/lepton/logs"
fi
mkdir -p "${STEAM_LOG_PATH}"

function lepton_version()
{
    cat "$(dirname "${LEPTON_DIR}")/version.txt" 2>/dev/null ||
    git -C "${LEPTON_DIR}" describe HEAD 2>/dev/null ||
    echo "<unknown version>"
}

function lepton_rootfs_version()
{
    cat "$(dirname "${LEPTON_DIR}")/images/version.txt" 2>/dev/null ||
    echo "<unknown version>"
}

function lepton_log_file()
{
    local CONTEXT="${1:-${LEPTON_CONTEXT}}"
    print "${1:-/${STEAM_LOG_PATH}/lepton-${CONTEXT}.log}"
}


function log_to_file()
{
    LEPTON_LOG_FILE="$(lepton_log_file)"
    # The launch popup names this log (tools/lepton-display-common.sh).
    if [[ -n "${LEPTON_MESSAGE_FILE:-}" && -f "$LEPTON_MESSAGE_FILE" && ! -L "$LEPTON_MESSAGE_FILE" ]]; then
        printf '%s\n' "${LEPTON_LOG_FILE}" > "${LEPTON_MESSAGE_FILE}.log" 2>/dev/null || true
    fi

    mv "${LEPTON_LOG_FILE}" "${LEPTON_LOG_FILE%.log}.prev.log" 2>/dev/null || true

    # Logcat is mirrored here and can contain non-text bytes: grep -a keeps
    # filtering lines instead of switching to "binary file matches" and
    # discarding the rest of the log.
    exec 1> >(uninherit_lepton_lock; grep -a --line-buffered -v "skipping destruction (fork without exec?)" | grep -a --line-buffered -v "from LD_PRELOAD cannot be preloaded" | tee -a --output-error=warn-nopipe "${LEPTON_LOG_FILE}" || true) 2>&1

    # When we start logging to file, we want to make it easy to differentiate different runs, so let's print empty lines, the date, and the PID:
    printf "\n\nLepton %s (rootfs %s) starting up at %s\n" "$(lepton_version)" "$(lepton_rootfs_version)" "$(date)"
}

function prepend_subsys()
{
    local SUBSYS="${1}"
    local COLOR="${_RED}"
    # Special-case sysbake
    if [[ "${SUBSYS}" == "sysbake" ]]; then
        COLOR="${_GREEN}"
    fi

    exec 1> >(sed -u "s/^/[${COLOR}${1}${_PLAIN}]: /")
    exec 2>&1
}

# Reads the value of a current setting and appends a new value onto
# the end of it, (colon-separated) but not including an empty entry
# at the beginning of the list.
function settings_path_insert()
{
    local VAR_NAME="${1}"
    local VALUE="${2}"

    cat <<-EOF
${VAR_NAME}=\$(settings get global ${VAR_NAME});
if [ "\${${VAR_NAME}}" = "null" ]; then
settings put global ${VAR_NAME} ${VALUE};
else
settings put global ${VAR_NAME} \${${VAR_NAME}}:${VALUE};
fi;
EOF
}

function colon_path_list()
{
    local IFS=:
    println "$*"
}

# lock_lepton is defined by the launcher alongside its initial acquisition.
# A background subshell that called uninherit_lepton_lock has no descriptor
# left to unlock (helpers such as logcat_container unlock before long
# commands): nothing to do there, rather than "flock: N: Bad file descriptor".
function unlock_lepton()
{
    [[ -n "${LEPTON_LOCKFD:-}" ]] || return 0
    flock -u "${LEPTON_LOCKFD}"
}

function uninherit_lepton_lock()
{
    if [[ -n "${LEPTON_LOCKFD:-}" ]]; then
        exec {LEPTON_LOCKFD}>&-
        LEPTON_LOCKFD=
    fi
    if [[ -n "${LEPTON_LIBRARY_LOCKFD:-}" ]]; then
        exec {LEPTON_LIBRARY_LOCKFD}>&-
        LEPTON_LIBRARY_LOCKFD=
    fi
}

