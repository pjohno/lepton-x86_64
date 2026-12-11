#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Finding A: every image build must stamp all partitions with its own build
# number, or Android never processes an update between two builds. The
# build step removes the partitions' build.prop before `m` (their rules do
# not depend on the build number) and warns when system and vendor differ.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
fail() { echo "FAIL: $*" >&2; exit 1; }
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
script="$repo/image-14/scripts/build-images-x86_64.sh"
block="$(awk '/^# Every image build stamps all partitions/ {on=1} on {print} on && /Partition build number: / {seen=1} seen && /^fi$/ {exit}' "$script")"
[[ -n "$block" ]] || fail "partition stamping block not found"
[[ "$(grep -n '^# Every image build stamps all partitions' "$script" | cut -d: -f1)" -lt \
   "$(grep -n '^m -j"$LEPTON_BUILD_JOBS" systemimage vendorimage' "$script" | cut -d: -f1)" ]] ||
    fail "the props are not removed before the image build"

run() {   # NUMBER_SYSTEM NUMBER_VENDOR -> output of the block
    local out="$work/out"
    rm -rf "$out"; mkdir -p "$out/system" "$out/vendor" "$out/odm/etc"
    echo 'ro.system.build.version.incremental=eng.lepton.old' > "$out/system/build.prop"
    echo 'ro.vendor.build.version.incremental=eng.lepton.old' > "$out/vendor/build.prop"
    echo 'old' > "$out/odm/etc/build.prop"
    (
        LEPTON_VERIFY_LOCAL_HWC=false LEPTON_BUILD_JOBS=1
        get_build_var() { [[ "$1" == PRODUCT_OUT ]] && echo "$out"; }
        m() {
            # The removed files are what ninja regenerates with the new number.
            [[ ! -e "$out/system/build.prop" && ! -e "$out/vendor/build.prop" && ! -e "$out/odm/etc/build.prop" ]] ||
                { echo 'stale props left'; return 1; }
            echo "ro.system.build.version.incremental=$SYSTEM" > "$out/system/build.prop"
            echo "ro.vendor.build.version.incremental=$VENDOR" > "$out/vendor/build.prop"
        }
        SYSTEM="$1" VENDOR="$2"
        eval "$block"
    )
}
output="$(run eng.lepton.20261211.120000 eng.lepton.20261211.120000)"
[[ "$output" == *'[INFO] Partition build number: eng.lepton.20261211.120000'* ]] || fail "consistent numbers: $output"
[[ "$output" != *'stale props left'* ]] || fail "props not removed"
output="$(run eng.lepton.20261211.120000 eng.lepton.20261209.205300)"
[[ "$output" == *'[WARN] Partition build numbers differ'* ]] || fail "inconsistent numbers not reported: $output"
echo 'PASS: every image build regenerates all partition build.prop files with its build number; a mismatch is reported'
