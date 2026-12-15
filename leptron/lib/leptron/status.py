# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""`leptron status`: Leptron's own state and the Lepton Runtimes it finds.

Reads only and creates nothing: Runtimes are described from Leptron's cache,
never run (`leptron runtime list` reads them)."""
import os

import leptron
from leptron import discovery, installation, paths, settings

STEAM_TEXT = {
    "found": "{root}",
    "absent": "not found",
    "flatpak": "only Flatpak Steam, which Lepton Runtimes do not support",
    "refused": "not used: {problem}",
}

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
        "runtimes": runtimes(),
    }


def runtimes():
    found = discovery.discover(run=False)
    counts = {state: sum(1 for e in found["runtimes"] if e["state"] == state) for state in discovery.STATES}
    attention = [{"reason": e["reason"], "path": e["path"], "message": e["message"]}
                 for e in found["runtimes"] if e["state"] == "attention"]
    attention += [{"reason": "older-location", "path": e["path"],
                   "message": "{} is in an older location. It works; new Lepton Runtimes go to the standard "
                              "place.".format(e["version"] or e["tool_id"])}
                  for e in found["runtimes"] if e["place"] == "external" and e["state"] in ("ready", "unread")]
    attention += found["notes"]
    try:
        new_apps, problem = settings.new_apps_runtime(), None
    except settings.SettingsError as exc:
        new_apps, problem = None, str(exc)
    if problem:
        attention.append({"reason": "settings", "path": str(paths.config_file()), "message": problem})
    return {"steam": found["steam"], "counts": counts, "runtimes": found["runtimes"], "attention": attention,
            "new_apps_runtime": new_apps}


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
    found = result["runtimes"]
    steam = found["steam"]
    lines.append("  Steam:    " + STEAM_TEXT[steam["state"]].format(**steam))
    counts = found["counts"]
    usable = counts["ready"] + counts["unread"]
    text = "{} Lepton Runtime{}".format(usable, "" if usable == 1 else "s")
    extra = []
    if counts["unread"]:
        extra.append("{} not read yet: run 'leptron runtime list'".format(counts["unread"]))
    if counts["older"]:
        extra.append("{} older, without the management interface".format(counts["older"]))
    lines.append("  Runtimes: " + text + (" ({})".format("; ".join(extra)) if extra else ""))
    chosen = found.get("new_apps_runtime")
    lines.append("  New apps: " + ("Lepton Runtime {}".format(str(chosen.get("version")).lstrip("v"))
                                   if chosen else "ask which Lepton Runtime each time"))
    if found["attention"]:
        lines.append("  Attention:")
        for item in found["attention"]:
            lines.append("    - " + item["message"])
    return "\n".join(lines)
