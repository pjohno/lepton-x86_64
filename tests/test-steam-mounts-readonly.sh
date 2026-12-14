#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Every Android process is root in the container, so host folders that hold
# programs the host runs (the Steam client, Steam libraries with other games
# and Proton prefixes) are mounted read-only; only the game's own external
# storage and its own context folder stay writable. LEPTON_STEAM_MOUNTS=rw
# restores the old mounts for diagnosis.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
fail() { echo "FAIL: $*" >&2; exit 1; }
m="$repo/compat_tool/liblepton/mounting.sh"
print() { printf '%s' "$*"; }
eval "$(sed -n '/^function lepton_steam_mount_mode()/,/^}/p' "$m")"
[[ "$(unset LEPTON_STEAM_MOUNTS; lepton_steam_mount_mode)" == ro ]] || fail "default is not ro"
[[ "$(LEPTON_STEAM_MOUNTS=rw lepton_steam_mount_mode)" == rw ]] || fail "rw opt-in"
if LEPTON_STEAM_MOUNTS=yes lepton_steam_mount_mode >/dev/null; then fail "unknown value accepted"; fi
grep -q 'lepton_steam_mount_mode >/dev/null ||' "$m" || fail "setup_mounts does not refuse unknown values"

body="$(sed -n '/^function setup_mounts()/,/^}/p' "$m")"
grep -q 'podman_mount_entry "${STEAM_COMPAT_CLIENT_INSTALL_PATH}" "${STEAM_COMPAT_CLIENT_INSTALL_PATH}" "${STEAM_MOUNT_MODE}"' <<<"$body" \
    || fail "Steam client mount does not follow the mode"
grep -q 'podman_mount_entry "${library_path}" "${library_path}" "${STEAM_MOUNT_MODE}"' <<<"$body" \
    || fail "library mounts do not follow the mode"
! grep -Eq 'podman_mount_entry "\$\{(STEAM_COMPAT_CLIENT_INSTALL_PATH|library_path)\}" "[^"]*" rw' <<<"$body" \
    || fail "a Steam client or library mount is still rw"
! grep -q 'podman_mount_entry "${LEPTON_DATA_DIR}" "${LEPTON_DATA_DIR}"' <<<"$body" \
    || fail "all contexts are still mounted"
grep -q 'podman_mount_entry "${LEPTON_DATA_DIR}/${LEPTON_CONTEXT}" "${LEPTON_DATA_DIR}/${LEPTON_CONTEXT}" rw' <<<"$body" \
    || fail "own context folder not mounted"
# The game's own external storage is writable where Android uses it, as
# /data/media/0, and is not also mounted at its host path (inside a
# read-only library).
grep -q 'podman_mount_entry "${TARGET_PATH}" /data/media/0 rw' <<<"$body" || fail "external storage not mounted as /data/media/0"
! grep -q 'podman_mount_entry "${TARGET_PATH}" "${TARGET_PATH}" rw' <<<"$body" || fail "external storage still mounted at its host path"
# Kernel debug/trace filesystems only when tracing is wanted.
trace="$(grep -n -B2 -A1 'podman_mount_entry "/sys/kernel/tracing"' "$m")"
[[ "$trace" == *'if steamos_devmode_enabled || [[ "${LEPTON_KERNEL_TRACING:-false}" == true ]]; then'* ]] \
    || fail "tracefs mounted unconditionally: $trace"
echo 'PASS: Steam client and libraries are read-only; only own external storage and context are writable'
