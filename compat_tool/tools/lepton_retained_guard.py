# SPDX-License-Identifier: MIT
"""Runtime-readable durable retained profile guard and legacy registry access."""
import hashlib
import json
import os
from pathlib import Path

import lepton_library_core as core


GUARD = ".lepton-retained.json"


def directory():
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share').expanduser().resolve()/'lepton-retained-data'


def key(path):
    return hashlib.sha256(os.fsencode(str(Path(path).absolute()))).hexdigest()


def read_all():
    root=directory()
    if not os.path.lexists(root):return []
    if root.is_symlink() or not root.is_dir() or root.resolve()!=root:
        raise ValueError('Retained app-data registry is not a real directory; automatic cleanup is disabled')
    records=[]
    for file in sorted(root.glob('*.json')):
        if file.is_symlink() or not file.is_file():raise ValueError('Unsafe retention record: '+str(file))
        record=json.loads(file.read_text())
        if (not isinstance(record,dict) or record.get('schema_version')!=1 or
                not isinstance(record.get('path'),str) or not Path(record['path']).is_absolute() or
                file.stem!=key(record['path']) or record.get('id')!=file.stem or
                not isinstance(record.get('package'),str) or not core.PACKAGE.fullmatch(record['package'])):
            raise ValueError('Invalid retention record; automatic cleanup is disabled: '+str(file))
        library=record.get('library')
        if (record.get('launch') not in ('steam','standalone') or
                not isinstance(library,dict) or not isinstance(library.get('id'),str) or
                not isinstance(library.get('path'),str) or not Path(library['path']).is_absolute() or
                any(type(record.get(k)) is not int or record[k]<0 for k in ('device','inode')) or
                not isinstance(record.get('steam_users'),list) or
                any(not isinstance(user,str) or not user.isdigit() for user in record['steam_users'])):
            raise ValueError('Invalid retention identity; automatic cleanup is disabled: '+str(file))
        records.append(record)
    return records


def find(path):
    return next((r for r in read_all() if str(Path(path).absolute()) in (r['path'],r.get('pending_target'))),None)


def guard(profile):
    """Read the versioned Library-local intent and the legacy registry."""
    record = find(profile)
    path = profile / GUARD
    if not core.exists(path):
        return record
    local = core.read_json(path)
    if (not isinstance(local, dict) or local.get("guard_version") != 1
            or not record or local != record):
        raise ValueError(f"Retained App Profile guard is incomplete or unrecognised: {path}. Preserve the data.")
    return local


def publish_guard(profile, record):
    """Publish both copies before removing a Library app entry."""
    record = dict(record, guard_version=1)
    core.atomic_json(profile / GUARD, record)
    write(record)
    core.sync_dir(directory())


def clear_guard(profile, record):
    if guard(profile) != record:
        raise ValueError("The retained profile record changed.")
    (directory() / (record["id"] + ".json")).unlink()
    core.sync_dir(directory())
    path = profile / GUARD
    if core.exists(path):
        path.unlink()
        core.sync_dir(profile)

def write(record):
    root=directory()
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if root.is_symlink() or root.resolve()!=root:raise ValueError('Unsafe retention registry path')
    file=root/(record['id']+'.json')
    if file.is_symlink():raise ValueError('Unsafe retention record path')
    core.atomic_json(file,record)
