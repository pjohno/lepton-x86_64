# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Leptron: the Android application manager for Lepton runtimes."""
from pathlib import Path

# The program folder: a source tree's leptron/ or an installed versions/VERSION.
PROGRAM = Path(__file__).resolve().parents[2]

# Major versions of the lepton-runtime interface this Leptron understands.
INTERFACE_MAJORS = (1,)


def _version():
    try:
        return (PROGRAM / "VERSION").read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"


__version__ = _version()
