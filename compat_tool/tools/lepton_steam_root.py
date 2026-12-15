#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Steam's folder, as the tool's own registration and host check find it.

Only native Steam is supported: ~/.steam/root and ~/.local/share/Steam must
agree; a folder owned by another user, writable by everyone, or reached by a
link out of the home that does not look like Steam is refused, with the
reason. LEPTON_STEAM_ROOT replaces both candidates.

This is the tool's copy of the rule (Leptron and lepton-manage-installs have
their own); tests run the same cases against every copy so they cannot
drift. Reads only. Run directly, it prints the folder or the reason (exit 1).
"""
import json
import os
from pathlib import Path
import re
import stat
import sys

REGISTRATION = "compatibilitytool.vdf"
STEAM_MARKERS = ("steam.sh", "ubuntu12_32", "steamapps", "userdata", "config/config.vdf",
                 "compatibilitytools.d")


class SteamError(ValueError):
    """No usable, unambiguous Steam folder."""


def candidates(home):
    """(label, path), most authoritative first."""
    override = os.environ.get("LEPTON_STEAM_ROOT")
    if override:
        return [("LEPTON_STEAM_ROOT", Path(override).expanduser())]
    return [("~/.steam/root", Path(home) / ".steam/root"), ("~/.local/share/Steam", Path(home) / ".local/share/Steam")]


def looks_like_steam(path):
    return any((path / marker).exists() for marker in STEAM_MARKERS)


def inside(path, parent):
    return path == parent or parent in path.parents


def untrusted(resolved, via_link, home):
    """Why this resolved folder must not be used (None if it may)."""
    try:
        info = resolved.stat()
    except OSError as exc:
        return "cannot be read (%s)" % exc.strerror
    if not stat.S_ISDIR(info.st_mode):
        return "is not a directory"
    if info.st_uid != os.getuid():
        return "is owned by another user"
    if info.st_mode & stat.S_IWOTH:
        return "is writable by every user"
    if via_link and not inside(resolved, Path(home).resolve()) and not looks_like_steam(resolved):
        return "is a link to a directory outside your home that does not look like Steam"
    return None


def steam_root(home=None, required=True):
    """The resolved native Steam folder. Raises SteamError when Steam is
    missing (only if REQUIRED; otherwise None), Flatpak-only, untrusted, or
    when ~/.steam/root and ~/.local/share/Steam are two installations."""
    home = Path(home) if home is not None else Path(os.environ.get("HOME") or Path.home())
    found, problems = {}, []
    for label, path in candidates(home):
        if not path.exists():
            if path.is_symlink():
                problems.append("%s is a broken link (to %s)" % (label, os.readlink(path)))
            elif label == "LEPTON_STEAM_ROOT":
                problems.append("LEPTON_STEAM_ROOT=%s does not exist" % path)
            continue
        resolved = path.resolve(strict=True)
        reason = untrusted(resolved, resolved != path.absolute(), home)
        if reason:
            raise SteamError("Refusing the Steam directory %s -> %s: it %s. Fix it, or set "
                             "LEPTON_STEAM_ROOT to your Steam directory." % (label, resolved, reason))
        found.setdefault(resolved, []).append(label)
    if len(found) > 1:
        lines = ["  %s -> %s" % (" and ".join(labels), path) for path, labels in found.items()]
        raise SteamError("Two different Steam directories were found:\n" + "\n".join(lines) +
                         "\nLepton does not guess which one Steam uses. Remove the unused one, or set "
                         "LEPTON_STEAM_ROOT to the directory Steam uses (usually the ~/.steam/root target).")
    if found:
        return next(iter(found))
    if (home / ".var/app/com.valvesoftware.Steam").is_dir():
        raise SteamError("Only Flatpak Steam was found. Lepton needs the native Steam package "
                         "(Flatpak Steam is not supported).")
    if not required:
        return None
    raise SteamError("Steam not found (no ~/.steam/root or ~/.local/share/Steam): install the native "
                     "Steam package and start it once." + ("" if not problems else " " + "; ".join(problems)))


def compat_tools_dir(root, home=None, create=False):
    """<steam>/compatibilitytools.d, resolved. Created only on request, and only
    inside an existing Steam folder (never a made-up Steam installation)."""
    home = Path(home) if home is not None else Path(os.environ.get("HOME") or Path.home())
    path = Path(root) / "compatibilitytools.d"
    if path.exists():
        resolved = path.resolve(strict=True)
        reason = untrusted(resolved, resolved != path, home)
        if reason:
            raise SteamError("Refusing %s -> %s: it %s." % (path, resolved, reason))
        return resolved
    if path.is_symlink():
        raise SteamError("%s is a broken link" % path)
    if create:
        path.mkdir(mode=0o755)
    return path


def text_vdf(text):
    """Nested dictionaries from text VDF; duplicate keys are refused."""
    token = re.compile(r'\s+|//[^\n]*|"(?:[^"\\]|\\.)*"|[{}]|[^\s{}"]+')
    tokens, end = [], 0
    for match in token.finditer(text):
        if match.start() != end:
            raise ValueError("Malformed text VDF")
        end = match.end()
        value = match.group()
        if value.isspace() or value.startswith("//"):
            continue
        if value.startswith('"'):
            value = re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t", "r": "\r"}.get(m[1], m[1]), value[1:-1])
        tokens.append((value, match.group() in ("{", "}")))
    if end != len(text):
        raise ValueError("Malformed text VDF string")
    index = 0

    def node(nested=False):
        nonlocal index
        data, keys = {}, set()
        while index < len(tokens):
            key, brace = tokens[index]
            index += 1
            if brace:
                if key == "}" and nested:
                    return data
                raise ValueError("Unexpected VDF brace")
            if key.casefold() in keys or index >= len(tokens):
                raise ValueError("Duplicate key or missing value in text VDF: " + key)
            keys.add(key.casefold())
            value, brace = tokens[index]
            index += 1
            if brace:
                if value != "{":
                    raise ValueError("Missing VDF value")
                value = node(True)
            data[key] = value
        if nested:
            raise ValueError("Unterminated text VDF object")
        return data
    return node()


def vdf_tool_id(text):
    """The one tool ID a compatibilitytool.vdf (or external .vdf) declares."""
    try:
        data = {k.casefold(): v for k, v in text_vdf(text).items()}["compatibilitytools"]
        tools = {k.casefold(): v for k, v in data.items()}["compat_tools"]
        return next(iter(tools)) if isinstance(tools, dict) and len(tools) == 1 else None
    except (ValueError, KeyError, AttributeError):
        return None


def main(argv):
    as_json = "--json" in argv
    try:
        root = steam_root(required=True)
    except SteamError as exc:
        if as_json:
            print(json.dumps({"status": "unavailable", "problem": str(exc)}))
        else:
            print("ERROR: " + str(exc), file=sys.stderr)
        return 1
    print(json.dumps({"status": "ok", "root": str(root)}) if as_json else root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
