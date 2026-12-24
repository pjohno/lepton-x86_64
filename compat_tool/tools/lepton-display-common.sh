#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# shellcheck disable=SC2154 # display_mode and outer_display belong to the caller.
# Shared display preflight and player diagnostics; sourced by launchers.
# The player's dialogs (lepton_dialog, lepton_dialog_kind) and the AppID.
# shellcheck source=compat_tool/tools/lepton-dialog-common.sh
source "$(dirname -- "${BASH_SOURCE[0]}")/lepton-dialog-common.sh"

# Lepton BinderFS preflight. Never load or install kernel modules.
lepton_check_binder() {
    grep -qw binder /proc/filesystems 2>/dev/null && return 0

    local message
    message="Android Binder kernel support is unavailable.

Lepton requires BinderFS, provided by rust_binder, binder_linux,
or another compatible kernel implementation.

Please initialize Binder support and launch the game again.

Lepton will not install or load kernel modules."

    printf 'ERROR: %s\n' "$message" >&2
    lepton_dialog "Lepton Binder Unavailable" "$message"
    return 1
}

# Lepton writes why a game could not start (for example a refused profile) to
# LEPTON_MESSAGE_FILE; show it once Lepton and the nested Gamescope have exited.
message_file=""
# A first line #lepton-notice (lepton_notice_player) marks a notice from a
# game that did start, such as a data reset.
show_launch_message() {
    [[ -n "$message_file" && -s "$message_file" ]] || return 0
    local first="" title="Lepton: game could not start" text
    IFS= read -r first < "$message_file" || true
    text="$(cat "$message_file")"
    if [[ "$first" == "#lepton-notice" ]]; then
        title="Lepton: game data was reset"
        text="$(tail -n +2 "$message_file")"
    fi
    # The folder Lepton logs to (liblepton/utils.sh): Steam's, or without Steam
    # the user's state folder.
    local logs="$HOME/.steam/steam/logs"
    [[ -d "$HOME/.steam/steam" ]] || logs="${XDG_STATE_HOME:-$HOME/.local/state}/lepton/logs"
    # Lepton names the log it wrote beside the message (liblepton/utils.sh
    # log_to_file): a Library app logs under its App Profile's context, not
    # Steam's app ID. Only a lepton-*.log in that folder is believed.
    local name="lepton-steamlaunch-$app_id.log" recorded=""
    if [[ -f "$message_file.log" && ! -L "$message_file.log" ]]; then
        IFS= read -r recorded < "$message_file.log" || true
        while [[ "$recorded" == //* ]]; do recorded="${recorded#/}"; done
        if [[ "${recorded%/*}" == "$logs" && "${recorded##*/}" =~ ^lepton-[A-Za-z0-9_.-]+\.log$ ]]; then
            name="${recorded##*/}"
        fi
    fi
    [[ "$logs" != "$HOME"/* ]] || logs="~/${logs#"$HOME"/}"
    lepton_dialog "$title" "$text
Details: $logs/$name" 180s
}
cleanup_message_file() { [[ -z "$message_file" ]] || rm -f -- "$message_file" "$message_file.log"; }

app_id="$(lepton_app_id)" || {
    echo "ERROR: A real SteamAppId is required" >&2
    exit 1
}

export SteamAppId="$app_id"

