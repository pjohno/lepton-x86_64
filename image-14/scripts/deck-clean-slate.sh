#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Remove every x86_64 Lepton install and its traces from a Steam Deck, for a
# clean-slate test. Run from the build machine (over SSH) or on the Deck:
#
#   bash image-14/scripts/deck-clean-slate.sh --deck-ip IP --check     # list only
#   bash image-14/scripts/deck-clean-slate.sh --deck-ip IP --execute   # remove
#   bash image-14/scripts/deck-clean-slate.sh --local --check          # on the Deck
#
# Removes only content-identified Lepton tool directories, registrations and
# launchers. Downloads, settings, support directories and ambiguous files stay.
# --game-data explicitly removes positively identified Android profile entries
# using the same plans as leptron; library files and unrelated contents stay.
# Exit Steam and Lepton first. Stopped containers have a separate command:
# leptron containers clean --dry-run (then repeat with confirmation).
# Run from this repository so canonical helpers are available, even when the
# installed tools are broken. Remote mode carries these helpers temporarily.
set -Eeuo pipefail

# Over SSH this script arrives on bash's standard input. Braces make bash read
# the whole script before running it, so no command can swallow the rest.
{
MODE=''
DECK_IP=''
LOCAL=false
GAME_DATA=false
usage() { sed -n '3,/^set -Eeuo/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//'; }
fail() { printf '[FAIL] %s\n' "$*" >&2; exit 1; }
while (($#)); do
    case "$1" in
        --check|--execute) MODE="$1"; shift ;;
        --deck-ip) DECK_IP="${2:?--deck-ip needs an address}"; shift 2 ;;
        --local) LOCAL=true; shift ;;
        --game-data) GAME_DATA=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *) fail "Unknown argument: $1" ;;
    esac
done
[[ -n "$MODE" ]] || { usage >&2; fail 'Choose --check or --execute'; }

if [[ "$LOCAL" == false ]]; then
    [[ "$DECK_IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || fail 'Give --deck-ip IPv4 (or --local on the Deck)'
    extra=()
    [[ "$GAME_DATA" == false ]] || extra+=(--game-data)
    # Carry the canonical management policy with the script: installations on
    # the target may be incomplete or already deleted. Helpers live only in a
    # fresh temporary directory and are removed when the remote shell exits.
    helper_source="$(dirname -- "${BASH_SOURCE[0]}")/../../compat_tool/tools"
    if [[ -f "$helper_source/android_profiles.py" ]]; then
        {
            printf 'export LEPTON_MANAGEMENT_TOOLS="$(mktemp -d /tmp/lepton-cleanup.XXXXXXXX)"\n'
            printf 'trap '\''rm -rf -- "$LEPTON_MANAGEMENT_TOOLS"'\'' EXIT\n'
            for module in android_profiles.py android_library.py lepton_host.py lepton_library_core.py lepton_reset.py lepton_steam.py lepton-manage-installs lepton_stale_resources.py lepton_clean_slate.py lepton_retention.py lepton_retained_guard.py lepton_menu.py lepton_runtime.py lepton_bundle_lib.py; do
                printf 'base64 -d > "$LEPTON_MANAGEMENT_TOOLS/%s" <<'\''LEPTON_HELPER'\''\n' "$module"
                base64 "$helper_source/$module"
                printf 'LEPTON_HELPER\n'
            done
            cat "${BASH_SOURCE[0]}"
        } | ssh "deck@$DECK_IP" bash -s -- --local "$MODE" "${extra[@]}"
        exit $?
    fi
    exec ssh "deck@$DECK_IP" bash -s -- --local "$MODE" "${extra[@]}" < "${BASH_SOURCE[0]}"
fi

# ---- runs on the Deck (or the local machine) ----
[[ $(id -u) -ne 0 ]] || fail 'Run as the normal user, not root'
share="$HOME/.local/share"
# Steam's folder: ~/.steam/root (usually a link to ~/.local/share/Steam).
steam="$share/Steam"
if [[ -e "$HOME/.steam/root" ]]; then
    root="$(realpath -e -- "$HOME/.steam/root")"
    if [[ -d "$steam" && "$(realpath -e -- "$steam")" != "$root" ]]; then
        fail "Two different Steam folders: ~/.steam/root -> $root and $steam. Nothing was removed."
    fi
    steam="$root"
fi

# Refuse while anything Lepton is running.
if pgrep -u "$(id -u)" -f '/compat_tool/(lepton|lepton-x86_64-entry|tools/lepton-gamescope-bridge)( |$)' >/dev/null 2>&1 < /dev/null; then
    fail 'A Lepton game or test is running; stop it first. Nothing was removed.'
fi
running=()
containers=()
if command -v podman >/dev/null 2>&1; then
    while read -r name state; do
        [[ "$name" == lepton-* ]] || continue
        containers+=("$name")
        [[ "$state" != running ]] || running+=("$name")
    done < <(podman ps -a --filter label=lepton=true --format '{{.Names}} {{.State}}' 2>/dev/null < /dev/null || true)
fi
((${#running[@]} == 0)) || fail "Lepton container(s) running: ${running[*]}; stop the game first. Nothing was removed."

targets=()
add() { [[ -e "$1" || -L "$1" ]] && targets+=("$1"); return 0; }
shopt -s nullglob dotglob
for path in "$share"/lepton* "$share"/.lepton-install.*; do
    # Only Lepton installs, backups and unfinished installs (and Lepton's logs dir).
    if [[ -e "$path/compat_tool/lepton" || "$path" == "$share/lepton" || "$path" == "$share"/.lepton-install.* ]]; then
        add "$path"
    fi
done
for path in "$steam"/compatibilitytools.d/*; do
    # Self-contained Lepton installs and their backups, never other tools.
    if [[ -d "$path" && ! -L "$path" && -e "$path/compat_tool/lepton" && -d "$path/compat_tool/liblepton" ]] ||
       [[ "$path" == "$steam"/compatibilitytools.d/.lepton-install.* ]]; then
        add "$path"
    fi
done
# ~/.local/bin/leptron only while it is a Lepton tool's link: an
# independently installed Leptron's command is not Lepton's to remove.
if [[ -L "$HOME/.local/bin/leptron" && "$(readlink -- "$HOME/.local/bin/leptron")" == */compat_tool/tools/leptron ]]; then
    add "$HOME/.local/bin/leptron"
fi
for path in "$steam"/compatibilitytools.d/lepton*.vdf "$HOME"/.local/bin/lepton-* \
            "$share"/applications/lepton-x86_64-*.desktop "$share"/applications/lepton-release-manager.desktop \
            "$HOME"/Desktop/lepton-*.desktop \
            "$HOME"/Downloads/lepton-x86_64-*.tar.gz* \
            "$HOME"/Downloads/lepton-x86_64-*.install.sh; do
    add "$path"
done
add "$HOME/.config/lepton-x86_64"
add "$share/lepton-release-manager"   # Leptron: Tool Update
add "$share/lepton-commands"          # links used by the menu entries
add "$HOME/Downloads/lepton-deck-bundles"
# Use the common profile policy even when installed tools are broken.
management_tools="${LEPTON_MANAGEMENT_TOOLS:-$(dirname -- "${BASH_SOURCE[0]:-/nonexistent}")/../../compat_tool/tools}"
[[ -f "$management_tools/lepton_clean_slate.py" ]] || fail 'Cleanup helpers unavailable; run this script from the repository. Nothing was changed.'
python3 "$management_tools/lepton_clean_slate.py" "$MODE" "$GAME_DATA" "${targets[@]}"
}
