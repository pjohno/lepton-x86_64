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
# The writable external storage mount comes after the read-only parents, only
# for the game's own compatdata, and only where a parent mount exposes it.
ext="$(grep -n -A5 'Writable external storage inside a read-only Steam library' <<<"$body")"
[[ "$ext" == *'"${STEAM_MOUNT_MODE:-}" == ro'* && "$ext" == *'"${STEAM_COMPAT_DATA_PATH:-/nonexistent}/external"'* &&
   "$ext" == *'host_path_in_container "${TARGET_PATH}"'* && "$ext" == *'podman_mount_entry "${TARGET_PATH}" "${TARGET_PATH}" rw'* ]] \
    || fail "external storage mount: $ext"
lib_line="$(grep -n 'podman_mount_entry "${library_path}"' <<<"$body" | cut -d: -f1)"
ext_line="$(grep -n 'podman_mount_entry "${TARGET_PATH}" "${TARGET_PATH}" rw' <<<"$body" | cut -d: -f1)"
(( lib_line < ext_line )) || fail "external mount registered before library mounts"
# Kernel debug/trace filesystems only when tracing is wanted.
trace="$(grep -n -B2 -A1 'podman_mount_entry "/sys/kernel/tracing"' "$m")"
[[ "$trace" == *'if steamos_devmode_enabled || [[ "${LEPTON_KERNEL_TRACING:-false}" == true ]]; then'* ]] \
    || fail "tracefs mounted unconditionally: $trace"
echo 'PASS: Steam client and libraries are read-only; only own external storage and context are writable'
