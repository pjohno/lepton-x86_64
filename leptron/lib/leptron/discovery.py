# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Finding Lepton Runtimes.

Leptron looks in exactly these places, and nowhere else:
  standalone  $XDG_DATA_HOME/lepton/compatibilitytools.d/<folder>
  steam       <Steam>/compatibilitytools.d/<folder>, registered by its own
              compatibilitytool.vdf
  extra       $LEPTRON_COMPATIBILITYTOOLS_DIR/<folder> (adds, never replaces)
  external    the folder an external <Steam>/compatibilitytools.d/<id>.vdf
              names (Steam's own registration; an "older location")
Historical installation folders are not scanned and Lepton's retired .env
registry is not read.

A folder is a Lepton Runtime when it holds lepton-runtime and its describe
answers with an interface major this Leptron supports. lepton-runtime is run
only when the folder and the file are the user's own and not writable by
others; for an external registration, the registration file and every folder
from the home down to the Runtime must be too. Anything else is reported,
never run. Older Runtimes without the interface are recognised from their
files, for information only.

describe results are cached in $XDG_CACHE_HOME/leptron/runtimes.json, keyed
by the folder's identity and the size and time of lepton-runtime and
BUNDLE.json. `check` never uses the cache.
"""
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from leptron import paths, runtime, steam

EXTRA_VARIABLE = "LEPTRON_COMPATIBILITYTOOLS_DIR"
PLACES = ("standalone", "steam", "extra", "external")
PLACE_TEXT = {"standalone": "Standalone", "steam": "Steam", "extra": "Extra folder", "external": "Older location"}
CACHE_SCHEMA = 1
STAGING = ".lepton-install."
# A copy Lepton's installer kept when it replaced a Runtime (DIR.previous-DATE).
PREVIOUS = re.compile(r".+\.previous-[0-9]{8}-[0-9]{6}")
VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?")

# Runtime states:
#   ready       answers describe with a supported interface: usable
#   older       an older Lepton Runtime without the interface: information only
#   unread      not described yet (status reads the cache only)
#   attention   damaged, half-installed, untrusted or otherwise not usable
STATES = ("ready", "older", "unread", "attention")


# ---------------------------------------------------------------- trust

def _private(info):
    return info.st_uid == os.getuid() and not info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)


def trust_problem(root, external=False, registration=None):
    """Why lepton-runtime in ROOT must not be run automatically, or None."""
    try:
        resolved = Path(root).resolve(strict=True)
        info = os.stat(str(resolved))
    except (OSError, RuntimeError):
        return "its folder cannot be read"
    if not stat.S_ISDIR(info.st_mode):
        return "it is not a folder"
    if not _private(info):
        return "its folder is not yours alone (another user owns it or can change it)"
    entry = resolved / runtime.ENTRY
    try:
        entry_info = os.lstat(str(entry))
    except OSError:
        return "it has no {}".format(runtime.ENTRY)
    if not stat.S_ISREG(entry_info.st_mode):
        return "its {} is not a regular file".format(runtime.ENTRY)
    if not _private(entry_info):
        return "its {} is not yours alone".format(runtime.ENTRY)
    if external:
        home = steam.home().resolve()
        if not steam.inside(resolved, home) or resolved == home:
            return "Steam's registration names a folder outside your home"
        folder = resolved
        while folder != home:
            folder = folder.parent
            try:
                if not _private(os.stat(str(folder))):
                    return "{} is not yours alone".format(folder)
            except OSError:
                return "{} cannot be read".format(folder)
        try:
            if not _private(os.lstat(str(registration))) or os.path.islink(str(registration)):
                return "its Steam registration {} is not yours alone".format(registration)
        except OSError:
            return "its Steam registration cannot be read"
    return None


# ---------------------------------------------------------------- files

def read_json(path, limit=1 << 20):
    try:
        info = os.lstat(str(path))
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        with open(str(path), encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def older_runtime(root):
    """BUNDLE.json of an older Lepton Runtime (no interface), or None. Read
    only: nothing in it is run."""
    # Steam's manifest is in the root, or one folder down in the oldest layout.
    if not any((folder / "toolmanifest.vdf").is_file() for folder in [Path(root)] + folders_in(root)):
        return None
    bundle = read_json(Path(root) / "BUNDLE.json")
    if not bundle or not (bundle.get("bundle_id") or bundle.get("version")):
        return None
    return bundle


def stamp(path):
    try:
        info = os.stat(str(path))
    except OSError:
        return None
    return [info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def cache_key(root):
    info = os.stat(str(root))
    return [info.st_dev, info.st_ino, stamp(Path(root) / runtime.ENTRY), stamp(Path(root) / "BUNDLE.json")]


class Cache:
    """runtimes.json: {schema, runtimes: {resolved root: {key, describe}}}."""

    def __init__(self, write=True):
        self.path = paths.runtimes_cache()
        self.write = write
        self.changed = False
        data = read_json(self.path, 16 << 20) or {}
        entries = data.get("runtimes") if data.get("schema") == CACHE_SCHEMA else None
        self.entries = entries if isinstance(entries, dict) else {}

    def get(self, root):
        entry = self.entries.get(str(root))
        try:
            key = cache_key(root)
        except OSError:
            return None
        if isinstance(entry, dict) and entry.get("key") == key and isinstance(entry.get("describe"), dict):
            return entry["describe"]
        return None

    def put(self, root, described):
        try:
            self.entries[str(root)] = {"key": cache_key(root), "describe": described}
            self.changed = True
        except OSError:
            pass

    def keep_only(self, roots):
        for root in list(self.entries):
            if root not in roots:
                del self.entries[root]
                self.changed = True

    def save(self):
        if not (self.write and self.changed):
            return
        folder = self.path.parent
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(prefix=".runtimes-", dir=str(folder))
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump({"schema": CACHE_SCHEMA, "runtimes": self.entries}, out, indent=1, sort_keys=True)
            os.replace(temporary, str(self.path))
        except OSError:
            pass   # a cache that cannot be written only costs time


# ---------------------------------------------------------------- places

def extra_dir():
    """(folder or None, problem or None) from LEPTRON_COMPATIBILITYTOOLS_DIR."""
    value = os.environ.get(EXTRA_VARIABLE, "")
    if not value:
        return None, None
    if not os.path.isabs(value):
        return None, "{} is not an absolute path ({}); it is ignored.".format(EXTRA_VARIABLE, value)
    try:
        resolved = Path(value).resolve(strict=True)
        info = os.stat(str(resolved))
    except (OSError, RuntimeError):
        return None, "{} names a folder that does not exist ({}); it is ignored.".format(EXTRA_VARIABLE, value)
    if not stat.S_ISDIR(info.st_mode):
        return None, "{} is not a folder ({}); it is ignored.".format(EXTRA_VARIABLE, value)
    if not _private(info):
        return None, "{} names a folder that is not yours alone ({}); it is ignored.".format(EXTRA_VARIABLE, value)
    return resolved, None


def folders_in(folder):
    try:
        names = sorted(os.listdir(str(folder)))
    except OSError:
        return []
    return [Path(folder) / name for name in names if (Path(folder) / name).is_dir()]


class Found:
    def __init__(self):
        self.items = []        # candidate folders: dict(place, path, registration, ...)
        self.notes = []        # attention items that are not a Runtime folder
        self.steam = None


def candidates():
    """Every folder worth looking at, with where it was found. Reads only."""
    found = Found()
    found.steam = steam.resolve()

    def add(place, path, registration=None, display_name=None, registered_id=None):
        found.items.append({"place": place, "path": Path(path), "registration": registration,
                            "display_name": display_name, "registered_id": registered_id})

    for path in folders_in(paths.lepton_tools_dir()):
        add("standalone", path)
    extra, problem = extra_dir()
    if problem:
        found.notes.append({"reason": "extra-folder", "message": problem, "path": None})
    if found.steam.state == "refused":
        found.notes.append({"reason": "steam-folder", "message": found.steam.problem, "path": None})
    tools = None
    if found.steam.state == "found":
        tools, problem = steam.tools_dir(found.steam.root)
        if problem:
            found.notes.append({"reason": "steam-folder", "message": problem, "path": None})
            tools = None
    if tools is not None and tools.is_dir():
        for path in folders_in(tools):
            registration = path / steam.REGISTRATION
            entry = steam.read_registration(registration) if registration.is_file() else None
            if entry and entry["install_path"] == ".":
                add("steam", path, str(registration), entry["display_name"], entry["tool_id"])
            elif path.name.startswith(STAGING) or (path / runtime.ENTRY).exists():
                add("steam", path)
        for vdf in sorted(tools.glob("*.vdf")):
            entry = steam.read_registration(vdf)
            if not entry or entry["install_path"] == ".":
                continue
            root = steam.registration_root(entry, vdf)
            if root is None:
                continue
            add("external", root, str(vdf), entry["display_name"], entry["tool_id"])
    if extra is not None:
        for path in folders_in(extra):
            add("extra", path)
    return found


# ---------------------------------------------------------------- recognising

def semantic(version):
    """A sort key for a version: newest first when sorted in reverse."""
    match = VERSION.fullmatch(str(version or ""))
    if not match:
        return (-1, -1, -1, 0, "")
    major, minor, patch, pre = match.groups()
    return (int(major), int(minor), int(patch), 0 if pre else 1, pre or "")


def describe_cached(root, cache, run):
    described = cache.get(root)
    if described is not None:
        return runtime.outcome(root, "ok", source="runtime", exit_code=0, result=described), True
    if not run:
        return None, False
    result = runtime.describe(root)
    if result["status"] == "ok":
        cache.put(root, result["result"])
    return result, False


def recognise(item, cache, run):
    """One candidate folder, as a Runtime entry, or None when it is not one."""
    path = item["path"]
    place = item["place"]
    entry = {"place": place, "path": str(path), "root": None, "registration": item["registration"],
             "tool_id": item["registered_id"], "display_name": item["display_name"], "version": None,
             "state": None, "reason": None, "message": None, "interface": None, "android": None,
             "translator": None, "translator_info": None, "steam_registered": item["registration"] is not None,
             "cached": False, "duplicate": False, "describe": None}
    if path.name.startswith(STAGING):
        entry.update(state="attention", reason="half-installed",
                     message="An installation that did not finish. Lepton's installer removes it when it "
                             "runs again; Leptron leaves it alone.")
        return entry
    if PREVIOUS.fullmatch(path.name) and place != "external":
        bundle = read_json(path / "BUNDLE.json") or {}
        entry.update(state="attention", reason="previous-copy", root=str(path),
                     version=bundle.get("bundle_id") or bundle.get("version"),
                     tool_id=entry["tool_id"] or bundle.get("tool_id"),
                     display_name=entry["display_name"] or bundle.get("display_name"),
                     message="A copy Lepton's installer kept when it replaced this Lepton Runtime (it holds "
                             "saved app profiles, or keeping it was asked for). Leptron does not run it.")
        return entry
    try:
        root = path.resolve(strict=True)
    except (OSError, RuntimeError):
        if place == "external":
            entry.update(state="attention", reason="registration-target-missing",
                         message="Steam has a registration for {}, but its folder {} does not exist.".format(
                             item["registered_id"], path))
            return entry
        return None
    entry["root"] = str(root)
    if not os.path.lexists(str(root / runtime.ENTRY)):
        bundle = older_runtime(root)
        if bundle is None:
            if place == "external":
                entry.update(state="attention", reason="not-a-runtime",
                             message="Steam's registration names {}, which is not a Lepton Runtime.".format(root))
                return entry
            return None
        entry.update(state="older", reason="no-interface",
                     version=bundle.get("bundle_id") or bundle.get("version"),
                     tool_id=entry["tool_id"] or bundle.get("tool_id"),
                     display_name=entry["display_name"] or bundle.get("display_name"),
                     message="An older Lepton Runtime without the management interface: "
                             "it cannot be checked or chosen for new apps.")
        return entry
    # What the Runtime's files say, read without running anything; the
    # description replaces it once the Runtime has answered.
    bundle = read_json(root / "BUNDLE.json") or {}
    entry.update(version=bundle.get("bundle_id") or bundle.get("version"),
                 tool_id=entry["tool_id"] or bundle.get("tool_id"),
                 display_name=entry["display_name"] or bundle.get("display_name"))
    problem = trust_problem(root, external=(place == "external"), registration=item["registration"])
    if problem:
        entry.update(state="attention", reason="untrusted",
                     message="Leptron did not run this Runtime's lepton-runtime: {}.".format(problem))
        return entry
    described, cached = describe_cached(root, cache, run)
    if described is None:
        entry.update(state="unread", message="Not read yet. 'leptron runtime list' reads it.")
        return entry
    if described["status"] != "ok":
        entry.update(state="attention", reason=described["reason"], message=described["message"])
        return entry
    data = described["result"]
    entry.update(state="ready", cached=cached, version=data.get("version"), interface=data.get("interface"),
                 android=data.get("android"), translator=data.get("translator"),
                 translator_info=data.get("translator_info"),
                 tool_id=data.get("tool_id") or entry["tool_id"],
                 display_name=data.get("display_name") or entry["display_name"],
                 steam_registered=entry["steam_registered"] or bool(data.get("steam_registered")),
                 describe=data)
    return entry


def merge(entries):
    """One entry per real folder (a standalone Runtime with an external
    registration is found twice); then mark tool IDs found in two folders."""
    by_root, merged = {}, []
    for entry in entries:
        root = entry["root"]
        if root and root in by_root:
            first = by_root[root]
            if entry["registration"] and not first["registration"]:
                first["registration"] = entry["registration"]
                first["steam_registered"] = True
            continue
        if root:
            by_root[root] = entry
        merged.append(entry)
    seen = {}
    for entry in merged:
        if entry["tool_id"] and entry["state"] in ("ready", "older", "unread"):
            seen.setdefault(entry["tool_id"], []).append(entry)
    for same in seen.values():
        if len(same) > 1:
            for entry in same:
                entry["duplicate"] = True
    return merged


def order(entry):
    newest = tuple(-part if isinstance(part, int) else part for part in semantic(entry["version"])[:4])
    return (STATES.index(entry["state"]), newest, PLACES.index(entry["place"]), entry["path"])


def discover(run=True, write_cache=True):
    """{steam, runtimes, notes}. RUN false: describe nothing, use the cache
    only (for `status`). Writes nothing but Leptron's cache."""
    found = candidates()
    cache = Cache(write=write_cache and run)
    entries = [entry for entry in (recognise(item, cache, run) for item in found.items) if entry]
    entries = merge(entries)
    entries.sort(key=order)
    if run:
        cache.keep_only({entry["root"] for entry in entries if entry["state"] == "ready"})
        cache.save()
    notes = list(found.notes)
    duplicates = sorted({entry["tool_id"] for entry in entries if entry["duplicate"]})
    for tool_id in duplicates:
        places = [entry["path"] for entry in entries if entry["tool_id"] == tool_id and entry["duplicate"]]
        notes.append({"reason": "duplicate", "path": None,
                      "message": "The Steam tool ID {} is installed in more than one folder ({}). Steam uses only "
                                 "one of them; Leptron does not choose.".format(tool_id, "; ".join(places))})
    return {"steam": found.steam.as_dict(), "runtimes": entries, "notes": notes}


# ---------------------------------------------------------------- choosing R

def looks_like_path(text):
    return "/" in text or text.startswith((".", "~"))


def matches(entry, wanted):
    wanted_folded = wanted.casefold()
    version = str(entry["version"] or "")
    return (wanted == entry["tool_id"] or wanted_folded == str(entry["display_name"] or "").casefold()
            or wanted == version or (version.startswith("v") and wanted == version[1:])
            or wanted_folded == "lepton " + version.lstrip("v").casefold())


def choose(wanted, found):
    """(entry, None) or (None, refusal dict) for R given by version, name or
    Steam tool ID among the Runtimes found."""
    candidates_ = [entry for entry in found["runtimes"] if matches(entry, wanted)]
    # A kept previous copy is chosen only by its folder, when it is the only match.
    current = [entry for entry in candidates_ if entry["reason"] != "previous-copy"]
    candidates_ = current or candidates_
    if not candidates_:
        return None, {"reason": "not-found",
                      "message": "No Lepton Runtime called '{}' was found.".format(wanted), "candidates": []}
    if len(candidates_) > 1:
        return None, {"reason": "ambiguous",
                      "message": "'{}' names more than one Lepton Runtime. Give its folder instead.".format(wanted),
                      "candidates": [entry["path"] for entry in candidates_]}
    return candidates_[0], None
