# SPDX-License-Identifier: MIT
"""leptron storage: where profile ownership keeps data, and what may be reclaimed.

Image transitions keep data on purpose: the original pinned base of every
profile (base store), a full backup per migration, restore and import, and
the Steam or standalone profile an import copied from. This module reports
all of it with sizes and says what each item is still needed for.

Only two kinds are ever reclaimed here, and only when nothing needs them:

- stored bases no profile and no backup is pinned to (a launch takes a base
  other than its tool's own from the store only, never from another tool);
- leftovers of interrupted operations: partial and incomplete backups, a
  profile folder an interrupted restore or rollback moved aside, a base copy
  that never completed. A leftover beside a profile is removed only while
  that profile's lock is free and it is not mid-operation.

Profiles and complete backups are reported with the command that removes
them (leptron profiles remove, leptron profiles discard-backup); they hold
game data and are never deleted by reclaim.
"""
import contextlib
import json
import os
from pathlib import Path
import re
import time

import android_library as lib
import android_profiles as profiles
import lepton_import
import lepton_migrate as migrate
import lepton_runtime as runtime

REPLACED = re.compile(r"^\.(?P<package>.+)\.replaced-[0-9a-f]{8}$")
PARTIAL_BACKUP = re.compile(r"^\.(?P<name>.+)\.partial$")
BASE_COPY = re.compile(r"^\.import-")
BASE_COPY_AGE = 3600  # seconds: a base copy older than this is no longer being made


def size_of(path):
    size, complete = profiles.disk_usage(path)
    return size, complete


def _profile_of_library(root, package):
    return Path(root) / lib.PROFILES / package if root else None


def _lock_free(profile):
    """True when PROFILE (if it exists) is not locked and not mid-operation."""
    if profile is None or not Path(profile).is_dir():
        return True
    try:
        with runtime.profile_lock(profile):
            data = runtime.read_profile(profile)
            return not data or data["state"] == "ready"
    except runtime.RuntimeError_:
        return False


def _decisions(root):
    """{realpath: decision} of every library app's profile_sources (import / keep)."""
    found = {}
    if not root:
        return found
    with contextlib.suppress(OSError):
        for entry in sorted(Path(root).iterdir()):
            config = entry / "config.json"
            if entry.name.startswith(".") or not config.is_file():
                continue
            with contextlib.suppress(OSError, ValueError):
                data = json.loads(config.read_text())
                for path, decision in lepton_import.decisions(data).items():
                    if isinstance(decision, dict):
                        found[path] = dict(decision, package=entry.name)
    return found


def _stores(root):
    stores = [("library", runtime.base_store(root))] if root else []
    return stores + [("user", runtime.base_store())]


def report(root=None, sizes=True):
    """Everything profile ownership keeps on disk. ROOT: the Android Library (or None)."""
    root = Path(root) if root else None
    measure = (lambda path: size_of(path)) if sizes else (lambda path: (None, True))
    decisions = _decisions(root)
    result = dict(library=str(root) if root else None, profiles=[], backups=[], bases=[], leftovers=[])
    pinned = {}  # base id -> [what needs it]

    for item in runtime.discovered_profiles():
        path = item["path"]
        try:
            pin = runtime.profile_pin(path)
        except runtime.RuntimeError_ as exc:
            pin, damaged = None, str(exc)
        else:
            damaged = None
        in_library = bool(root) and os.path.realpath(path).startswith(os.path.realpath(root) + os.sep)
        decision = decisions.get(os.path.realpath(path))
        size, complete = measure(path)
        entry = dict(path=path, package=item.get("package"), id=item.get("id"),
                     kind="library" if in_library else (item.get("location") or "other"),
                     size=size, size_complete=complete, base_id=(pin or {}).get("base_id"),
                     image_id=(pin or {}).get("image_id"), damaged=damaged, superseded=None)
        if decision and decision.get("status") in ("imported", "set-aside") and not in_library:
            entry["superseded"] = dict(status=decision["status"], time=decision.get("time"),
                                       by=decision.get("into") or decision.get("kept"),
                                       remove=f"leptron profiles remove {item.get('id') or path}")
        if entry["base_id"]:
            pinned.setdefault(entry["base_id"], []).append(f"profile {path}")
        result["profiles"].append(entry)

    if root:
        for item in migrate.backups(root):
            size, complete = measure(item["path"])
            base_id = (item.get("runtime") or {}).get("base_id")
            if base_id:
                pinned.setdefault(base_id, []).append(f"backup {item['id']}")
            result["backups"].append(dict(id=item["id"], path=item["path"], package=item["package"],
                                          reason=item.get("reason"), time=item.get("time"), size=size,
                                          size_complete=complete, base_id=base_id,
                                          remove=f"leptron profiles discard-backup {item['id']}"))
        backups = root / ".lepton/backups"
        with contextlib.suppress(OSError):
            for package_dir in sorted(p for p in backups.iterdir() if p.is_dir() and not p.is_symlink()):
                for folder in sorted(package_dir.iterdir()):
                    if not folder.is_dir() or folder.is_symlink() or (folder / "backup.json").is_file():
                        continue
                    kind = "partial backup" if PARTIAL_BACKUP.match(folder.name) else "incomplete backup"
                    profile = _profile_of_library(root, package_dir.name)
                    free = _lock_free(profile)
                    size, complete = measure(folder)
                    result["leftovers"].append(dict(
                        path=str(folder), kind=kind, package=package_dir.name, size=size, size_complete=complete,
                        reclaimable=free, why=("left by an interrupted migration, restore or import"
                                               if free else "its profile is in use or mid-operation")))
        compatdata = root / lib.PROFILES
        with contextlib.suppress(OSError):
            for folder in sorted(compatdata.iterdir()):
                match = REPLACED.match(folder.name)
                if not match or not folder.is_dir() or folder.is_symlink():
                    continue
                profile = compatdata / match.group("package")
                free = _lock_free(profile)
                size, complete = measure(folder)
                result["leftovers"].append(dict(
                    path=str(folder), kind="replaced profile", package=match.group("package"), size=size,
                    size_complete=complete, reclaimable=free,
                    why=("a profile folder an interrupted restore or rollback moved aside" if free
                         else "its profile is in use or mid-operation")))

    damaged = [item["path"] for item in result["profiles"] if item["damaged"]]
    now = time.time()
    for store_kind, store in _stores(root):
        with contextlib.suppress(OSError):
            for folder in sorted(store.iterdir()):
                if folder.is_symlink() or not folder.is_dir():
                    continue
                if BASE_COPY.match(folder.name):
                    old = now - folder.stat().st_mtime > BASE_COPY_AGE
                    size, complete = measure(folder)
                    result["leftovers"].append(dict(
                        path=str(folder), kind="incomplete base copy", package=None, size=size,
                        size_complete=complete, reclaimable=old,
                        why="a base copy that never completed" if old else "possibly still being copied"))
                    continue
                if not runtime.HEX64.fullmatch(folder.name):
                    continue
                needed = pinned.get(folder.name, [])
                valid = runtime.stored_base(folder.name, root if store_kind == "library" else None)
                size, complete = measure(folder)
                result["bases"].append(dict(
                    base_id=folder.name, path=str(folder), store=store_kind, size=size, size_complete=complete,
                    valid=bool(valid and Path(valid[0]).parent == folder), needed_by=needed,
                    # A profile whose pin cannot be read might need any base.
                    reclaimable=not needed and not damaged,
                    kept_because=("profiles with unreadable metadata: " + ", ".join(damaged)) if damaged and
                    not needed else None))

    def total(items, condition=lambda item: True):
        return sum(item["size"] or 0 for item in items if condition(item))
    result["totals"] = dict(
        profiles=total(result["profiles"]),
        superseded_profiles=total(result["profiles"], lambda item: item["superseded"]),
        backups=total(result["backups"]),
        bases=total(result["bases"]),
        reclaimable=total(result["bases"], lambda item: item["reclaimable"]) +
        total(result["leftovers"], lambda item: item["reclaimable"]),
        leftovers=total(result["leftovers"]))
    return result


def reclaimable(result):
    """[(kind, path, size)] that reclaim would delete."""
    items = [("unused base", item["path"], item["size"]) for item in result["bases"] if item["reclaimable"]]
    items += [(item["kind"], item["path"], item["size"]) for item in result["leftovers"] if item["reclaimable"]]
    return items


def reclaim(root=None, log=lambda message: None):
    """Delete what report() marks reclaimable, re-checking each item first. Returns [(kind, path)]."""
    done = []
    for kind, path, _ in reclaimable(report(root, sizes=False)):
        fresh = report(root, sizes=False)  # nothing may have started using it meanwhile
        if (kind, path) not in {(k, p) for k, p, _ in reclaimable(fresh)}:
            log(f"Kept {path}: it is needed again")
            continue
        lepton_import.remove_in_namespace(path)
        log(f"Deleted {kind}: {path}")
        done.append((kind, path))
    return done


def human(size):
    if size is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1000 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1000


def text(result):
    lines = []
    totals = result["totals"]
    lines.append(f"Android Library: {result['library'] or 'not configured'}")
    lines.append(f"Profiles: {human(totals['profiles'])} in {len(result['profiles'])}")
    for item in result["profiles"]:
        if item["superseded"]:
            how = "imported into the library" if item["superseded"]["status"] == "imported" else "set aside"
            lines.append(f"  {item['path']}: {human(item['size'])}, {how}; no longer used by the Leptron tool. "
                         f"Remove it with: {item['superseded']['remove']}")
    lines.append(f"Backups: {human(totals['backups'])} in {len(result['backups'])}")
    for item in result["backups"]:
        lines.append(f"  {item['id']}: {human(item['size'])}, {item.get('reason') or ''} "
                     f"({str(item.get('time') or '')[:16]}). Delete with: {item['remove']}")
    lines.append(f"Stored Android bases: {human(totals['bases'])} in {len(result['bases'])}")
    for item in result["bases"]:
        state = (f"needed by {len(item['needed_by'])}: " + ", ".join(item["needed_by"][:3]) +
                 ("…" if len(item["needed_by"]) > 3 else "")) if item["needed_by"] else (
            "not needed (reclaimable)" if item["reclaimable"] else f"kept: {item['kept_because']}")
        lines.append(f"  {item['base_id'][:12]} ({item['store']}): {human(item['size'])}, {state}"
                     + ("" if item["valid"] else "; damaged or changed"))
    if result["leftovers"]:
        lines.append(f"Leftovers of interrupted operations: {human(totals['leftovers'])}")
        for item in result["leftovers"]:
            lines.append(f"  {item['path']}: {item['kind']}, {human(item['size'])}"
                         + ("" if item["reclaimable"] else f" (kept: {item['why']})"))
    lines.append(f"Reclaimable now: {human(totals['reclaimable'])} (leptron storage reclaim)")
    return "\n".join(lines)
