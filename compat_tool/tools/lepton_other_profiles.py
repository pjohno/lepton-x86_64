# SPDX-License-Identifier: MIT
"""A Library app's data outside its own App Profile, and how to delete it.

A Library app launches with one App Profile (LIBRARY/compatdata/PACKAGE).
Older launch routes left data elsewhere: Steam's own profile for a shortcut
(steamapps/compatdata/APPID), the old `leptron run` folder, and receipts in
LIBRARY/PACKAGE/.profiles naming such profiles. That data must never stop
the app from being played: it can always be listed, set aside or deleted
after confirmation (decision 2e.7 §3.11).

Deleting needs the caller to hold the launcher lock and the app's Library
locks; `discard` takes only the profile's own lock and checks that nothing
uses the folder.
"""
import contextlib
import json
import os
from pathlib import Path
import re
import time

import lepton_host as host
import lepton_library_core as core
import lepton_runtime as runtime

RECEIPT = "lepton-managed.json"
DECISIONS = "profile_sources"


class Busy(Exception):
    pass


def has_data(path):
    baked = Path(path) / "baked"
    return baked.is_dir() and not baked.is_symlink()


def receipt_of(path):
    """The installed-app receipt Lepton writes into a profile (no schema)."""
    receipt = Path(path) / "baked" / RECEIPT
    with contextlib.suppress(OSError, ValueError):
        if receipt.is_file() and not receipt.is_symlink() and receipt.stat().st_size < (1 << 20):
            value = json.loads(receipt.read_text())
            if isinstance(value, dict):
                return value
    return {}


def steam_compatdata():
    """Every available Steam library's compatdata folder (none without Steam)."""
    try:
        import lepton_steam_root
        steam = lepton_steam_root.steam_root(required=False)
    except (ImportError, ValueError, OSError):
        steam = None
    if steam is None:
        return []
    steam = Path(steam)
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
        compat = path / "steamapps/compatdata"
        key = os.path.realpath(compat)
        if key not in seen and host.is_real_dir(compat):
            seen.add(key)
            result.append(compat)
    return result


def belongs(receipt, package, root, identity):
    if receipt.get("package") != package:
        return False
    library = receipt.get("library")
    if not isinstance(library, dict):
        return False
    return library.get("id") == identity or (library.get("id") is None and library.get("path") == str(root))


def made_by(path):
    receipt = receipt_of(path)
    value = receipt.get("original_tool_version") or receipt.get("original_tool_id")
    return value if isinstance(value, str) else None


def find(root, package, identity, sizes=True, extra=()):
    """[{path, origin, appid, made_by, supported, exists, receipts, size,
    size_complete}] for PACKAGE's data outside its canonical App Profile.
    EXTRA: folders known to be the app's (Steam's profile for a shortcut to
    the Library APK, which a launch receives), included when they hold data."""
    root = Path(root)
    canonical = os.path.realpath(root / core.PROFILES / package)
    rows = {}

    def add(path, origin, appid=None):
        key = os.path.realpath(path)
        if key == canonical:
            return None
        row = rows.get(key)
        if row is None:
            row = rows[key] = {"path": key, "origin": origin, "appid": appid, "receipts": []}
        elif origin != "recorded":
            row.update(origin=origin, appid=appid if appid is not None else row["appid"])
        return row

    directory = root / package
    index = directory / ".profiles"
    if host.is_real_dir(index):
        for item in sorted(index.glob("*.json")):
            with contextlib.suppress(OSError, ValueError):
                value = core.read_json(item)
                profile = value.get("profile") if isinstance(value, dict) else None
                if isinstance(profile, str) and profile.startswith("/"):
                    row = add(profile, "recorded")
                    if row is not None:
                        row["receipts"].append(item.name)
    for compat in steam_compatdata():
        with contextlib.suppress(OSError):
            for child in sorted(compat.iterdir(), key=lambda path: path.name):
                if child.name.isdigit() and host.is_real_dir(child) and has_data(child) \
                        and belongs(receipt_of(child), package, root, identity):
                    add(child, "steam", int(child.name))
    for path in extra:
        if has_data(path):
            name = Path(path).name
            add(path, "steam" if name.isdigit() and Path(path).parent.name == "compatdata" else "standalone",
                int(name) if name.isdigit() else None)
    old = host.standalone_root() / package
    if has_data(old):
        library = receipt_of(old).get("library")
        if not isinstance(library, dict) or library.get("id") in (None, identity):
            add(old, "standalone")
    for key, row in rows.items():
        path = Path(key)
        if row["origin"] == "recorded" and path.name.isdigit() and path.parent.name == "compatdata":
            row["origin"] = "steam"
        if row["origin"] == "steam" and row["appid"] is None and path.name.isdigit():
            row["appid"] = int(path.name)
        row["exists"] = os.path.lexists(path)
        row["has_data"] = has_data(path)
        row["supported"] = (path / "baked" / runtime.PROFILE_JSON).exists() if row["has_data"] else None
        row["made_by"] = made_by(path) if row["has_data"] else None
        row["size"], row["size_complete"] = (host.disk_usage(path) if sizes and row["exists"] else (0, True))
    return sorted(rows.values(), key=lambda row: row["path"])


def launch_parents(path):
    """Steam wrappers inherit the shortcut path while waiting for this launch."""
    supplied = os.environ.get("STEAM_COMPAT_DATA_PATH")
    parents = set()
    if supplied and os.path.realpath(supplied) == str(path):
        pid = os.getppid()
        while pid > 1 and pid not in parents:
            parents.add(pid)
            try:
                status = (host.proc_root() / str(pid) / "status").read_text()
                pid = int(next(line.split()[1] for line in status.splitlines() if line.startswith("PPid:")))
            except (OSError, ValueError, IndexError, StopIteration):
                break
    return parents


def unused(path, launching=False):
    """Refuse (Busy) while anything uses PATH; it must be an owned folder."""
    path = Path(path)
    if path.is_symlink() or not path.is_dir() or path.stat().st_uid != os.getuid():
        raise ValueError(f"Not a folder you own: {path}. Nothing was changed.")
    # Without Podman no Lepton container can exist (lepton_host.lepton_containers).
    points, known = host.mount_points()
    if not known:
        raise Busy("Lepton could not check what is mounted. Try again. Nothing was changed.")
    try:
        containers = runtime.containers_using(path)
    except runtime.RuntimeError_ as exc:
        raise Busy(f"{exc}. Nothing was changed.") from None
    parents = launch_parents(path) if launching else set()
    if (containers or any(host.inside(point, path) for point in points)
            or any(host.inside(cwd, path) or host.inside(data, path) and not (pid in parents and data == str(path))
                   for pid, cwd, data, _ in host.processes())):
        raise Busy(f"{path} is in use. Quit the game first. Nothing was changed.")


def identity_of(path):
    with contextlib.suppress(OSError):
        info = Path(path).stat()
        return [info.st_dev, info.st_ino]
    return None


def discard(root, package, row, launching=False):
    """Delete ROW's folder (when it exists), its receipts and any recorded
    decision about it. The caller holds the launcher lock and the app's
    exclusive Library lock."""
    import lepton_import
    path = Path(row["path"])
    messages = []
    if os.path.lexists(path):
        with runtime.profile_lock(path):
            unused(path, launching)
            lepton_import.remove_in_namespace(path)
        if os.path.lexists(path):
            raise ValueError(f"{path} could not be deleted completely.")
        messages.append(f"Deleted {path}")
    directory = Path(root) / package
    for name in row.get("receipts", []):
        receipt = directory / ".profiles" / name
        if receipt.is_file() and not receipt.is_symlink():
            receipt.unlink()
    if row.get("receipts"):
        core.sync_dir(directory / ".profiles")
    forget(root, package, str(path))
    return messages


def forget(root, package, path):
    config_path = Path(root) / package / "config.json"
    if not core.exists(config_path):
        return
    config = core.read_json(config_path)
    decisions = config.get(DECISIONS)
    if isinstance(decisions, dict) and os.path.realpath(path) in decisions:
        decisions = {key: value for key, value in decisions.items() if key != os.path.realpath(path)}
        core.atomic_json(config_path, dict(config, **{DECISIONS: decisions}))


def set_aside(root, package, path):
    """Record that PATH's data is kept but no longer used for PACKAGE."""
    config_path = Path(root) / package / "config.json"
    config = core.read_json(config_path)
    decisions = dict(config.get(DECISIONS) if isinstance(config.get(DECISIONS), dict) else {})
    decisions[os.path.realpath(path)] = {"status": "set-aside", "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
    core.atomic_json(config_path, dict(config, **{DECISIONS: decisions}))


def describe(row):
    """One line for people: where the data is and who made it."""
    where = {"steam": f"Steam shortcut data (AppID {row['appid']})" if row.get("appid") else "Steam shortcut data",
             "standalone": "old 'leptron run' data", "recorded": "other App Profile"}[row["origin"]]
    if not row.get("exists"):
        return f"{where}, already gone: {row['path']}"
    details = []
    if row.get("made_by"):
        details.append("made by Lepton " + str(row["made_by"]).lstrip("v"))
    if row.get("supported") is False:
        details.append("from before v0.5.0")
    if row.get("size"):
        details.append(f"{row['size'] / 1e6:.0f} MB")
    return f"{where} ({', '.join(details)}): {row['path']}" if details else f"{where}: {row['path']}"
