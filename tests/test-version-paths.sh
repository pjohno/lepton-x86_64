#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# The compat tool and rootfs versions are read from files beside the tool, so
# they must be found when the tool's path contains spaces or glob characters
# (a Steam library or home folder named "SD Card", for example).
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
for fn in lepton_version lepton_rootfs_version; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/utils.sh")"
done
cd "$work"
for name in 'Lepton Tool' 'two  spaces' 'glob [x] *'; do
    tool="$work/$name/compat_tool"
    mkdir -p -- "$tool/liblepton" "$tool/images"
    printf 'v9.9.9-tool\n' > "$tool/version.txt"
    printf 'v9.9.9-rootfs\n' > "$tool/images/version.txt"
    LEPTON_DIR="$tool/liblepton"
    [[ "$(lepton_version)" == v9.9.9-tool ]] || fail "tool version not found under '$name'"
    [[ "$(lepton_rootfs_version)" == v9.9.9-rootfs ]] || fail "rootfs version not found under '$name'"
    # A missing version file still gives the placeholder, nothing from elsewhere.
    rm -- "$tool/images/version.txt"
    [[ "$(lepton_rootfs_version)" == '<unknown version>' ]] || fail "missing rootfs version under '$name'"
done
# Word splitting must not read a file named after the first path word.
mkdir -p "$work/split"; printf 'WRONG\n' > "$work/split/decoy"
tool="$work/split/decoy dir/compat_tool"
mkdir -p -- "$tool/liblepton" "$tool/images"; printf 'v1-rootfs\n' > "$tool/images/version.txt"
LEPTON_DIR="$tool/liblepton"
[[ "$(lepton_rootfs_version)" == v1-rootfs ]] || fail 'rootfs version read through a split path'
echo 'PASS: tool and rootfs versions are read from paths with spaces and glob characters'
