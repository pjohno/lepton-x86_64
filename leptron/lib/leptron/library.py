# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Explicit Android Library selection and read-only discovery."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import stat
import uuid

from leptron import library_format as fmt, paths, settings

LEGACY = "lepton-x86_64/android-library.json"
REMOVABLE_ROOTS = tuple(map(Path, ("/run/media", "/media", "/mnt")))
UNSUPPORTED_FILESYSTEMS = {"vfat", "msdos", "fat", "exfat", "ntfs", "ntfs3", "fuseblk"}
MARKER_LIMIT = 1 << 20


class LibraryError(ValueError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def default_path():
    return paths.home() / "Android_Library"


def absolute(path):
    return Path(os.path.abspath(Path(path).expanduser()))


def overlaps(first, second):
    return first == second or first in second.parents or second in first.parents


def validate_location(path):
    if any(ord(char) < 32 or ord(char) == 127 or char in ',:"\\' for char in str(path)):
        raise LibraryError("invalid-location", "The Library path contains an unsupported character.")
    home = paths.home()
    protected = (
        paths.config_dir(), paths.data_dir(), paths.state_dir(), paths.cache_dir(),
        paths.config_home() / Path(LEGACY).parent, paths.lepton_tools_dir().parent,
        paths.data_home() / "lepton-compat-data", home / ".local/share/Steam", home / ".steam",
        paths.bin_dir(),
    )
    if any(overlaps(path.resolve(), other.resolve()) for other in protected) or path == home:
        raise LibraryError("invalid-location", "The Library path overlaps managed program or user settings.")
    if path != path.resolve():
        raise LibraryError("invalid-location", "Select the Library using its real path.")


def mount_for(path, table=Path("/proc/self/mountinfo")):
    """Find the nearest Linux mount and its filesystem type."""
    best = None
    for line in table.read_text(encoding="utf-8", errors="surrogateescape").splitlines():
        raw, _, rest = line.partition(" - ")
        fields, types = raw.split(), rest.split()
        if len(fields) < 5 or not types:
            continue
        point = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4]))
        if (point == path or point in path.parents) and (best is None or len(point.parts) >= len(best[0].parts)):
            best = point, types[0]
    return best


def check_filesystem(path, *, creating=False):
    try:
        mount = mount_for(path)
    except OSError:
        mount = None
    if mount and mount[1] in UNSUPPORTED_FILESYSTEMS:
        raise LibraryError("unsupported-filesystem", "Use a Linux filesystem such as ext4 or btrfs for the Library.")
    for root in REMOVABLE_ROOTS:
        if (root == path or root in path.parents) and (not mount or root != mount[0] and root not in mount[0].parents):
            raise LibraryError("library-disconnected", "Mount the storage before using a Library there.")
    if creating and not mount:
        raise LibraryError("library-disconnected", "Could not confirm the storage mount for the new Library.")
    if creating and mount[0] == path:
        raise LibraryError("invalid-location", "Create the Library in a directory inside the mounted storage.")


def check_access(path):
    info = path.stat()
    marker = (path / fmt.MARKER).lstat()
    if not stat.S_ISREG(marker.st_mode) or marker.st_size > MARKER_LIMIT:
        raise LibraryError("invalid-marker", "The Android Library marker must be a regular file at most 1 MiB.")
    if info.st_uid != os.getuid() or marker.st_uid != os.getuid():
        raise LibraryError("invalid-marker", "The Library directory and marker must belong to your user.")
    if (info.st_mode | marker.st_mode) & stat.S_IWOTH:
        raise LibraryError("invalid-marker", "The Library directory or marker is writable by every user.")
    if not os.access(path, os.R_OK | os.X_OK):
        raise LibraryError("invalid-marker", "Leptron needs permission to read the Library directory.")


def probe(path, source, expected_id=None):
    record = {"path": str(path), "source": source}
    if expected_id is not None:
        record["id"] = expected_id
    try:
        validate_location(path)
        if not fmt.exists(path / fmt.MARKER):
            record["state"] = "disconnected" if expected_id else "absent"
            return record
        check_access(path)
        check_filesystem(path)
        identity = fmt.check_marker(path)
        if expected_id is not None and identity != expected_id:
            record.update(state="replaced", found_id=identity)
        else:
            record.update(state="ready", id=identity)
    except LibraryError as exc:
        record.update(state="disconnected" if exc.reason == "library-disconnected" else "invalid", message=str(exc))
    except (fmt.InvalidMarker, OSError, RuntimeError) as exc:
        record.update(state="invalid", message=str(exc))
    return record


def selected(data):
    value = data.get("library_selection")
    if value is not None and (not isinstance(value, dict) or
                              not isinstance(value.get("path"), str) or not Path(value["path"]).is_absolute() or
                              not isinstance(value.get("id"), str) or not value["id"]):
        raise LibraryError("settings", "The saved Android Library selection is damaged.")
    return value


def known(data):
    records = data.get("known_libraries", {})
    if not isinstance(records, dict) or any(
            not isinstance(path, str) or not Path(path).is_absolute() or not isinstance(identity, str) or not identity
            for identity, path in records.items()):
        raise LibraryError("library-history", "Repair the damaged Library history before removing a Runtime.")
    chosen = selected(data)
    return {**records, **({chosen["id"]: chosen["path"]} if chosen else {})}


def legacy_hint():
    conf = paths.config_home() / LEGACY
    try:
        if not conf.is_file() or conf.is_symlink() or conf.stat().st_size > 1 << 20:
            return None
        value = fmt.read_json(conf)
        path, identity = value.get("path"), value.get("id")
        if isinstance(path, str) and Path(path).is_absolute() and isinstance(identity, str) and identity:
            return Path(path), identity
    except (OSError, ValueError):
        pass
    return None


def retention_inventory():
    """Report the existing Lepton registry without interpreting recovery records."""
    root = paths.data_home().resolve() / "lepton-retained-data"
    result = {"path": str(root)}
    try:
        fmt.real_dir(root)
        count = 0
        for file in root.glob("*.json"):
            fmt.regular(file)
            count += 1
        return dict(result, state="present", record_files=count)
    except (OSError, ValueError):
        return dict(result, state="unreadable" if fmt.exists(root) else "absent")


def describe(data=None):
    """Report known roots without selecting one or repairing its contents."""
    selected_value = selected(settings.load() if data is None else data)
    roots = {}
    current = None
    if selected_value:
        path = Path(selected_value["path"])
        current = roots[path] = probe(path, "selected", selected_value["id"])
    hint = legacy_hint()
    if hint and hint[0] not in roots:
        roots[hint[0]] = probe(hint[0], "legacy", hint[1])
    path = default_path()
    if path not in roots:
        candidate = probe(path, "default")
        if candidate["state"] != "absent":
            roots[path] = candidate
    seen = Counter(entry.get("found_id", entry["id"]) for entry in roots.values()
                   if entry["state"] in ("ready", "replaced"))
    duplicates = sorted(identity for identity, count in seen.items() if count > 1)
    return {"library": current, "state": current["state"] if current else "unconfigured",
            "candidates": list(roots.values()), "duplicate_ids": duplicates,
            "retained_data_registry": retention_inventory()}


def use(path):
    path = absolute(path)
    with settings.edit() as data:
        found = probe(path, "explicit")
        if found["state"] != "ready":
            raise LibraryError("invalid-library", found.get("message") or "No Android Library marker at {}.".format(path))
        history = known(data)
        history[found["id"]] = str(path)
        data["known_libraries"] = history
        data["library_selection"] = {"path": str(path), "id": found["id"]}
    return describe(data)


def disconnect():
    with settings.edit() as data:
        if selected(data):
            data["known_libraries"] = known(data)
        data.pop("library_selection", None)
    return describe(data)


def make_marker(fd):
    identity = uuid.uuid4().hex
    temporary = ".marker-" + identity
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump({"schema_version": 1, "id": identity}, stream, indent=4)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, fmt.MARKER, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    finally:
        os.unlink(temporary, dir_fd=fd)
    os.fsync(fd)
    return identity


def create_marker(path):
    """Hold the parent directory open across creation, including on removable storage."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    if not path.parent.is_dir():
        raise LibraryError("missing-parent", "Connect the storage or create the parent directory first.")
    parent_fd = os.open(path.parent, flags)
    try:
        check_filesystem(path, creating=True)
        if not os.path.samestat(os.fstat(parent_fd), path.parent.stat()):
            raise LibraryError("library-disconnected", "The Library's parent directory changed. Reconnect the storage.")
        try:
            os.mkdir(path.name, mode=0o700, dir_fd=parent_fd)
            os.fsync(parent_fd)
        except FileExistsError:
            pass
        fd = os.open(path.name, flags, dir_fd=parent_fd)
        try:
            if os.fstat(fd).st_uid != os.getuid() or os.fstat(fd).st_mode & stat.S_IWOTH:
                raise LibraryError("invalid-location", "Use an empty directory owned by your user.")
            if os.listdir(fd):
                raise LibraryError("occupied-location", "Choose an empty directory, or use 'leptron library use' "
                                   "to select an existing Library.")
            return make_marker(fd)
        finally:
            os.close(fd)
    finally:
        os.close(parent_fd)


def create(path=None):
    path = absolute(path if path is not None else default_path())
    validate_location(path)
    with settings.edit() as data:
        if selected(data) is not None:
            raise LibraryError("library-selected", "A Library is already selected. Reconnect it, or explicitly "
                               "disconnect the selection before creating another Library.")
        history = known(data)
        identity = create_marker(path)
        found = probe(path, "explicit", identity)
        if found["state"] != "ready":
            raise LibraryError("library-disconnected", "The new Library is unavailable. Reconnect its storage and "
                               "select it explicitly.")
        history[identity] = str(path)
        data["known_libraries"] = history
        data["library_selection"] = {"path": str(path), "id": identity}
    return describe(data)
