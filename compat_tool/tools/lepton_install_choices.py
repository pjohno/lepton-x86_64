# SPDX-License-Identifier: MIT
"""What the bundle installer asks and reports after installing a Lepton
compatibility tool: the Leptron dispatcher and the closing summary. (A game's
tool is chosen when the game is installed; there is no default tool.)

The dispatcher is lepton_dispatch's; installs come from lepton-manage-installs.
Run by the installer with this file's folder (the new install) on sys.path.
"""
import argparse
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lepton_steam  # noqa: E402


def manager():
    return lepton_steam.manage_module()


def installs():
    return [e for e in manager().discover(read_only=True) if e.get("kind") == "install"]


def dispatcher_state():
    """absent | current V | older V | newer V | unavailable"""
    import lepton_dispatch
    try:
        tools_dir = manager().compat_tools_dir()
    except (SystemExit, ValueError, OSError):
        return "unavailable"
    folder, version = lepton_dispatch.installed(tools_dir)
    if folder is None:
        return "absent"
    version = int(version or 0)
    if version < lepton_dispatch.VERSION:
        return f"older {version}"
    return f"{'current' if version == lepton_dispatch.VERSION else 'newer'} {version}"


def build_type(directory):
    for name in ("system/build.prop", "vendor/build.prop"):
        try:
            for line in (Path(directory) / "compat_tool/images/rootfs" / name).read_text(errors="replace").splitlines():
                if line.startswith("ro.build.type="):
                    return line.split("=", 1)[1].strip()
        except OSError:
            continue
    return "unknown"


def summary(tool_id, registration, steam, steam_running, dispatcher_note):
    entry = next((e for e in installs() if e["id"] == tool_id), None)
    if entry is None:
        return f"Lepton compatibility tool {tool_id}: installed, but it is not listed as valid (see leptron tools list)."
    m = manager()
    caps = entry.get("capabilities", {})
    kind = build_type(entry["dir"])
    build = kind + (" (debuggable development build)" if kind in ("userdebug", "eng") else "")
    extras = [name for key, name in (("gapps", "Google Play services"), ("widevine", "Widevine DRM")) if caps.get(key)]
    if steam != "yes":
        steam_text = "not registered (Steam is not available; install again with --replace once it is)"
    else:
        steam_text = f"registered as {tool_id} ({registration})"
        steam_text += ("; restart Steam to see it (Steam menu > Exit, then start Steam again)"
                       if steam_running == "yes" else "; Steam lists it when it next starts")
    lines = [
        "",
        "Installed Lepton compatibility tool",
        f"  Tool ID:          {tool_id}",
        f"  Version:          {entry.get('bundle') or entry.get('version') or 'unknown'} ({entry['name']})",
        f"  Directory:        {entry['dir']}",
        f"  Android build:    {build}; {entry.get('variant', 'unknown')} image",
        f"  ARM64 translator: {m.translation_text(entry)}",
        f"  Optional parts:   {', '.join(extras) if extras else 'none'}",
        f"  Steam:            {steam_text}",
    ]
    if dispatcher_note:
        lines.append(f"  Leptron dispatcher: {dispatcher_note}")
    lines += ["", "Install and run applications:",
              "  leptron install GAME.apk       (choose its Lepton compatibility tool; in a terminal it",
              "                                 then offers shortcuts and a launch)",
              "  leptron run PACKAGE"]
    if steam == "yes":
        lines.append("  leptron add-to-steam PACKAGE   (with Steam exited)")
    lines.append("  leptron --help")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("dispatcher-state")
    show = commands.add_parser("summary")
    show.add_argument("tool_id")
    show.add_argument("--registration", default="")
    show.add_argument("--steam", choices=("yes", "no"), default="no")
    show.add_argument("--steam-running", choices=("yes", "no"), default="no")
    show.add_argument("--dispatcher", default="")
    args = parser.parse_args(argv)
    if args.command == "dispatcher-state":
        print(dispatcher_state())
    else:
        print(summary(args.tool_id, args.registration, args.steam, args.steam_running, args.dispatcher))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as error:
        print(f"lepton_install_choices: {error}", file=sys.stderr)
        sys.exit(1)
