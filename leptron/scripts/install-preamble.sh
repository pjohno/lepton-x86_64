#!/bin/sh
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
# Leptron __LEPTRON_VERSION__ installer. Run: sh leptron-__LEPTRON_VERSION__.install.sh --help
# The installer itself is the Python program after the marker line below.
for py in python3 python3.14 python3.13 python3.12 python3.11 python3.10 python3.9; do
    if command -v "$py" >/dev/null 2>&1 &&
        "$py" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
        exec "$py" -I -B -c "$(sed -n '/^#__LEPTRON_INSTALLER__$/,$p' "$0")" "$0" "$@"
    fi
done
echo "leptron installer: Python 3.9 or newer is needed (python3 was not found, or is older)." >&2
exit 1
#__LEPTRON_INSTALLER__
