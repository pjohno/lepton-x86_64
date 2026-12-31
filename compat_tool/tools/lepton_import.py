# SPDX-License-Identifier: MIT
"""leptron profiles import: bring a game's existing profile into the Android Library.

A game's profile can live outside the library (Steam's compatdata/<AppID>,
or ~/.local/share/lepton-compat-data for leptron run). The library keeps one
profile per game (ROOT/compatdata/PACKAGE), shared by Steam's versioned
launcher, the menu and leptron run. Only profiles with a runtime pin
(profile.json) are imported; those made before v0.5.0 are unsupported.

An import copies a profile there and leaves the original exactly as it was,
so it can always be used again or removed later (leptron profiles remove).
The copy:
  - is made with cp -a in Podman's user namespace (owners, modes, links,
    overlay whiteouts and xattrs), into a folder inside the locked target,
    and is put in place only when complete;
  - has its shared-storage link data/media/0 pointed at the fixed guest path
    /lepton/profile-external (v0.4.x profiles may link their own absolute
    host path, which breaks once the profile is somewhere else: finding E);
  - leaves out MediaProvider's internal.db (an index of the system image's
    own media, rebuilt by Android, which may hold the old host path);
  - is pinned (profile.json) to the runtime it already used.

Nothing is ever merged and no profile is chosen silently: when the library
already has a profile with data, or a game has several candidate profiles,
the import stops and says how to choose. --keep library records that the
library's profile is the game's profile from now on, without copying.
"""
import contextlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

import lepton_library_core as core
import lepton_reset
import lepton_runtime as runtime
import lepton_host as host

LINK_TARGET = "/lepton/profile-external"
MEDIA_PROVIDERS = ("com.android.providers.media.module", "com.google.android.providers.media.module")
STAGE = ".lepton-import"
DECISIONS = "profile_sources"
SPACE_MARGIN = 1.1
SPACE_RESERVE = 64 << 20


def has_data(profile):
    return Path(profile, "baked").is_dir() and not Path(profile, "baked").is_symlink()


def in_namespace(argv):
    """Run ARGV where Android's files (owned by the user's subordinate IDs)
    can be read and written: Podman's user namespace, when Podman is there.
    Returns its standard output."""
    podman = host.podman()
    command = [podman, "unshare", *argv] if shutil.which(podman) else list(argv)
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise ValueError(f"{' '.join(argv[:2])} failed: {result.stderr.strip() or result.returncode}")
    return result.stdout


def remove_in_namespace(path):
    """Delete PATH and everything in it, including Android's read-only and
    mode-000 folders (as lepton-manage-installs removes an install)."""
    in_namespace(["sh", "-c", 'chmod -R u+rwX -- "$1" && rm -rf --one-file-system -- "$1"', "sh", str(path)])


# ---------------------------------------------------------------- decisions

def decisions(config):
    value = config.get(DECISIONS)
    return value if isinstance(value, dict) else {}


def decision_for(config, path):
    """The recorded decision about the profile at PATH ("imported" or "set-aside"), if any."""
    return decisions(config).get(os.path.realpath(path))


def record(root, package, config, entries):
    """Add ENTRIES ({realpath: decision}) to the app's config.json."""
    current = dict(decisions(config))
    current.update(entries)
    updated = dict(config, **{DECISIONS: current})
    core.atomic_json(root / package / "config.json", updated)
    return updated


# ---------------------------------------------------------------- sources

def source_candidates(package, which, discovered, root):
    """Profiles of PACKAGE with Android data, outside the library's own
    compatdata: Steam's ("steam"), the old leptron run default
    ("standalone"), or both (None)."""
    library_profile = os.path.realpath(root / core.PROFILES / package)
    found = []
    for item in discovered:
        path = item["path"]
        if os.path.realpath(path) == library_profile or not has_data(path):
            continue
        if item.get("package") != package:
            continue
        location = item.get("location")
        if which in (None, location):
            found.append(item)
    return found


def resolve_source(package, source, discovered, root):
    """The single profile to import: a folder, a profile ID from leptron
    profiles list, "steam" or "standalone". Several candidates: refuse."""
    if source not in (None, "steam", "standalone"):
        if os.sep in source or source.startswith("."):
            return Path(os.path.abspath(os.path.expanduser(source)))
        matches = [item for item in discovered or () if source in (item.get("id"), item["path"])]
        if not matches:
            raise ValueError(f"No Lepton profile {source}. Name its folder, or see leptron profile list.")
        return Path(matches[0]["path"])
    found = source_candidates(package, source, discovered, root)
    if not found:
        where = {"steam": "Steam", "standalone": "the old leptron run folder", None: "Steam or the old leptron run "
                 "folder"}[source]
        raise ValueError(f"No profile of {package} with Android data was found in {where}. Nothing was changed.")
    if len(found) > 1:
        listing = "\n".join(f"  {item['path']}  ({describe(item['path'])})" for item in found)
        raise ValueError(f"{package} has {len(found)} profiles that could be imported; Lepton does not choose "
                         f"between them:\n{listing}\nImport one with --from FOLDER. Nothing was changed.")
    return Path(found[0]["path"])


def describe(path):
    size, complete = host.disk_usage(path)
    with contextlib.suppress(OSError):
        when = os.path.getmtime(Path(path, "baked"))
        import time
        return f"{size / 1e6:.0f} MB{'' if complete else '+'}, last changed " + \
            time.strftime("%Y-%m-%d %H:%M", time.localtime(when))
    return f"{size / 1e6:.0f} MB"


# ---------------------------------------------------------------- plan

def plan(root, package, source=None, replace_existing=False, keep=None, discovered=None):
    """Everything an import (or --keep) would do, and why it may not, without changing anything."""
    root = Path(root)
    _, config, _ = core.load_app(root, package)
    # DISCOVERED: the profiles the caller found (Leptron's discovery, for
    # --from steam, standalone or a profile ID); a folder needs none.
    discovered = discovered or []
    target = root / core.PROFILES / package
    result = dict(package=package, target=str(target), library_id=core.marker_id(root), notes=[])
    if keep is not None:
        if keep != "library":
            raise ValueError("--keep takes 'library'. To use another profile, import it with --replace-existing.")
        if not has_data(target):
            raise ValueError(f"The library has no profile with data for {package}; there is nothing to keep. "
                             "Nothing was changed.")
        sources = ([resolve_source(package, source, discovered, root)] if source not in (None, "steam", "standalone")
                   else [Path(item["path"]) for item in source_candidates(package, source, discovered, root)])
        result.update(action="keep", set_aside=[str(path) for path in sources])
        if not sources:
            result["notes"].append("No other profile of this game has data; nothing needs to be recorded.")
        return result
    path = resolve_source(package, source, discovered, root)
    if path.is_symlink() or not path.is_dir() or not has_data(path):
        raise ValueError(f"{path} is not a profile folder with Android data. Nothing was changed.")
    if os.path.realpath(path) == os.path.realpath(target):
        raise ValueError(f"{path} is already the library's profile of {package}. Nothing was changed.")
    found = lepton_reset.identify(path)
    if not found or found.get("blockers"):
        raise ValueError(f"{path} cannot be imported: " + "; ".join((found or {}).get("blockers") or
                                                                    ["it is not a Lepton profile"]))
    receipt = {}
    with contextlib.suppress(OSError, ValueError):
        receipt = core.read_json(path / "baked" / lepton_reset.RECEIPT)
    owner = receipt.get("package")
    if owner != package:
        raise ValueError(f"{path} does not record that it belongs to {package} "
                         f"({'it belongs to ' + owner if owner else 'it has no Android Library receipt'}). "
                         "Only a profile that names the game is imported. Nothing was changed.")
    try:
        pin = runtime.profile_pin(path)
    except runtime.RuntimeError_ as exc:
        raise ValueError(f"{path}: {exc}. Nothing was changed.") from None
    data = runtime.read_profile(path)
    if data and data["state"] != "ready":
        raise ValueError(f"{path} is in the middle of an operation ({data['state']}). Finish or undo "
                         "that first (an interrupted migration: lepton-runtime migrate recover). Nothing was changed.")
    if pin:
        runtime_pin = {key: pin.get(key) for key in data["runtime"]}
        tools = runtime.tools_for(image_id=pin["image_id"])
        if not tools:
            result["notes"].append(f"No installed tool has its Android image {pin['image_id'][:12]}; it will run "
                                   "once that tool is installed again.")
    else:
        raise ValueError(f"{path} has no Android data to import. Nothing was changed.")
    tool = tools[0] if tools else None
    base_source = import_base_source(path, data, root)
    busy = runtime.containers_using(path)
    if busy:
        raise ValueError(f"{path} is in use by {', '.join(busy)}. Stop the game first. Nothing was changed.")
    existing = has_data(target)
    if existing and not replace_existing:
        raise ValueError(
            f"The library already has a profile of {package} with data:\n  {target}  ({describe(target)})\n"
            f"and the profile to import is:\n  {path}  ({describe(path)})\nLepton never merges them. Keep the "
            f"library's (do nothing), or replace it (it is kept as a "
            "backup) with --replace-existing. Nothing was changed.")
    if os.path.lexists(target) and not existing:
        if target.is_symlink() or not target.is_dir():
            raise ValueError(f"{target} is in the way and is not a profile folder. Nothing was changed.")
        others = [entry for entry in os.listdir(target) if entry != STAGE and not _empty_dir(target / entry)]
        if others:
            raise ValueError(f"{target} holds files but no Android data ({', '.join(sorted(others))}). Move them "
                             "away first. Nothing was changed.")
    size, _ = host.disk_usage(path)
    needed = int(size * SPACE_MARGIN) + SPACE_RESERVE
    free = shutil.disk_usage(root / core.PROFILES if (root / core.PROFILES).is_dir() else root).free
    if free < needed:
        raise ValueError(f"Not enough free space in the library for a copy of {path}: {needed / 1e6:.0f} MB "
                         f"needed, {free / 1e6:.0f} MB free. Nothing was changed.")
    media = path / "baked/data_overlay/media/0"
    link = os.readlink(media) if media.is_symlink() else None
    if os.path.lexists(media) and link is None:
        raise ValueError(f"{media} is a real folder, not Lepton's shared-storage link. Back it up and resolve it "
                         "by hand. Nothing was changed.")
    location = next((item.get("location") for item in discovered
                     if os.path.realpath(item["path"]) == os.path.realpath(path)), None)
    result.update(action="import", source=str(path), source_location=location,
                  size=size, free=free, pin=runtime_pin, tool=tool["path"] if tool else None,
                  source_profile_id=(data or {}).get("profile_id"), replace_existing=existing,
                  media_link=link, rewrite_link=bool(link) and link != LINK_TARGET,
                  history=list((data or {}).get("history") or []),
                  reconstruction=(data or {}).get("reconstruction"), base_source=base_source)
    if existing:
        result["backup"] = str(backup_folder(root, package))
    return result


def _empty_dir(path):
    try:
        return path.is_dir() and not path.is_symlink() and not any(os.scandir(path))
    except OSError:
        return False


def backup_folder(root, package):
    return Path(root) / ".lepton/backups" / package / (runtime.now().replace(":", "").replace("-", "") + "-" +
                                                         uuid.uuid4().hex[:8])


def summary(result):
    if result["action"] == "keep":
        if not result["set_aside"]:
            return "\n".join(result["notes"])
        return ("The library's profile stays the game's profile:\n  " + result["target"] +
                "\nThese profiles are set aside (kept, no longer used by Library launches):\n" +
                "\n".join("  " + path for path in result["set_aside"]))
    lines = [f"Import {result['source']}", f"  into {result['target']}",
             f"  copy of {result['size'] / 1e6:.0f} MB ({result['free'] / 1e6:.0f} MB free); the original is kept "
             "unchanged",
             f"  runtime: image {result['pin']['image_id'][:12]}, base {result['pin']['base_id'][:12]}" +
             (f" ({result['tool']})" if result["tool"] else "")]
    if result["rewrite_link"]:
        lines.append(f"  shared-storage link: {result['media_link']} -> {LINK_TARGET}")
    lines.append("  MediaProvider's internal.db is left out (Android rebuilds it)")
    if result.get("backup"):
        lines.append(f"  the library's current profile moves to {result['backup']}")
    return "\n".join(lines + ["  " + note for note in result["notes"]])


def import_base_source(path, data, root):
    """Where the library's store gets the profile's Android base: None when
    the identical verified base is already there, else [sysbake, xattrs] of the
    profile's own verified copy, or, for a profile made by a v0.5.0
    development build (no copy recorded), of an installed tool with exactly
    that base. A recorded copy that is missing or damaged is refused, as its
    launch would be; no other base is ever used."""
    base_id = data["runtime"]["base_id"]
    if runtime.check_base(runtime.library_base_store(root), base_id)["status"] == "ok":
        own = runtime.check_base(runtime.profile_base_store(path), base_id)
        return _base_files(own["path"]) if own["status"] == "ok" else None
    record = data.get("base") or {}
    if record.get("store") == "library":
        found = runtime.check_base(runtime.library_base_store(root), base_id)
        raise ValueError(f"{path}: {runtime.base_refusal(found, base_id, data)}")
    own = runtime.check_base(runtime.profile_base_store(path), base_id, full=True)
    if own["status"] == "ok":
        return _base_files(own["path"])
    if record or own["status"] == "corrupt":
        raise ValueError(f"{path}: {runtime.base_refusal(own, base_id, data)}")
    sources = runtime.base_sources(base_id)
    if not sources:
        raise ValueError(f"{path}: its Android base {base_id[:12]} has not been preserved and no installed Lepton "
                         "tool has it. Install the tool the profile was made with, then import it. Nothing was "
                         "changed.")
    return [str(sources[0][0]), str(sources[0][1])]


def _base_files(folder):
    return [str(Path(folder) / "sysbake"), str(Path(folder) / "sysbake.xattrs")]


def commit_base(root, result, log):
    """The profile's base in the library's store, verified, before the
    import commits (copied from the planned source when it is not there)."""
    base_id = result["pin"]["base_id"]
    store = runtime.library_base_store(root)
    if result.get("base_source"):
        sysbake, xattrs = result["base_source"]
        runtime.preserve_base(store, sysbake, xattrs, base_id, log=log,
                              source=dict(imported_from=result["source"]))
    found = runtime.check_base(store, base_id)
    if found["status"] != "ok":
        raise ValueError(f"The library's copy of Android base {base_id[:12]} is {found['status']}; nothing was "
                         "changed. Plan the import again.")
    return store, base_id


# ---------------------------------------------------------------- carry out

def carry_out(root, result, log=lambda message: print(message, file=sys.stderr), *, idle=None):
    root = Path(root)
    package = result["package"]
    _, config, _ = core.load_app(root, package)
    if result["action"] == "keep":
        stamp = runtime.now()
        record(root, package, config, {os.path.realpath(path): dict(status="set-aside", time=stamp,
                                                                    kept=result["target"])
                                       for path in result["set_aside"]})
        return result["target"]
    source, target = Path(result["source"]), Path(result["target"])
    compatdata = target.parent
    if not compatdata.exists():
        compatdata.mkdir(mode=0o700)
    if not target.exists():
        target.mkdir(mode=0o700)
    with runtime.profile_lock(source), runtime.profile_lock(target):
        if idle:
            for path, expected in zip((source, target), result["identities"]):
                profile = idle(path) or {}
                status = path.stat()
                identification = [status.st_dev, status.st_ino, profile.get("profile_id"),
                                  profile.get("runtime"), profile.get("state")]
                if expected is not None and expected != identification:
                    raise ValueError("The App Profile changed after its copy plan was confirmed.")
        if runtime.containers_using(source) or runtime.containers_using(target):
            raise ValueError("A game container started meanwhile; nothing was changed.")
        data = runtime.read_profile(source)
        if not data or data["state"] != "ready" or data["profile_id"] != result["source_profile_id"] or \
                data["runtime"] != result["pin"] or data.get("reconstruction") != result["reconstruction"]:
            raise ValueError("The source profile changed meanwhile. Plan the import again.")
        if has_data(target) and not result.get("backup"):
            raise ValueError(f"{target} got Android data meanwhile; nothing was changed.")
        stage = target / STAGE
        if os.path.lexists(stage):
            remove_in_namespace(stage)
        if result.get("backup"):
            backup = Path(result["backup"])
            replaced = None  # its pin, for leptron profiles backups (as migration backups record it)
            with contextlib.suppress(runtime.RuntimeError_, OSError, ValueError):
                replaced = runtime.read_profile(target)
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.mkdir(mode=0o700)
            for entry in sorted(os.listdir(target), key=lambda name: name == "baked", reverse=True):
                if entry != STAGE:
                    os.rename(target / entry, backup / entry)
            runtime.atomic_json(backup / "backup.json", dict(
                schema=1, package=package, reason="replaced by import", replaced_by=str(source),
                time=runtime.now(), original=str(target),
                **(dict(profile_id=replaced["profile_id"], runtime=replaced["runtime"]) if replaced else {})))
            log(f"The library's previous profile is kept in {backup}")
        store, base_id = commit_base(root, result, log)
        stage.mkdir(mode=0o700)
        # Held shared until the pin is written: never reclaimed in between.
        with runtime.base_lock(store, base_id, wait=runtime.BASE_WAIT):
            runtime.consume_reconstruction_undo(source, data)
            commit_copy(source, stage, target, result, root, log)
        record(root, package, config, {os.path.realpath(source): dict(
            status="imported", time=runtime.now(), into=str(target))})
    return target


def commit_copy(source, stage, target, result, root, log):
    """Copy SOURCE into STAGE (its own lepton-base/ left out: the library
    shares bases), fix it, pin it and move it into TARGET, baked last."""
    try:
        log(f"Copying {source} ({result['size'] / 1e6:.0f} MB)")
        entries = [entry for entry in os.listdir(source) if entry != runtime.PROFILE_BASES]
        if entries:
            in_namespace(["cp", "-a", "--reflink=auto", "--", *[f"{source}/{entry}" for entry in entries],
                          f"{stage}/"])
        fix_media_link(stage, result)
        drop_media_index(stage)
        write_pin(stage, result, root)
        for entry in sorted(os.listdir(stage), key=lambda name: name == "baked"):
            os.rename(stage / entry, target / entry)  # baked last: the profile is complete when it appears
        stage.rmdir()
    except BaseException:
        with contextlib.suppress(ValueError, OSError):
            remove_in_namespace(stage)
        raise


def fix_media_link(stage, result):
    media = stage / "baked/data_overlay/media/0"
    if not result["rewrite_link"]:
        return
    if os.readlink(media) != result["media_link"]:
        raise ValueError("The shared-storage link changed during the copy; nothing was changed.")
    in_namespace(["chmod", "u+rwx", "--", str(media.parent)])
    in_namespace(["ln", "-sfnT", "--", LINK_TARGET, str(media)])


def drop_media_index(stage):
    for provider in MEDIA_PROVIDERS:
        databases = stage / "baked/data_overlay/data" / provider / "databases"
        names = [name for name in _listdir(databases) if name == "internal.db" or name.startswith("internal.db-")]
        if names:
            in_namespace(["rm", "-f", "--", *[str(databases / name) for name in names]])


def _listdir(path):
    try:
        return os.listdir(path)
    except OSError:
        # Android's own folders: list them in the user namespace.
        podman = host.podman()
        if not shutil.which(podman):
            return []
        listing = subprocess.run([podman, "unshare", "ls", "-A", "--", str(path)], capture_output=True,
                                 text=True)
        return listing.stdout.split() if listing.returncode == 0 else []


def write_pin(stage, result, root):
    history = list(result["history"]) + [dict(event="imported", time=runtime.now(), source=result["source"],
                                              source_profile_id=result["source_profile_id"])]
    data = dict(schema=runtime.PROFILE_SCHEMA, profile_id=uuid.uuid4().hex, created=runtime.now(),
                app=dict(package=result["package"], library_id=result["library_id"]), runtime=result["pin"],
                tool_hint=dict(tool_id=None, display_name=None), state="ready", operation=None,
                layout=runtime.LAYOUT, history=history[-runtime.HISTORY_LIMIT:],
                base=dict(store="library", preserved=runtime.now()))
    if result.get("reconstruction"):
        data["reconstruction"] = result["reconstruction"]
    if result["tool"]:
        meta = runtime.tool_metadata(Path(result["tool"]) / "compat_tool")
        data["tool_hint"] = dict(tool_id=meta["tool_id"], display_name=meta["display_name"])
    runtime.validate_profile(data)
    runtime.atomic_json(stage / "baked" / runtime.PROFILE_JSON, data)
    fingerprint = stage / "baked" / runtime.FINGERPRINT
    if not fingerprint.exists():
        fingerprint.write_text(result["pin"]["legacy_fingerprint"] + "\n")
