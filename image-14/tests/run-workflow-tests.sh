#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Synthetic workflow tests; no Android build/boot or network.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
exec python3 -B "$repo/tests/run-workflow-tests.py" "$@"
