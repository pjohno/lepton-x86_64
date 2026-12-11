# SPDX-License-Identifier: MIT
"""Leptron: one Steam compatibility tool that runs each game on its own runtime.

Steam keeps a compatibility tool per game. With versioned Lepton tools, that
choice also decides which Android runtime mounts the game's data, so
replacing or updating a tool can strand a profile. The Leptron tool
(compatibility tool ID lepton_leptron) is installed once and does not
change: at each launch it

  1. chooses the game's profile. For an Android Library game that is the
     library's profile (<library>/compatdata/<package>), shared with the
     desktop menu and leptron run. A Steam profile that already holds data
     is kept and used while the library has none; when both hold data,
     nothing is chosen and the player is told how to decide.
  2. chooses the runtime from the profile: the installed tool whose image
     matches the profile's pin (profile.json) or, for an older profile, its
     legacy fingerprint. A profile with no data yet uses the game's assigned
     tool, then the default management tool (the newest base tool).
  3. replaces itself with that tool's normal entry point.

The dispatcher folder holds a copy of this module and of the runtime
identity code, so removing or replacing any versioned tool never breaks it.
"""
import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lepton_runtime as runtime  # noqa: E402

TOOL_ID = "lepton_leptron"
DISPLAY_NAME = "Leptron (each game's own Android runtime)"
FOLDER = "Leptron"
VERSION = 1
LAUNCH_VERBS = ("waitforexitandrun", "run")
MODULES = ("lepton_dispatch.py", "lepton_runtime.py", "lepton_bundle_lib.py")
ENTRY = '''#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Steam entry point of the Leptron dispatcher (see lib/lepton_dispatch.py).
exec python3 -E "$(dirname -- "$(realpath -e -- "${BASH_SOURCE[0]}")")/lib/lepton_dispatch.py" entry "$@"
'''
MANIFEST = '''"manifest"
{
	"commandline" "/lepton-x86_64-entry %verb%"
	"version" "2"
	"use_tool_subprocess_reaper" "1"
	"compatmanager_layer_name" "lepton"
}
'''


class Refused(Exception):
    pass


def config_home():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "lepton-x86_64"


def read_json(path):
    with contextlib.suppress(OSError, ValueError):
        if path.is_file() and not path.is_symlink():
            data = json.loads(path.read_text())
            if isinstance(data, dict):
                return data
    return None


def configured_library():
    """(root, connected) of the configured Android Library, or (None, False)."""
    settings = read_json(config_home() / "android-library.json")
    if not settings or not isinstance(settings.get("path"), str):
        return None, False
    root = Path(settings["path"])
    marker = read_json(root / ".lepton-library.json")
    return root, bool(marker) and marker.get("id") == settings.get("id")


def library_root():
    """The configured Android Library, if it is connected."""
    root, connected = configured_library()
    return root if connected else None


def library_package(target, root):
    """PACKAGE when TARGET is ROOT/PACKAGE/<file> (a library game's launch file)."""
    if not target or root is None:
        return None
    for path in (Path(os.path.abspath(target)), Path(os.path.realpath(target))):
        if path.parent.parent == root or path.parent.parent == Path(os.path.realpath(root)):
            return path.parent.name
    return None


def has_data(profile):
    baked = Path(profile) / "baked"
    return baked.is_dir() and not baked.is_symlink()


def settled(root, package, profile):
    """The decision leptron profiles import recorded about PROFILE (imported
    into the library's profile, or set aside), or None."""
    config = read_json(root / package / "config.json") or {}
    sources = config.get("profile_sources")
    decision = sources.get(os.path.realpath(profile)) if isinstance(sources, dict) else None
    return decision if isinstance(decision, dict) and decision.get("status") in ("imported", "set-aside") else None


def choose_profile(steam_profile, package, root):
    """(profile, standalone, note). Raises Refused when the game has data in
    two profiles: that choice belongs to the player."""
    if package is None:
        return steam_profile, False, None
    library_profile = root / "compatdata" / package
    if steam_profile and os.path.realpath(steam_profile) == os.path.realpath(library_profile):
        return library_profile, True, None
    steam_data = bool(steam_profile) and has_data(steam_profile)
    if has_data(library_profile):
        decided = steam_data and settled(root, package, steam_profile)
        if decided:
            return library_profile, True, (
                f"Using the Android Library's profile; this game's Steam profile {steam_profile} was "
                f"{'imported into it' if decided['status'] == 'imported' else 'set aside'} on "
                f"{str(decided.get('time', ''))[:10]} and is kept unchanged (leptron profiles remove deletes it).")
        if steam_data:
            raise Refused(
                f"{package} has Android data in two profiles: Steam's ({steam_profile}) and the Android "
                f"Library's ({library_profile}). Leptron will not choose between them. Compare them with "
                f"leptron profiles list, then keep one with leptron profiles import {package} --from steam "
                "or --keep library. Nothing was changed.")
        return library_profile, True, None
    if steam_data:
        return steam_profile, False, (
            f"Using this game's existing Steam profile {steam_profile}; the Android Library has none. "
            f"leptron profiles import {package} --from steam moves it into the library.")
    return library_profile, True, None


def tool_by_id(tool_id):
    if not tool_id:
        return None
    for root in runtime.installed_tool_roots():
        meta = runtime.tool_metadata(root / "compat_tool")
        if tool_id in (meta["tool_id"], root.name):
            return root
    return None


def preferred_tools(package, root):
    """Install folders a new profile may use, best first: the game's assigned
    tool, then the default management tool (the newest base tool), which a
    Steam launch of a game without a tool falls back to; there is no
    separate default tool."""
    found = []
    if package and root is not None:
        assigned = (read_json(root / package / "config.json") or {}).get("standalone_tool")
        if isinstance(assigned, dict):
            found.append(tool_by_id(assigned.get("tool_id")))
    with contextlib.suppress(OSError):
        for line in (config_home() / "default.env").read_text().splitlines():
            key, _, value = line.partition("=")
            if key == "LEPTON_X86_TOOL_ID":
                found.append(tool_by_id(value.strip().strip('"')))
            elif key == "LEPTON_X86_INSTALL_DIR":
                path = Path(value.strip().strip('"').replace("\\ ", " "))
                if (path / "compat_tool/lepton-x86_64-entry").is_file():
                    found.append(path)
    result = []
    for path in found:
        if path is not None and str(path) not in result:
            result.append(str(path))
    return result


def choose_runtime(profile, preferred, log=None):
    """(install folder, how it was chosen). Raises Refused with the player's
    message when no installed tool can run the profile's data."""
    result = runtime.profile_runtime(profile, preferred, log=log)
    if result["status"] == "found":
        return Path(result["tool"]), "profile"
    if result["status"] != "new":
        raise Refused(result["message"])
    for path in preferred:
        if (Path(path) / "compat_tool/lepton-x86_64-entry").is_file():
            return Path(path), "default"
    raise Refused("No Lepton tool can start this game: none is assigned to it or installed. Install one, "
                  "or assign one with: leptron config PACKAGE tool set TOOL_ID. Nothing was changed.")


def resolve(argv, environ):
    """Everything the entry point decides, without side effects."""
    verb = argv[0] if argv else ""
    target = argv[-1] if verb in LAUNCH_VERBS and len(argv) > 1 else None
    steam_profile = environ.get("STEAM_COMPAT_DATA_PATH") or None
    root, connected = configured_library()
    package = library_package(target, root)
    if package and not connected:
        raise Refused(f"This game is in the Android Library at {root}, which is not available (is its drive or "
                      "card connected?). Reconnect it and start the game again. Nothing was changed.")
    profile, standalone, note = choose_profile(steam_profile, package, root)
    preferred = preferred_tools(package, root)
    tool, source = choose_runtime(profile, preferred) if profile else (
        (Path(preferred[0]), "default") if preferred else (None, None))
    if tool is None:
        raise Refused("No Lepton tool is installed or selected. Nothing was changed.")
    return dict(verb=verb, package=package, profile=str(profile) if profile else None, standalone=standalone,
                note=note, tool=str(tool), source=source)


def default_acl(path):
    if not shutil.which("getfacl"):
        return False
    result = subprocess.run(["getfacl", "-p", "--", str(path)], capture_output=True, text=True, check=False)
    return any(line.startswith("default:") for line in result.stdout.splitlines())


def make_private_dir(path, check_acl=True):
    """As lepton-play: a new folder is mode 0700 and drops an inherited ACL
    (Android's overlays cannot use files carrying POSIX ACLs); an existing
    one must be a real folder of the user's, without a default ACL."""
    path = Path(path)
    if not os.path.lexists(path):
        if not path.parent.is_dir():
            make_private_dir(path.parent, check_acl=False)
        os.mkdir(path, 0o700)
        if shutil.which("getfacl"):
            listing = subprocess.run(["getfacl", "-p", "--", str(path)], capture_output=True, text=True,
                                     check=False).stdout
            if re.search(r"(?m)^(default:|user:[^:]+:|group:[^:]+:)", listing):
                if not shutil.which("setfacl"):
                    raise Refused(f"{path} inherited an ACL and setfacl is missing (package acl)")
                subprocess.run(["setfacl", "-b", "-k", "--", str(path)], check=True)
    if path.is_symlink() or not path.is_dir() or path.stat().st_uid != os.getuid():
        raise Refused(f"Not a folder you own: {path}. Nothing was changed.")
    if check_acl and default_acl(path):
        raise Refused(f"{path} has a default ACL, which Android cannot use. Remove only that folder's default "
                      f"ACL (setfacl -k '{path}'). Nothing was changed.")


def tell_player(message):
    print(f"ERROR: {message}", file=sys.stderr)
    if shutil.which("zenity") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["zenity", "--error", "--title=Leptron", "--no-markup", "--width=480",
                            f"--text={message}"], timeout=120, stderr=subprocess.DEVNULL, check=False)


def entry(argv):
    try:
        decision = resolve(argv, os.environ)
    except Refused as exc:
        if argv and argv[0] in LAUNCH_VERBS:
            tell_player(str(exc))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    environment = dict(os.environ)
    if decision["profile"] and decision["verb"] in LAUNCH_VERBS and decision["standalone"]:
        try:
            make_private_dir(Path(decision["profile"]).parent, check_acl=False)
            make_private_dir(decision["profile"])
        except (Refused, OSError, subprocess.CalledProcessError) as exc:
            tell_player(str(exc))
            return 1
        environment["STEAM_COMPAT_DATA_PATH"] = decision["profile"]
        environment["LEPTON_STANDALONE_PROFILE"] = "1"
    if decision["note"]:
        print(f"Leptron: {decision['note']}", file=sys.stderr)
    print(f"Leptron: {decision['package'] or 'this game'} runs on {decision['tool']} "
          f"(chosen by {decision['source']}); profile {decision['profile']}", file=sys.stderr)
    environment["LEPTON_DISPATCHER"] = str(HERE.parent)
    program = Path(decision["tool"]) / "compat_tool/lepton-x86_64-entry"
    os.execve(program, [str(program), *argv], environment)
    return 1  # not reached


# ---------------------------------------------------------------- installation

def installed(tools_dir):
    """(folder, version) of the dispatcher in TOOLS_DIR, or (None, None)."""
    folder = Path(tools_dir) / FOLDER
    info = read_json(folder / "dispatcher.json")
    if info and info.get("tool_id") == TOOL_ID:
        return folder, info.get("version")
    return None, None


def registration():
    return ('"compatibilitytools"\n{\n  "compat_tools"\n  {\n    ' + json.dumps(TOOL_ID) + '\n    {\n'
            '      "install_path" "."\n'
            '      "display_name" ' + json.dumps(DISPLAY_NAME) + '\n'
            '      "from_oslist" "android"\n      "to_oslist" "linux"\n    }\n  }\n}\n')


def install(tools_dir, source=HERE, dry_run=False):
    """Install or refresh the dispatcher in TOOLS_DIR (Steam's
    compatibilitytools.d). Writes a complete copy beside the old one, then
    swaps it in, so a launch never sees half a dispatcher."""
    tools_dir = Path(tools_dir)
    folder = tools_dir / FOLDER
    if os.path.lexists(folder) and installed(tools_dir)[0] is None:
        raise ValueError(f"{folder} exists and is not the Leptron dispatcher; nothing was changed")
    for module in MODULES:
        if not (Path(source) / module).is_file():
            raise ValueError(f"{module} is missing from {source}; nothing was changed")
    if dry_run:
        return folder
    stage = Path(tempfile.mkdtemp(prefix=".leptron-dispatch-", dir=tools_dir))
    try:
        (stage / "lib").mkdir()
        for module in MODULES:
            shutil.copy2(Path(source) / module, stage / "lib" / module)
        for name, text, mode in (("lepton-x86_64-entry", ENTRY, 0o755), ("toolmanifest.vdf", MANIFEST, 0o644),
                                 ("compatibilitytool.vdf", registration(), 0o644)):
            (stage / name).write_text(text)
            os.chmod(stage / name, mode)
        runtime.atomic_json(stage / "dispatcher.json", dict(schema=1, tool_id=TOOL_ID, version=VERSION,
                                                            source=str(Path(source).resolve()),
                                                            installed=runtime.now()))
        os.chmod(stage, 0o755)
        if os.path.lexists(folder):
            old = tools_dir / f".{FOLDER}.old"
            if os.path.lexists(old):
                shutil.rmtree(old)
            os.rename(folder, old)
            os.rename(stage, folder)
            shutil.rmtree(old)
        else:
            os.rename(stage, folder)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return folder


def remove(tools_dir, dry_run=False):
    folder, _ = installed(tools_dir)
    if folder is None:
        return None
    if not dry_run:
        shutil.rmtree(folder)
    return folder


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["entry"]:
        return entry(argv[1:])
    parser = argparse.ArgumentParser(prog="lepton_dispatch.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("resolve", help="show what a launch would choose (STEAM_COMPAT_DATA_PATH from the environment)")
    p.add_argument("args", nargs=argparse.REMAINDER)
    for name in ("install", "remove"):
        p = sub.add_parser(name)
        p.add_argument("tools_dir")
        p.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "resolve":
            print(json.dumps(resolve(args.args, os.environ), indent=2, sort_keys=True))
        elif args.command == "install":
            print(install(args.tools_dir, dry_run=args.dry_run))
        elif args.command == "remove":
            print(remove(args.tools_dir, dry_run=args.dry_run) or "not installed")
    except (Refused, ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
