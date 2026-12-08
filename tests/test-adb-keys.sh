#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# adbd requires authentication (ro.adb.secure=1). Each launch mounts, read-only
# at /adb_keys, exactly Lepton's own per-user key and the user's own adb key,
# and the launcher's adb sessions present Lepton's key. The image must not set
# ro.debuggable itself: the build variant decides it, so a user build is not
# made to claim it is debuggable.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }

print() { printf '%s' "$*"; }
println() { printf '%s\n' "$*"; }
die() { printf 'DIE: %s\n' "$*" >&2; exit 1; }
prefix() { printf '%s' "$work/prefix"; }
LEPTON_CONTEXT=test
# shellcheck source=../compat_tool/liblepton/networking.sh
source "$repo/compat_tool/liblepton/networking.sh"
mkdir -p "$work/prefix" "$work/bin"

# A stand-in adb whose keygen behaves like adb's: FILE and FILE.pub.
cat > "$work/bin/adb" <<'EOF'
#!/bin/bash
[[ "$1" == keygen ]] || exit 2
printf 'PRIVATE\n' > "$2"; printf 'QAAAAlepton-key lepton@host\n' > "$2.pub"
echo "$2" >> "${KEYGEN_LOG:?}"
EOF
chmod +x "$work/bin/adb"
export KEYGEN_LOG="$work/keygen.log"

# First launch: the key is created privately and is the only key without a user key.
HOME="$work/home1" ADB="$work/bin/adb"
write_adb_keys_file >/dev/null
[[ "$(cat "$(adb_keys_file)")" == 'QAAAAlepton-key lepton@host' ]] || fail "keys file: $(cat "$(adb_keys_file)")"
[[ "$(stat -c %a "$HOME/.local/share/lepton/adb")" == 700 ]] || fail "key directory is not private"
[[ "$(stat -c %a "$HOME/.local/share/lepton/adb/adbkey")" == 600 ]] || fail "private key is not 0600"
# Later launches reuse it; the user's own adb key is added when present.
mkdir -p "$HOME/.android"; printf 'QAAAAuser-key user@host\n' > "$HOME/.android/adbkey.pub"
write_adb_keys_file >/dev/null
[[ "$(wc -l < "$KEYGEN_LOG")" == 1 ]] || fail "key regenerated"
[[ "$(grep -c . "$(adb_keys_file)")" == 2 ]] && grep -qx 'QAAAAuser-key user@host' "$(adb_keys_file)" \
    || fail "user key missing: $(cat "$(adb_keys_file)")"
# Keys from an earlier launch are never carried over.
printf 'QAAAAstale\n' >> "$(adb_keys_file)"
rm "$HOME/.android/adbkey.pub"
write_adb_keys_file >/dev/null
! grep -q 'stale\|user-key' "$(adb_keys_file)" || fail "keys carried over between launches"
# Without an adb client there is no Lepton key, no failure and no launch noise
# (Steam launches never use adb); the adb install route warns instead.
HOME="$work/home2" ADB="$work/missing-adb"
out="$(write_adb_keys_file)"
[[ ! -s "$(adb_keys_file)" && -z "$out" ]] || fail "missing adb client not handled: $out"
grep -A4 'export ADB_VENDOR_KEYS=' "$repo/compat_tool/liblepton/liblepton.sh" | grep -q 'adbd will refuse this installation' \
    || fail "adb install route does not warn about a missing key"

# The mount is read-only, at a path adbd reads, and not for sysbake.
mounting="$repo/compat_tool/liblepton/mounting.sh"
block="$(grep -n -A4 'Keys adbd accepts' "$mounting")"
[[ "$block" == *'if ! is_sysbake; then'* && "$block" == *'podman_mount_entry "$(adb_keys_file)" "/adb_keys" ro'* ]] \
    || fail "adb keys mount: $block"
# The launcher's adb server starts with Lepton's key.
lib="$repo/compat_tool/liblepton/liblepton.sh"
key_line="$(grep -n 'export ADB_VENDOR_KEYS="$(lepton_adb_key)"' "$lib" | cut -d: -f1)"
kill_line="$(grep -n '"$ADB" -P "${TEMP_PORT}" kill-server' "$lib" | head -1 | cut -d: -f1)"
[[ -n "$key_line" && -n "$kill_line" && "$key_line" -lt "$kill_line" ]] || fail "ADB_VENDOR_KEYS not set before the adb server starts"

# Image: authentication on; ro.debuggable left to the build variant; debug tools debug-only.
device="$repo/image-14/android_device_valve_lepton/device.mk"
grep -Eq '^\s*ro\.adb\.secure=1\s*$' "$device" || fail "ro.adb.secure=1 missing"
! grep -Eq '^\s*ro\.(adb\.secure=0|debuggable=)' "$device" || fail "device.mk sets ro.debuggable or disables adb authentication"
! grep -Eq '^PRODUCT_PACKAGES \+= (strace|gdbserver)$' "$device" || fail "strace/gdbserver installed on user builds"
grep -qx 'PRODUCT_PACKAGES_DEBUG += strace' "$device" || fail "strace not in debug packages"
# user-build images leave adbd off; the launcher's adb fallback starts it first.
start_line="$(grep -n "setprop sys.usb.config adb" "$lib" | head -1 | cut -d: -f1)"
[[ -n "$start_line" && "$start_line" -lt "$kill_line" ]] || fail "adb fallback does not start adbd before connecting"
# Both variants are accepted by the image build entry points.
for script in image-14/scripts/build-images-x86_64.sh image-14/do_build_x86_64.sh; do
    grep -q 'aosp_lepton_x86_64-ap2a-user"\|aosp_lepton_x86_64-ap2a-user'"'"'' "$repo/$script" || fail "$script refuses the user variant"
done
echo 'PASS: adbd accepts only the launch-time keys; the launcher presents its own; image security props follow the variant'
