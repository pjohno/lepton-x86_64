#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Finding C (notes/phase0-verification.md): a standalone launch (leptron run,
# lepton-play) must not need Steam installed, configured or running. Steam's
# folders and pipe are mounted only where they exist; logs never create a
# fake ~/.steam folder; Steam launches keep their mounts.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
fail() { echo "FAIL: $*" >&2; exit 1; }
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
lib="$repo/compat_tool/liblepton"

# --- Log folder ---------------------------------------------------------------
log_path() {   # HOME -> STEAM_LOG_PATH chosen by utils.sh (its top-level block)
    HOME="$1" XDG_STATE_HOME="" bash -c "$(sed -n '/^# Lepton.s logs sit beside Steam.s/,/^mkdir -p "\${STEAM_LOG_PATH}"/p' "$lib/utils.sh")
printf '%s' \"\$STEAM_LOG_PATH\""
}
mkdir -p "$work/no-steam"
[[ "$(log_path "$work/no-steam")" == "$work/no-steam/.local/state/lepton/logs" ]] || fail "log path without Steam"
[[ ! -e "$work/no-steam/.steam" ]] || fail "a fake ~/.steam was created"
[[ -d "$work/no-steam/.local/state/lepton/logs" ]] || fail "Lepton log folder not created"
mkdir -p "$work/steam/.local/share/Steam" "$work/steam/.steam"
ln -s ../.local/share/Steam "$work/steam/.steam/steam"
[[ "$(log_path "$work/steam")" == "$work/steam/.steam/steam/logs" ]] || fail "log path with Steam"
[[ -d "$work/steam/.local/share/Steam/logs" ]] || fail "Steam log folder not created"
mkdir -p "$work/removed/.steam"
ln -s ../.local/share/Steam "$work/removed/.steam/steam"   # Steam uninstalled: dangling link
[[ "$(log_path "$work/removed")" == "$work/removed/.local/state/lepton/logs" ]] || fail "log path with a dangling link"
[[ ! -e "$work/removed/.local/share/Steam" ]] || fail "Steam's folder was created through a dangling link"

# --- Steam client guess --------------------------------------------------------
eval "$(sed -n '/^function determine_app()/,/^}/p' "$lib/liblepton.sh")"
is_sysbake() { return 1; }
is_steamlaunch() { [[ "${1:-$LEPTON_CONTEXT}" == steamlaunch-* ]]; }
is_context_live() { return 1; }
create_prefix() { :; }
guess() {   # HOME -> STEAM_COMPAT_CLIENT_INSTALL_PATH after determine_app
    (
        HOME="$1"; STEAM_PATH="$1/.local/share/Steam"; STEAMAPPS_PATH="$STEAM_PATH/steamapps"
        unset STEAM_COMPAT_CLIENT_INSTALL_PATH
        LEPTON_CONTEXT=steamlaunch-2147483649
        determine_app --start ""
        printf '%s' "${STEAM_COMPAT_CLIENT_INSTALL_PATH:-}"
    )
}
[[ -z "$(guess "$work/no-steam")" ]] || fail "a Steam client folder was guessed on a host without Steam"
[[ "$(guess "$work/steam")" == "$work/steam/.local/share/Steam" ]] || fail "the Steam client folder is no longer guessed"

# --- Mounts --------------------------------------------------------------------
m="$lib/mounting.sh"
body="$(sed -n '/^function setup_mounts()/,/^}/p' "$m")"
grep -q 'podman_mount_entry_optional "${HOME}/.steam/steam.pipe" "/lepton/steam.pipe" rw' "$m" ||
    fail "Steam's pipe is still a required mount"
! grep -q 'podman_mount_entry "${HOME}/.steam/steam.pipe"' "$m" || fail "Steam's pipe mounted unconditionally"
grep -q 'if \[\[ -d "${STEAM_COMPAT_CLIENT_INSTALL_PATH}" \]\]; then' <<<"$body" || fail "client mount not conditional"
grep -q 'if \[\[ ! -d "${library_path}" \]\]; then' <<<"$body" || fail "library mounts not conditional"
# podman_mount_entry_optional mounts what exists (a pipe or socket too) and
# skips what does not, so Podman never sees a missing source.
eval "$(sed -n '/^function podman_mount_entry_optional()/,/^}/p' "$m")"
podman_cmdline() { printf '%s\n' "$*" >> "$work/cmdline"; }
podman_mount_entry_optional "$work/no-steam/.steam/steam.pipe" /lepton/steam.pipe rw
[[ ! -e "$work/cmdline" ]] || fail "a missing pipe was mounted"
mkfifo "$work/steam/.steam/steam.pipe"
HOME="$work/steam" podman_mount_entry_optional "$work/steam/.steam/steam.pipe" /lepton/steam.pipe rw
grep -q "source=$work/steam/.steam/steam.pipe,destination=/lepton/steam.pipe,rw" "$work/cmdline" ||
    fail "an existing pipe was not mounted"
echo 'PASS: standalone launches without Steam: no Steam folder guessed or created, pipe and Steam folders mounted only where they exist; Steam hosts unchanged'
