# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Leptron's settings: $XDG_CONFIG_HOME/leptron/config.json.

Schema 1:
  {"schema": 1, "new_apps_runtime": null | {"tool_id", "version", "path"},
   "library_selection": {"path", "id"} (optional)}

null (or no file) means "ask each time". Keys Leptron does not know are kept.
A damaged file is never overwritten: the change is refused instead.
"""
import contextlib
import fcntl
import json
import os
import tempfile

from leptron import paths

SCHEMA = 1


class SettingsError(Exception):
    pass


def load():
    path = paths.config_file()
    try:
        with open(str(path), encoding="utf-8") as handle:
            data = json.loads(handle.read(1 << 20))
    except FileNotFoundError:
        return {"schema": SCHEMA}
    except (OSError, ValueError) as exc:
        raise SettingsError("Leptron's settings file {} cannot be read ({}). Nothing was changed; repair or "
                            "remove it.".format(path, exc)) from None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise SettingsError("Leptron's settings file {} is not one this Leptron understands. Nothing was "
                            "changed.".format(path))
    return data


def save(data):
    path = paths.config_file()
    folder = path.parent
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".config-", dir=str(folder))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, sort_keys=True)
            out.write("\n")
        os.chmod(temporary, 0o600)
        os.replace(temporary, str(path))
    except BaseException:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise


@contextlib.contextmanager
def edit():
    """Serialise settings read-modify-write operations across CLI commands."""
    folder = paths.config_file().parent
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        data = load()
        original = json.dumps(data, sort_keys=True)
        yield data
        if json.dumps(data, sort_keys=True) != original:
            save(data)
    finally:
        os.close(fd)


def new_apps_runtime():
    value = load().get("new_apps_runtime")
    return value if isinstance(value, dict) else None


def set_new_apps_runtime(entry):
    """Record ENTRY (a discovered Runtime) for new apps, or None to ask each time."""
    with edit() as data:
        data["new_apps_runtime"] = None if entry is None else {
            "tool_id": entry.get("tool_id"), "version": entry.get("version"), "path": entry.get("root") or entry["path"]}
    return data["new_apps_runtime"]
