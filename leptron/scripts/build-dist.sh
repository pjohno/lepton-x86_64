#!/bin/sh
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
# Build dist/leptron-VERSION.tar.gz, .sha256 and .install.sh (see build-dist.py).
exec python3 -I -B "$(dirname -- "$0")/build-dist.py" "$@"
