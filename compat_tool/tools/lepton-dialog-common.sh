#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# shellcheck disable=SC2154 # display_mode, outer_display and app_id belong to the caller.
# Dialogs for the player during a launch; sourced by lepton-display-common.sh
# (the Gamescope bridge and direct Wayland) and by lepton-launch-dialog (the
# launch checks, which run before either). Gaming Mode only shows windows
# tagged with the running game's AppID, so there a dialog is a scaled Qt
# dialog on Steam's X11 display, tagged STEAM_GAME; on the desktop a regular
# dialog.

# The launch's Steam AppID: SteamAppId, or for a non-Steam shortcut the high
# half of SteamGameId. Prints nothing and fails when there is none.
lepton_app_id() {
    local id="${SteamAppId:-}" hex
    if [[ ! "$id" =~ ^[1-9][0-9]*$ && "${SteamGameId:-}" =~ ^[0-9]+$ ]]; then
        printf -v hex '%016x' "$SteamGameId"
        id="$((16#${hex:0:8}))"
    fi
    [[ "$id" =~ ^[1-9][0-9]*$ ]] || return 1
    printf '%s\n' "$id"
}

# The display mode when LEPTON_DISPLAY_MODE is auto: desktop or gaming.
# Gaming Mode must keep its tested SDL/X11 fullscreen path. A KDE Plasma
# Wayland desktop can instead use Gamescope's native Wayland window backend.
# Wayland variables alone are not sufficient: Gaming Mode is also Wayland.
# SteamOS's Gaming Mode session exports GAMESCOPE_WAYLAND_DISPLAY. Without that
# or a KDE session, prefer a desktop window: a fullscreen Gaming Mode window on
# a desktop has no way out on a Steam Deck.
lepton_auto_display_mode() {
    local session_hint="${XDG_CURRENT_DESKTOP:-} ${XDG_SESSION_DESKTOP:-} ${DESKTOP_SESSION:-}"
    session_hint="${session_hint,,}"
    if [[ "${XDG_SESSION_TYPE:-}" == wayland &&
          " $session_hint " =~ (kde|plasma) ]]; then
        echo desktop
    elif [[ -n "${GAMESCOPE_WAYLAND_DISPLAY:-}" ]]; then
        echo gaming
    elif [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
        echo "WARNING: display mode uncertain (no KDE or Gamescope session found); using a desktop window. Set LEPTON_DISPLAY_MODE=gaming to override." >&2
        echo desktop
    else
        echo "WARNING: display mode uncertain and no Wayland display; using the Gaming Mode (X11) path. Set LEPTON_DISPLAY_MODE to override." >&2
        echo gaming
    fi
}

# KIND TITLE MESSAGE [TIMEOUT [OK_LABEL [CANCEL_LABEL]]]
# KIND is error, info or question. Returns 0 when the player chose OK (Yes
# for a question), 3 when no dialog can be shown, otherwise non-zero (No,
# closed, timed out, or a Gaming Mode window that could not be tagged).
lepton_dialog_kind() {
    local kind="$1" title="$2" message="$3" limit="${4:-60s}" ok="${5:-}" cancel="${6:-}"
    local -a kd zn
    case "$kind" in
        error) kd=(--error "$message"); zn=(--error) ;;
        info) kd=(--msgbox "$message"); zn=(--info) ;;
        question) kd=(--yesno "$message"); zn=(--question) ;;
        *) echo "ERROR: unknown dialog kind: $kind" >&2; return 2 ;;
    esac
    if [[ -n "$ok" ]]; then
        if [[ "$kind" == question ]]; then
            kd=(--yes-label "$ok" "${kd[@]}")
        else
            kd=(--ok-label "$ok" "${kd[@]}")
        fi
        zn+=("--ok-label=$ok")
    fi
    if [[ -n "$cancel" && "$kind" == question ]]; then
        kd=(--no-label "$cancel" "${kd[@]}")
        zn+=("--cancel-label=$cancel")
    fi

    # Desktop Wayland has no outer X11 window to tag; show a regular dialog.
    if [[ "$display_mode" == desktop ]]; then
        local tool="${LEPTON_DIALOG:-}" platform=wayland
        [[ -n "${WAYLAND_DISPLAY:-}" ]] || platform=xcb
        if [[ -z "$tool" ]]; then
            if command -v kdialog >/dev/null 2>&1; then
                tool=kdialog
            elif command -v zenity >/dev/null 2>&1; then
                tool=zenity
            fi
        fi
        case "$tool" in
            kdialog) QT_QPA_PLATFORM="$platform" timeout "$limit" kdialog --title "$title" "${kd[@]}" ;;
            zenity) timeout "$limit" zenity "${zn[@]}" --no-markup --title="$title" --text="$message" ;;
            *) return 3 ;;
        esac
        return
    fi

    # Show a scaled Qt dialog through X11, tagged for Steam Gamescope.
    command -v kdialog >/dev/null 2>&1 || return 3
    local win="" dialog_pid status=0 tagged=0 i

    DISPLAY="$outer_display" QT_QPA_PLATFORM=xcb QT_SCALE_FACTOR=2 \
        timeout "$limit" kdialog --title "$title" "${kd[@]}" &
    dialog_pid=$!

    for ((i=0; i<80; i++)); do
        kill -0 "$dialog_pid" 2>/dev/null || break

        win=$(DISPLAY="$outer_display" xwininfo -root -tree 2>/dev/null |
            awk -v title="$title" \
                'index($0, "\"" title "\"") {print $1; exit}') || win=

        [[ -n "$win" ]] && break
        sleep 0.1
    done

    if [[ -n "$win" ]] && DISPLAY="$outer_display" xprop -id "$win" \
            -f STEAM_GAME 32c -set STEAM_GAME "$app_id"; then
        echo "Assigned Steam AppID $app_id to dialog window $win"
        tagged=1
    else
        echo "WARNING: Could not identify the kdialog window" >&2
        kill "$dialog_pid" 2>/dev/null || true
    fi

    wait "$dialog_pid" 2>/dev/null || status=$?
    # An untagged window stays behind Steam: the player never answered it.
    (( tagged )) || return 1
    return "$status"
}

# Error popup for the player: TITLE MESSAGE [TIMEOUT]. Never fails.
lepton_dialog() {
    lepton_dialog_kind error "$1" "$2" "${3:-60s}" || true
    return 0
}
