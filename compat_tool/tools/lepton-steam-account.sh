# SPDX-License-Identifier: MIT
# Steam account choice for the tap-only GUIs (sourced, never run). One
# account is used without asking; several are offered in a list with each
# profile name and account ID, and nothing is ever preselected or guessed.
#
#   choose_steam_account ADD_GAME UI TITLE PROMPT
#
# UI is zenity or kdialog. Sets STEAM_USERDATA (the userdata/<id> folder to
# pass as --userdata) and STEAM_ACCOUNT (how to name it to the user).
# Returns 0 when an account is chosen, 1 when the user cancels, and 2 on an
# error, with the message to show in STEAM_ACCOUNT_ERROR. Reads only.
# shellcheck disable=SC2034  # STEAM_* are read by the GUIs that source this.

choose_steam_account() {
    local add_game="$1" ui="$2" title="$3" prompt="$4" out row dir id name picked i
    local -a rows=() dirs=() labels=() args=()
    STEAM_USERDATA='' STEAM_ACCOUNT='' STEAM_ACCOUNT_ERROR=''
    if ! out="$(python3 "$add_game" --list-users 2>&1)"; then
        STEAM_ACCOUNT_ERROR="Cannot read Steam's accounts:

${out#ERROR: }"
        return 2
    fi
    while IFS= read -r row; do
        [[ -n "$row" ]] && rows+=("$row")
    done <<< "$out"
    if ((${#rows[@]} == 0)); then
        STEAM_ACCOUNT_ERROR='No Steam account was found on this computer.

Start Steam and sign in to your Steam account, then exit Steam and try again.'
        return 2
    fi
    for row in "${rows[@]}"; do
        IFS=$'\t' read -r dir id name <<< "$row"
        if [[ -z "$dir" || ! "$id" =~ ^[0-9]+$ ]]; then
            STEAM_ACCOUNT_ERROR="Unexpected Steam account list:

$out"
            return 2
        fi
        dirs+=("$dir")
        if [[ -n "$name" ]]; then labels+=("$name (account ID $id)"); else labels+=("Steam account ID $id"); fi
        if [[ "$ui" == zenity ]]; then
            args+=(FALSE "$dir" "${name:-Steam account}" "$id")
        else
            args+=("$dir" "${labels[-1]}" off)
        fi
    done
    if ((${#dirs[@]} == 1)); then
        STEAM_USERDATA="${dirs[0]}" STEAM_ACCOUNT="${labels[0]}"
        return 0
    fi
    if [[ "$ui" == zenity ]]; then
        picked="$(zenity --list --radiolist --title="$title" --text="$prompt" \
            --column= --column=Folder --column='Steam account' --column='Account ID' \
            --hide-column=2 --print-column=2 --width=560 --height=360 "${args[@]}" 2>/dev/null)" || return 1
        # Some zenity versions print the value twice ("a|a") after a double tap.
        picked="${picked%%|*}"
    else
        picked="$(kdialog --title "$title" --radiolist "$prompt" "${args[@]}")" || return 1
    fi
    [[ -n "$picked" ]] || return 1
    for i in "${!dirs[@]}"; do
        if [[ "${dirs[i]}" == "$picked" ]]; then
            STEAM_USERDATA="$picked" STEAM_ACCOUNT="${labels[i]}"
            return 0
        fi
    done
    STEAM_ACCOUNT_ERROR="The selected Steam account ($picked) is not in Steam's account list."
    return 2
}
