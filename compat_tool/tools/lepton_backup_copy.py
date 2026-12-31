#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Copy an App Profile into a backup folder, hard-linking selected folders.

Run where Android's files can be read and written (Podman's user namespace):

    lepton_backup_copy.py SOURCE STAGE [LINKED...]

SOURCE's contents go into STAGE, an existing empty folder. Everything is
copied with `cp -a --reflink=auto`, as before, except the LINKED folders
(relative to SOURCE): their files are hard-linked, so they take no space
twice. Folders and symbolic links are created with the same owner, mode,
extended attributes and times.

Hard links are safe only for files that are never changed in place. Android
installs and updates an app's code into a new folder and deletes the old
one, and ART writes compiled code to a temporary file that it renames, so
the installed code (`baked/data_overlay/app`) and Lepton's unpacked APK
cache (`lepton-apkm`) qualify. A file changed in place would change in the
backup too.

If a LINKED folder cannot be linked (another filesystem, too many links,
refused), it is copied instead. Prints one JSON object:
{"linked": [...], "copied": [...]}, the LINKED folders that were linked or
copied; missing ones are in neither.
"""
import errno
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

# Errors that mean "hard links are not possible here": copy instead.
LINK_ERRORS = {errno.EXDEV, errno.EPERM, errno.EMLINK, errno.EACCES, errno.ENOTSUP, errno.EOPNOTSUPP}


def cp(sources, destination):
    """`cp -a --reflink=auto` of SOURCES into the folder DESTINATION."""
    if sources:
        subprocess.run(["cp", "-a", "--reflink=auto", "--", *map(str, sources), f"{destination}/"], check=True)


def copy_attributes(source, destination, info):
    """Owner, mode and extended attributes of SOURCE (lstat INFO) onto DESTINATION.
    Extended attributes the namespace may not set (SELinux labels) are skipped,
    as `cp -a` skips them."""
    os.chown(destination, info.st_uid, info.st_gid, follow_symlinks=False)
    if not stat.S_ISLNK(info.st_mode):
        os.chmod(destination, stat.S_IMODE(info.st_mode))
    try:
        names = os.listxattr(source, follow_symlinks=False)
    except OSError:
        return
    for name in names:
        try:
            os.setxattr(destination, name, os.getxattr(source, name, follow_symlinks=False), follow_symlinks=False)
        except OSError:
            pass


def copy_times(destination, info):
    os.utime(destination, ns=(info.st_atime_ns, info.st_mtime_ns), follow_symlinks=False)


def make_folder(source, destination):
    info = os.lstat(source)
    os.mkdir(destination, 0o700)
    copy_attributes(source, destination, info)
    return info


def link_tree(source, destination):
    """Recreate the folder SOURCE at DESTINATION with every file hard-linked.
    Anything that is neither a folder, a file nor a symbolic link (sockets,
    devices) is copied with cp."""
    info = make_folder(source, destination)
    with os.scandir(source) as entries:
        entries = sorted(entries, key=lambda entry: entry.name)
    others = []
    for entry in entries:
        target = os.path.join(destination, entry.name)
        if entry.is_dir(follow_symlinks=False):
            link_tree(entry.path, target)
        elif entry.is_file(follow_symlinks=False):
            os.link(entry.path, target, follow_symlinks=False)
        elif entry.is_symlink():
            os.symlink(os.readlink(entry.path), target)
            link_info = os.lstat(entry.path)
            copy_attributes(entry.path, target, link_info)
            copy_times(target, link_info)
        else:
            others.append(entry.path)
    cp(others, destination)
    copy_times(destination, info)


def copy_profile(source, destination, linked):
    """Copy SOURCE's contents into the existing folder DESTINATION, linking LINKED."""
    source, destination = Path(source), Path(destination)
    wanted = sorted({Path(path) for path in linked})
    if any(path.is_absolute() or ".." in path.parts or not path.parts for path in wanted):
        raise ValueError("linked folders must be relative paths inside the profile")
    result = {"linked": [], "copied": []}

    def walk(folder, relative):
        with os.scandir(folder) as entries:
            entries = sorted(entries, key=lambda entry: entry.name)
        plain = []
        for entry in entries:
            path = relative / entry.name
            target = destination / path
            real_folder = entry.is_dir(follow_symlinks=False)
            if path in wanted and real_folder:
                try:
                    link_tree(entry.path, target)
                    result["linked"].append(str(path))
                except OSError as exc:
                    if exc.errno not in LINK_ERRORS:
                        raise
                    remove(target)
                    cp([entry.path], target.parent)
                    result["copied"].append(str(path))
            elif real_folder and any(path in other.parents for other in wanted):
                info = make_folder(entry.path, target)
                walk(Path(entry.path), path)
                copy_times(target, info)
            else:
                plain.append(entry.path)
        cp(plain, destination / relative)

    info = os.lstat(source)
    copy_attributes(source, destination, info)
    walk(source, Path())
    copy_times(destination, info)
    return result


def remove(path):
    """Delete a partly linked folder, including read-only folders in it."""
    if not os.path.lexists(path):
        return
    for folder, children, _ in os.walk(path):
        for child in children:
            child = os.path.join(folder, child)
            if not os.path.islink(child):
                os.chmod(child, 0o700)
    shutil.rmtree(path)


def main(argv):
    if len(argv) < 2:
        print("usage: lepton_backup_copy.py SOURCE STAGE [LINKED...]", file=sys.stderr)
        return 2
    source, stage, *linked = argv
    print(json.dumps(copy_profile(source, stage, linked)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
