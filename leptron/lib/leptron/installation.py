# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Leptron's view of its own installation and of the `leptron` command.

Read-only: nothing here changes a file.
"""
import json
import os
from pathlib import Path

import leptron
from leptron import paths

RECORD = "INSTALL-RECORD.json"
# A Lepton Runtime's root holds its runtime interface; its monolithic management
# command lives inside it until Leptron replaces it.
TOOL_MARKERS = ("lepton-runtime", "toolmanifest.vdf")


def _real(path):
    return Path(os.path.realpath(str(path)))


def read_record(program):
    try:
        with open(str(Path(program) / RECORD), encoding="utf-8") as handle:
            record = json.load(handle)
        return record if isinstance(record, dict) else None
    except (OSError, ValueError):
        return None


def program_state(program=None):
    """Whether this program runs from an installation or a source tree."""
    program = _real(program or leptron.PROGRAM)
    versions = _real(paths.versions_dir())
    record = read_record(program)
    installed = program.parent == versions and record is not None
    current = paths.current_link()
    active = os.path.islink(str(current)) and _real(current) == program
    return {
        "program": str(program),
        "mode": "installed" if installed else "source",
        "active": bool(installed and active),
        "record": record,
    }


def tool_root_of(path):
    """The Lepton Runtime folder that contains PATH, if any. The interface entry
    marks a Runtime's root; older Runtimes are recognised by their manifest."""
    candidates = [Path(path)] + list(Path(path).parents)
    for marker in TOOL_MARKERS:
        for parent in candidates:
            if (parent / marker).is_file():
                return parent
    return None


def within(path, folder):
    try:
        _real(path).relative_to(_real(folder))
        return True
    except ValueError:
        return False


def command_state(path=None):
    """What ~/.local/bin/leptron is.

    state: absent; leptron (this Leptron's own link); lepton-runtime (a link
    into a Lepton Runtime, the monolithic command); dangling (a link to nothing);
    other-link; other-file.
    """
    path = Path(path or paths.command_path())
    result = {"path": str(path), "on_path": str(path.parent) in os.environ.get("PATH", "").split(os.pathsep)}
    if not os.path.lexists(str(path)):
        result["state"] = "absent"
        return result
    if not os.path.islink(str(path)):
        result["state"] = "other-file"
        return result
    target = os.readlink(str(path))
    result["target"] = target
    absolute = Path(target) if os.path.isabs(target) else path.parent / target
    if within(absolute, paths.data_dir()):
        result["state"] = "leptron" if os.path.exists(str(absolute)) else "dangling"
        return result
    if not os.path.exists(str(absolute)):
        result["state"] = "dangling"
        return result
    tool = tool_root_of(_real(absolute))
    if tool is not None:
        result["state"] = "lepton-runtime"
        result["tool"] = str(tool)
    else:
        result["state"] = "other-link"
    return result
