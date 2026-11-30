# SPDX-License-Identifier: MIT
"""Steam shortcut discovery shared by lepton-add-game and the Android Library.

Only reads Steam's files. Writing shortcuts stays in lepton-add-game.
"""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import re
import struct

TOOLS = Path(__file__).resolve().parent


def manage_module():
    """lepton-manage-installs next to this file: Steam directory and installs."""
    loader = importlib.machinery.SourceFileLoader("lepton_manage_installs", str(TOOLS / "lepton-manage-installs"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def steam_root(required=True):
    """The native Steam directory Lepton uses, or None if Steam is absent and
    not required. Raises ValueError for an unsupported or ambiguous Steam."""
    return manage_module().steam_root(required=required)


def steam_running():
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text().strip()
        except (OSError, UnicodeError):
            continue
        if comm in {"steam", "steam.sh", "steamwebhelper"}:
            return True
    return False


def cstr(data, index):
    end = data.find(b"\x00", index)
    if end < 0:
        raise ValueError("Malformed Steam binary VDF: unterminated string")
    return data[index:end].decode("utf-8"), end + 1


def read_binary(data, spans=None):
    """Return shortcuts data, existing entry names, and root closing offset.
    If given, spans receives {(entry, key): (start, end)} of string values."""
    if not data:
        return {}, b"", 0
    if data[:11] != b"\x00shortcuts\x00":
        raise ValueError("Unrecognized shortcuts.vdf root; refusing to edit")

    def node(pos, path=()):
        fields = {}
        while pos < len(data):
            kind = data[pos]
            pos += 1
            if kind == 8:
                return fields, pos
            key, pos = cstr(data, pos)
            if kind == 0:
                value, pos = node(pos, path + (key,))
            elif kind == 1:
                start = pos
                value, pos = cstr(data, pos)
                if spans is not None:
                    spans[path + (key,)] = (start, pos - 1)
            elif kind == 2:
                if pos + 4 > len(data):
                    raise ValueError("Truncated VDF integer")
                value = struct.unpack_from("<I", data, pos)[0]
                pos += 4
            elif kind == 7:
                if pos + 8 > len(data):
                    raise ValueError("Truncated VDF uint64")
                value = struct.unpack_from("<Q", data, pos)[0]
                pos += 8
            else:
                raise ValueError("Unsupported VDF field type %s; refusing to edit" % kind)
            fields[key] = value
        raise ValueError("Truncated VDF object")

    root, end = node(11)
    # Binary VDF commonly has two trailing 0x08 terminators: one for the
    # "shortcuts" map and another for the implicit outer map. Other writers
    # omit the implicit outer terminator. Accept only these two shapes, and
    # insert new entries before the shortcuts map's own closing byte.
    if data[end:] not in (b"", b"\x08"):
        raise ValueError("Unexpected bytes after shortcuts.vdf root")
    return root, data, end - 1


STEAM_ID64_BASE = 76561197960265728


def vdf_text_value(block, key):
    """KEY's string value in a text VDF block ("" if absent), with Steam's
    backslash escapes undone and control characters made spaces."""
    match = re.search(r'"%s"\s*"((?:[^"\\\n]|\\.)*)"' % re.escape(key), block, re.I)
    if not match:
        return ""
    value = re.sub(r"\\(.)", lambda m: {"n": " ", "t": " "}.get(m.group(1), m.group(1)), match.group(1))
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", value).split())


def steam_users(steam):
    """[(userdata directory, profile name)] of this Steam's numeric users. The
    name is the profile (persona) name from config/loginusers.vdf, else the
    login name, else "" when Steam has not recorded either. The directory's
    name is the account ID, which tells apart accounts with the same name."""
    userdata = steam / "userdata"
    users = sorted((p for p in userdata.iterdir() if p.is_dir() and p.name.isdigit()),
                   key=lambda p: int(p.name)) if userdata.is_dir() else []
    names = {}
    try:
        text = (steam / "config/loginusers.vdf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    for match in re.finditer(r'"(\d{17})"\s*\{([^{}]*)\}', text):
        label = vdf_text_value(match.group(2), "PersonaName") or vdf_text_value(match.group(2), "AccountName")
        if label:
            names[str(int(match.group(1)) - STEAM_ID64_BASE)] = label
    return [(user, names.get(user.name, "")) for user in users]


def describe_user(user, name):
    """How an account is shown to people: its name and account ID."""
    return "%s (account ID %s)" % (name, user.name) if name else "Steam account ID %s" % user.name


def shortcuts_for(target):
    """Steam shortcuts, for every local Steam user, whose executable resolves
    to TARGET. Shortcuts are found by target, so a renamed shortcut is found
    too. Yields {"user", "appid", "name", "launch_options"}."""
    steam = steam_root(required=False)
    if steam is None:
        return
    target = Path(os.path.abspath(target)).resolve()
    for user, _ in steam_users(steam):
        shortcuts = user / "config/shortcuts.vdf"
        if not shortcuts.is_file():
            continue
        entries, _, _ = read_binary(shortcuts.read_bytes())
        for entry in entries.values():
            if not isinstance(entry, dict):
                continue
            exe = entry.get("Exe", "").strip('"')
            if exe and Path(exe).resolve() == target:
                yield {"user": user.name, "appid": entry.get("appid"), "name": entry.get("AppName"),
                       "launch_options": entry.get("LaunchOptions", "")}
