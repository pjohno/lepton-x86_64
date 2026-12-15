# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""`leptron status`: Leptron's own state. Reads only; creates nothing."""
import os

import leptron
from leptron import installation, paths

RUNTIMES_MESSAGE = ("Finding Lepton Runtimes is not part of this development build. "
                    "Use 'leptron runtime info PATH' for a Lepton Runtime you name.")

COMMAND_TEXT = {
    "absent": "not installed",
    "leptron": "this Leptron",
    "lepton-runtime": "a Lepton Runtime's own leptron command (left as it is)",
    "dangling": "a broken link (left as it is)",
    "other-link": "another program (left as it is)",
    "other-file": "another program (left as it is)",
}


def collect():
    program = installation.program_state()
    return {
        "status": "ok",
        "version": leptron.__version__,
        "program": program,
        "folders": [{"role": role, "path": str(path), "exists": os.path.isdir(str(path))}
                    for role, path in paths.folders()],
        "command": installation.command_state(),
        "runtimes": {"discovery": "not-available", "message": RUNTIMES_MESSAGE},
    }


def text(result):
    program = result["program"]
    command = result["command"]
    where = "installed" if program["mode"] == "installed" else "source tree"
    if program["mode"] == "installed" and not program["active"]:
        where += ", not the current version"
    lines = [
        "Leptron {}".format(result["version"]),
        "  Program:  {} ({})".format(program["program"], where),
        "  Command:  {}: {}".format(command["path"], COMMAND_TEXT.get(command["state"], command["state"])),
    ]
    if command["state"] in ("leptron",) and not command["on_path"]:
        lines.append("            (its folder is not on PATH)")
    lines.append("  Folders:")
    for folder in result["folders"]:
        lines.append("    {:<8}  {}{}".format(folder["role"], folder["path"],
                                              "" if folder["exists"] else "  (not created yet)"))
    lines.append("  Runtimes: " + result["runtimes"]["message"])
    return "\n".join(lines)
