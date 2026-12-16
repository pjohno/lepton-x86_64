# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Storage reporting without following symbolic links or crossing mounts."""

from pathlib import Path
import re
import shutil
import stat

from leptron import discovery, library_format as fmt, transactions


def measure(path, seen, mounts):
    allocated = 0
    unreadable = []
    try:
        root = path.lstat()
    except OSError:
        return {"bytes": 0, "unavailable": [str(path)]}
    todo = [path]
    while todo:
        node = todo.pop()
        try:
            info = node.lstat()
            identity = info.st_dev, info.st_ino
            if node != path and (node in mounts or info.st_dev != root.st_dev):
                unreadable.append(str(node))
                continue
            if identity in seen:
                continue
            seen.add(identity)
            allocated += info.st_blocks * 512
            if stat.S_ISDIR(info.st_mode):
                todo.extend(node.iterdir())
        except OSError:
            unreadable.append(str(node))
    return {"bytes": allocated, "unavailable": unreadable}


def report(free=False):
    chosen = transactions.selection()
    seen = set()
    rows = []
    mounts = set()
    if not free:
        for line in Path("/proc/self/mountinfo").read_text(errors="surrogateescape").splitlines():
            fields = line.split()
            if len(fields) > 4:
                mounts.add(Path(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4])))

    def add(kind, path):
        if fmt.exists(path):
            rows.append(dict(kind=kind, path=str(path), **measure(path, seen, mounts)))

    with transactions.locked(chosen, None) as root:
        filesystem = shutil.disk_usage(root)
        if not free:
            for app in fmt.app_entries(root):
                for suffix in fmt.FORMATS:
                    add("apk", app / (app.name + suffix))
                for child, kind in ((fmt.CANDIDATE, "candidate"), (fmt.PREVIOUS, "previous"),
                                    (fmt.JOURNAL, "interrupted"), ("obb", "obb")):
                    add(kind, app / child)
            profiles = root / fmt.PROFILES
            if profiles.is_dir() and not profiles.is_symlink():
                for profile in sorted(profiles.iterdir()):
                    add("retained" if fmt.exists(profile / ".lepton-retained.json") else "profile", profile)
            metadata = root / ".lepton"
            if metadata.is_dir() and not metadata.is_symlink():
                for item in sorted(metadata.iterdir()):
                    kind = {"bases": "base", "backups": "backup"}.get(item.name, "library-metadata")
                    add(kind, item)
    for item in discovery.discover()["runtimes"]:
        if not item.get("root"):
            continue
        if item.get("reason") == "previous-copy":
            add("previous-runtime", Path(item["root"]))
        elif not free:
            add("runtime", Path(item["root"]))
    return {"library": str(root), "filesystem": filesystem._asdict(), "items": rows,
            "allocated_bytes": sum(row["bytes"] for row in rows)}
