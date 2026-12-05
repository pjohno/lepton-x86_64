# SPDX-License-Identifier: MIT
"""Steam shortcut discovery shared by lepton-add-game and the Android Library.

Reads Steam's files. Adding shortcuts stays in lepton-add-game; removing one
(remove_shortcuts, for leptron's uninstall and library reset) is here, and
only while Steam is not running.
"""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import re
import struct
import tempfile
import zlib


def text_vdf(text):
    """Parse text VDF and retain value spans for edits preserving other bytes.

    Comments, escaped quotes and braces in strings are handled as tokens.
    Duplicate keys are refused rather than selecting an arbitrary assignment.
    Paths in SPANS are case folded. Values in DATA retain original spelling.
    """
    token = re.compile(r'\s+|//[^\n]*|"(?:[^"\\]|\\.)*"|[{}]|[^\s{}"]+')
    tokens = []
    end = 0
    for match in token.finditer(text):
        if match.start() != end:
            raise ValueError('Malformed text VDF')
        end = match.end()
        value = match.group()
        if value.isspace() or value.startswith('//'):
            continue
        if value.startswith('"'):
            value = re.sub(r'\\(.)', lambda m: {'n': '\n', 't': '\t', 'r': '\r'}.get(m[1], m[1]), value[1:-1])
        tokens.append((value, match.start(), match.end(), match.group() in ('{', '}')))
    if end != len(text):
        raise ValueError('Malformed text VDF string')
    spans, index = {}, 0

    def node(path=(), nested=False):
        nonlocal index
        data, keys = {}, set()
        while index < len(tokens):
            key, start, stop, brace = tokens[index]
            index += 1
            if brace:
                if key == '}' and nested:
                    return data, stop
                raise ValueError('Unexpected VDF brace')
            folded = key.casefold()
            if folded in keys or index >= len(tokens):
                raise ValueError('Duplicate key or missing value in text VDF: ' + key)
            keys.add(folded)
            value, vstart, vend, brace = tokens[index]
            index += 1
            if brace:
                if value != '{':
                    raise ValueError('Missing VDF value')
                value, vend = node(path + (folded,), True)
            data[key] = value
            spans[path + (folded,)] = (start, vend)
        if nested:
            raise ValueError('Unterminated text VDF object')
        return data, len(text)
    data, _ = node()
    return data, spans


def compatibility_assignments(steam):
    """All Steam mappings, including store games and historical entries."""
    config = steam / 'config/config.vdf'
    if not config.is_file():
        return [], None
    text = config.read_text(encoding='utf-8')
    data, spans = text_vdf(text)
    found = []

    def visit(data, path=()):
        for key, value in data.items():
            here = path + (key.casefold(),)
            if key.casefold() == 'compattoolmapping':
                found.append((here, value))
            elif isinstance(value, dict):
                visit(value, here)
    visit(data)
    if len(found) > 1:
        raise ValueError('Multiple Steam compatibility mapping sections; refusing ambiguous configuration')
    if not found:
        return [], None
    path, mappings = found[0]
    if not isinstance(mappings, dict):
        raise ValueError('Malformed Steam compatibility mapping section')
    rows = []
    for appid, value in mappings.items():
        if not appid.isdigit() or not isinstance(value, dict):
            raise ValueError('Malformed Steam compatibility assignment')
        fields = {k.casefold(): v for k, v in value.items()}
        rows.append(dict(appid=int(appid), tool=fields.get('name', ''),
                         span=spans[path + (appid,)]))
    return rows, (path, spans[path])

TOOLS = Path(__file__).resolve().parent
# Non-Steam shortcut AppIDs have the top bit set; store games never do.
SHORTCUT_APPID = 0x80000000
GOOGLE_PLAY_NAME = "Google Play (Lepton)"


def proc_root():
    # LEPTON_PROC_ROOT lets the tests describe processes without running any.
    return Path(os.environ.get("LEPTON_PROC_ROOT") or "/proc")


def manage_module():
    """lepton-manage-installs next to this file: Steam directory and installs."""
    resolver=TOOLS / "lepton-google-resolver"
    source=resolver if resolver.is_file() else TOOLS / "lepton-manage-installs"
    loader = importlib.machinery.SourceFileLoader("lepton_manage_installs", str(source))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def steam_root(required=True):
    """The native Steam directory Lepton uses, or None if Steam is absent and
    not required. Raises ValueError for an unsupported or ambiguous Steam."""
    return manage_module().steam_root(required=required)


def steam_running(uid=None):
    """Only processes owned by the Linux user whose Steam files we edit."""
    uid = os.getuid() if uid is None else uid
    for entry in proc_root().iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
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


def read_binary(data, spans=None, entries=None):
    """Return shortcuts data, existing entry names, and root closing offset.
    If given, spans receives {(entry, key): (start, end)} of string values,
    and entries the list [(name, start, value start, end)] of the top-level
    shortcut entries, in file order."""
    if not data:
        return {}, b"", 0
    if data[:11] != b"\x00shortcuts\x00":
        raise ValueError("Unrecognized shortcuts.vdf root; refusing to edit")

    def node(pos, path=()):
        fields = {}
        while pos < len(data):
            start = pos
            kind = data[pos]
            pos += 1
            if kind == 8:
                return fields, pos
            key, pos = cstr(data, pos)
            if kind == 0:
                value_start = pos
                value, pos = node(pos, path + (key,))
                if entries is not None and not path:
                    entries.append((key, start, value_start, pos))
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


def shortcut_appid(target, name):
    """The AppID Steam gives a non-Steam shortcut to TARGET named NAME. It
    stays the same when the shortcut is renamed in Steam afterwards."""
    return zlib.crc32(('"' + str(target) + '"' + name).encode("utf-8")) | SHORTCUT_APPID


def google_play_target():
    """The Google Play shortcut's target (lepton-add-game --google-play)."""
    return Path.home() / ".local/share/lepton-google-play/google-play.lepton-launch"


def google_play_appid():
    return shortcut_appid(google_play_target(), GOOGLE_PLAY_NAME)


def library_folders(steam):
    """[(steamapps directory, available)] of every Steam library: Steam's own
    and those listed in libraryfolders.vdf. A library on a disconnected drive
    (or an empty mount point) is listed as unavailable, never skipped."""
    found = [steam]
    try:
        text = (steam / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    for match in re.finditer(r'"path"\s*"((?:[^"\\\n]|\\.)*)"', text, re.I):
        path = Path(re.sub(r"\\(.)", r"\1", match.group(1)))
        if path.is_absolute() and path not in found:
            found.append(path)
    result, seen = [], set()
    for path in found:
        apps = path / "steamapps"
        key = os.path.realpath(apps)
        if key in seen:
            continue
        seen.add(key)
        # An empty mount point has no steamapps folder: unavailable.
        result.append((apps, apps.is_dir()))
    return result


def all_shortcuts(steam):
    """(shortcuts, complete): every non-Steam shortcut of every local Steam
    account, as {"user", "appid", "name", "exe", "launch_options", "vdf"}.
    COMPLETE is False when an account's shortcuts.vdf could not be read, so
    a missing shortcut is then no evidence that it was deleted."""
    result, complete = [], True
    for user, _ in steam_users(steam):
        vdf = user / "config/shortcuts.vdf"
        if not vdf.exists() and not vdf.is_symlink():
            continue
        try:
            if vdf.is_symlink() or not vdf.is_file():
                raise ValueError("not a regular file")
            entries, _, _ = read_binary(vdf.read_bytes())
        except (OSError, ValueError, UnicodeError):
            complete = False
            continue
        for entry in entries.values():
            if isinstance(entry, dict) and isinstance(entry.get("appid"), int):
                result.append({"user": user.name, "appid": entry["appid"], "name": entry.get("AppName", ""),
                               "exe": entry.get("Exe", "").strip('"'),
                               "launch_options": entry.get("LaunchOptions", ""), "vdf": str(vdf)})
    return result, complete


ARTWORK_SUFFIXES = ("", "p", "_hero", "_logo", "_icon")
ARTWORK_EXTENSIONS = ("png", "jpg", "jpeg", "webp", "ico")


def artwork_files(steam, user, appid):
    """Steam library images of the non-Steam shortcut APPID of USER: files in
    its config/grid named after that AppID only. Store games' artwork (AppIDs
    without the shortcut bit) is never returned."""
    if not isinstance(appid, int) or appid < SHORTCUT_APPID:
        return []
    grid = steam / "userdata" / str(user) / "config/grid"
    if grid.is_symlink() or not grid.is_dir():
        return []
    names = {f"{appid}{suffix}.{ext}" for suffix in ARTWORK_SUFFIXES for ext in ARTWORK_EXTENSIONS}
    names.add(f"{appid}.json")  # the logo position Steam saves
    return sorted(grid / name for name in names
                  if (grid / name).is_file() and not (grid / name).is_symlink())


def remove_shortcuts(vdf, appids, expected=None):
    """Remove the shortcut entries with these APPIDS from one account's
    shortcuts.vdf, atomically, renumbering the remaining entries as Steam
    does. EXPECTED, if given, maps an AppID to the target its shortcut must
    still have; an entry whose target changed is kept. Returns the removed
    AppIDs. A copy of the previous file is kept as shortcuts.vdf.leptron-backup.
    Steam must not be running: it rewrites this file from memory on exit."""
    if steam_running():
        raise ValueError("Exit Steam first: Steam rewrites its shortcuts when it exits, which would undo "
                         "the change. Nothing was changed.")
    vdf = Path(vdf)
    if vdf.is_symlink() or not vdf.is_file():
        raise ValueError(f"Expected Steam's shortcuts file at {vdf}")
    data = vdf.read_bytes()
    spans = []
    entries, _, _ = read_binary(data, entries=spans)
    if len(spans) != len(entries):
        raise ValueError(f"Unexpected fields in {vdf}; refusing to edit it. Nothing was changed.")
    removed, kept = [], []
    for name, start, value_start, end in spans:
        entry = entries.get(name)
        appid = entry.get("appid") if isinstance(entry, dict) else None
        target = (entry.get("Exe", "").strip('"') if isinstance(entry, dict) else "")
        if appid in appids and (expected is None or appid not in expected or
                                os.path.realpath(target) == os.path.realpath(expected[appid])):
            removed.append(appid)
        else:
            kept.append((start, value_start, end))
    if not removed:
        return []
    body = b"".join(b"\x00" + str(index).encode() + b"\x00" + data[value_start:end]
                    for index, (_, value_start, end) in enumerate(kept))
    trailer = data[spans[-1][3]:]  # the map's closing byte(s)
    payload = b"\x00shortcuts\x00" + body + trailer
    read_binary(payload)  # never write a file this parser cannot read back
    mode = vdf.stat().st_mode & 0o777
    backup = vdf.with_name(vdf.name + ".leptron-backup")
    for target, content in ((backup, data), (vdf, payload)):
        fd, temp = tempfile.mkstemp(prefix=".leptron-", dir=vdf.parent)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(content)
                out.flush()
                os.fsync(out.fileno())
            os.chmod(temp, mode)
            os.replace(temp, target)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    return removed
