#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
for script in "$repo/image-14/do_build_x86_64.sh" \
              "$repo/image-14/scripts/"*.sh \
              "$repo/image-14/scripts/internal/"*.sh \
              "$repo/image-14/scripts/lib/"*.sh \
              "$repo/tests/runtime/"*.sh; do
    bash -n "$script"
done
if [[ -n "$(find "$repo" -maxdepth 1 -type f -name '*.sh' -print -quit)" ]]; then
    echo 'FAIL: standalone shell script found at repository root' >&2
    exit 1
fi
