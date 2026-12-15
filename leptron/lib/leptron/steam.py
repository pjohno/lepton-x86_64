# SPDX-License-Identifier: MIT
# Copyright (c) 2026, Valve Corporation
# Copyright (c) 2026 The Leptron contributors
# Valve's licence notice: LICENSES/Valve-MIT.txt
"""Steam's folder and Steam's compatibility tool registrations, read only.

Derived from Lepton's Steam folder resolution, registration reading and
text VDF parser; PROVENANCE.md names the source files and revision. Lepton's
installer keeps its own copy of the resolution rule for registration; a
conformance test runs the same cases against both.

Only native Steam is supported. ~/.steam/root and ~/.local/share/Steam must
agree; a folder that is not the user's own, is writable by others, or is a
link out of the home that does not look like Steam is refused with the
reason. LEPTRON_STEAM_ROOT replaces the candidates (tests, unusual setups).
"""
import os
from pathlib import Path
import re
import stat

OVERRIDE = "LEPTRON_STEAM_ROOT"
REGISTRATION = "compatibilitytool.vdf"
TOOL_ID = re.compile(r"[A-Za-z0-9_]{1,96}")
# Markers of a real Steam folder (one is enough).
STEAM_MARKERS = ("steam.sh", "ubuntu12_32", "steamapps", "userdata", "config/config.vdf",
                 "compatibilitytools.d")
FLATPAK = ".var/app/com.valvesoftware.Steam"
MAX_VDF = 1 << 20


class Steam:
    """The result of resolving Steam's folder.

    state: found | absent | flatpak | refused. root is set only when found;
    problem explains the other states."""

    def __init__(self, state, root=None, problem=None):
        self.state, self.root, self.problem = state, root, problem

    def as_dict(self):
        return {"state": self.state, "root": str(self.root) if self.root else None, "problem": self.problem}


def home():
    return Path(os.environ.get("HOME") or os.path.expanduser("~"))


def candidates():
    """(label, path) of the places native Steam is found, most authoritative
    first. LEPTRON_STEAM_ROOT replaces them all."""
    override = os.environ.get(OVERRIDE)
    if override:
        return [(OVERRIDE, Path(override).expanduser())]
    return [("~/.steam/root", home() / ".steam/root"), ("~/.local/share/Steam", home() / ".local/share/Steam")]


def looks_like_steam(path):
    return any((path / marker).exists() for marker in STEAM_MARKERS)


def inside(path, parent):
    return path == parent or parent in path.parents


def untrusted(resolved, via_link):
    """Why this resolved folder must not be used (None if it may)."""
    try:
        info = resolved.stat()
    except OSError as error:
        return "cannot be read ({})".format(error.strerror)
    if not stat.S_ISDIR(info.st_mode):
        return "is not a folder"
    if info.st_uid != os.getuid():
        return "is owned by another user"
    if info.st_mode & stat.S_IWOTH:
        return "is writable by every user"
    if via_link and not inside(resolved, home().resolve()) and not looks_like_steam(resolved):
        return "is a link to a folder outside your home that does not look like Steam"
    return None


def resolve():
    """Steam's folder, resolved, as a Steam result. Reads only."""
    found, problems = {}, []
    for label, path in candidates():
        if not path.exists():
            if path.is_symlink():
                problems.append("{} is a broken link (to {})".format(label, os.readlink(str(path))))
            elif label == OVERRIDE:
                problems.append("{}={} does not exist".format(OVERRIDE, path))
            continue
        resolved = path.resolve(strict=True)
        reason = untrusted(resolved, resolved != path.absolute())
        if reason:
            return Steam("refused", problem="Leptron does not use the Steam folder {} ({}): it {}.".format(
                label, resolved, reason))
        found.setdefault(resolved, []).append(label)
    if len(found) > 1:
        lines = ["{} is {}".format(" and ".join(labels), path) for path, labels in found.items()]
        return Steam("refused", problem="Two different Steam folders were found ({}). Leptron does not guess "
                     "which one Steam uses.".format("; ".join(lines)))
    if found:
        return Steam("found", root=next(iter(found)))
    if problems and os.environ.get(OVERRIDE):
        return Steam("refused", problem="; ".join(problems) + ".")
    if (home() / FLATPAK).is_dir():
        return Steam("flatpak", problem="Only Flatpak Steam was found; Lepton Runtimes need native Steam.")
    return Steam("absent", problem="Steam was not found." + (" " + "; ".join(problems) + "." if problems else ""))


def tools_dir(root):
    """(folder, problem): <steam>/compatibilitytools.d resolved, or why not.
    A folder that does not exist yet is returned as it would be."""
    path = Path(root) / "compatibilitytools.d"
    if path.exists():
        resolved = path.resolve(strict=True)
        reason = untrusted(resolved, resolved != path)
        if reason:
            return None, "Leptron does not use {} ({}): it {}.".format(path, resolved, reason)
        return resolved, None
    if path.is_symlink():
        return None, "{} is a broken link.".format(path)
    return path, None


# ---------------------------------------------------------------- text VDF

def text_vdf(text):
    """Parse text VDF into nested dictionaries. Comments, escaped quotes and
    braces in strings are handled as tokens. Duplicate keys are refused
    rather than choosing one."""
    token = re.compile(r'\s+|//[^\n]*|"(?:[^"\\]|\\.)*"|[{}]|[^\s{}"]+')
    tokens = []
    end = 0
    for match in token.finditer(text):
        if match.start() != end:
            raise ValueError("Malformed text VDF")
        end = match.end()
        value = match.group()
        if value.isspace() or value.startswith("//"):
            continue
        if value.startswith('"'):
            value = re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t", "r": "\r"}.get(m.group(1), m.group(1)),
                           value[1:-1])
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
            folded = key.casefold()
            if folded in keys or index >= len(tokens):
                raise ValueError("Duplicate key or missing value in text VDF: " + key)
            keys.add(folded)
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


def _child(data, key):
    found = [value for name, value in data.items() if name.casefold() == key]
    return found[0] if len(found) == 1 and isinstance(found[0], dict) else None


def read_registration(path):
    """{tool_id, display_name, install_path} from a compatibilitytool.vdf or
    an external <tool_id>.vdf, or None when it is not one tool's registration.
    The file must be a regular file of a sensible size; it is never run."""
    try:
        info = os.lstat(str(path))
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_VDF:
            return None
        with open(str(path), encoding="utf-8") as handle:
            data = text_vdf(handle.read())
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    tools = _child(data, "compatibilitytools")
    tools = _child(tools, "compat_tools") if tools else None
    if not tools or len(tools) != 1:
        return None
    tool_id, entry = next(iter(tools.items()))
    if not TOOL_ID.fullmatch(tool_id) or not isinstance(entry, dict):
        return None
    values = {name.casefold(): value for name, value in entry.items() if isinstance(value, str)}
    return {"tool_id": tool_id, "display_name": values.get("display_name"),
            "install_path": values.get("install_path")}


def registration_root(registration, path):
    """The folder an external registration names: its install_path when that
    is absolute, the registration's own folder for ".". Older Lepton
    Runtimes registered a subfolder of their root: a target without
    BUNDLE.json inside a folder with one stands for that folder."""
    install_path = registration.get("install_path")
    if install_path == ".":
        return Path(path).parent
    if not install_path or not os.path.isabs(install_path):
        return None
    target = Path(install_path)
    if not (target / "BUNDLE.json").exists() and (target.parent / "BUNDLE.json").is_file():
        return target.parent
    return target
