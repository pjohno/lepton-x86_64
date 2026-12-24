# SPDX-License-Identifier: MIT
"""The Android Library format: the one implementation the runtime relies on.

Library layout (compat_tool/android-library.md describes the design):

  ROOT/.lepton-library.json       identity marker
  ROOT/PACKAGE/
      PACKAGE.apk | PACKAGE.apkm  active APK: the stable Steam shortcut target
      config.json                 active metadata and per-app settings
      obb/                        versioned OBB files, mounted read-only
      .candidate/                 staged update Android has not yet accepted
      .previous/                  APK replaced by the most recent promotion
      .update/                    journal of an unfinished file replacement
      .profiles/                  one receipt per Android profile

This module holds what a launch needs: reading and verifying an app entry,
locking, the update journal, and promoting or rejecting a staged update
once Android has decided. Creating Libraries and importing APKs are
Leptron's operations, built on this module.

Android's package manager is authoritative for signatures, signing-key
rotation, replacement and downgrades. A staged update becomes the active APK
only after Android has installed it in a profile, so the active APK is always
a version Android accepted (or the original import).
"""
import contextlib
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import uuid

LONG_MIN, LONG_MAX = -(1 << 63), (1 << 63) - 1


PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")


DIGEST = re.compile(r"[a-f0-9]{64}")


STORAGE = "Container Storage"  # shared automatically before decision 78; kept on disk


# leptron run's Android profiles: ROOT/compatdata/PACKAGE. Reserved: it is
# not an app (no package name), and never deleted as a whole.
PROFILES = "compatdata"


MARKER = ".lepton-library.json"


CANDIDATE = ".candidate"


JOURNAL = ".update"


PREVIOUS = ".previous"


FORMATS = (".apk", ".apkm")


DEFAULTS = ("Documents", "Downloads", "Videos", "Music", "Pictures")


# Package metadata replaced by an update. Everything else in config.json (the
# per-app shared-folder settings) belongs to the user and is kept.
METADATA = ("name", "version_name", "version_code", "min_sdk", "signers", "abis", "apks",
            "splits", "sha256", "launchable_activity", "extract_native_libs", "revision")


OBB_NAME = r"(?:main|patch)\.[0-9]+\.{}\.obb"


class Unavailable(ValueError):
    """The configured library cannot be reached or is not the same library."""


class Interrupted(ValueError):
    """A library file replacement was interrupted and must be finished first."""


class CandidatePublicationUncertain(OSError):
    """The candidate name changed but its directory could not be synchronised."""


class InvalidMarker(ValueError):
    """A folder has a library marker that cannot be trusted; never guessed past."""


class Missing(ValueError):
    """The file a launch names is not there (often: its drive is disconnected)."""


def read_json(path):
    regular(path)
    result = json.loads(path.read_text())
    if not isinstance(result, dict) or result.get("schema_version") != 1:
        raise ValueError(f"Unsupported metadata in {path}")
    return result


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_json(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".metadata-", delete=False) as out:
        temp = Path(out.name)
        try:
            out.write((json.dumps(value, indent=4, ensure_ascii=False) + "\n").encode())
            out.flush()
            os.fsync(out.fileno())
            os.replace(temp, path)
            sync_dir(path.parent)
        finally:
            temp.unlink(missing_ok=True)


def exists(path):
    return path.exists() or path.is_symlink()


def real_dir(path):
    if path.is_symlink() or not path.is_dir() or path != path.resolve():
        raise ValueError(f"Expected a real directory at {path}")


def regular(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular file at {path}")


@contextlib.contextmanager
def lock(path, exclusive, wait=0):
    """flock on a directory. WAIT seconds to obtain it; 0 fails at once."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    raise ValueError("Android Library is busy. Close running managed applications and retry.") from exc
                time.sleep(0.2)
        yield
    finally:
        os.close(fd)


def marker_id(root):
    """The identity in ROOT's library marker, or None if ROOT holds no valid
    library (missing, an empty mount point, or a damaged marker)."""
    try:
        real_dir(root)
        value = read_json(root / MARKER).get("id")
    except (OSError, ValueError):
        return None
    return value if isinstance(value, str) and value else None


def check_marker(root):
    """The identity of the library at ROOT, from its marker. The marker must
    be a regular file in a real folder of this user's, holding a library
    identity; anything else raises InvalidMarker. Never changes anything."""
    marker = root / MARKER
    try:
        real_dir(root)
        if os.lstat(root).st_uid != os.getuid():
            raise ValueError("the library folder belongs to another user")
        value = read_json(marker).get("id")
        if not isinstance(value, str) or not value:
            raise ValueError("it has no library identity")
    except (OSError, ValueError) as exc:
        raise InvalidMarker(f"Invalid Android Library marker {marker}: {exc}. Nothing was changed. Restore the "
                            "library from a backup, or start a copy of the game kept outside it.") from exc
    return value


def recognise(target):
    """(root, package) when TARGET, the file a launch names, is a library
    app's APK: ROOT/PACKAGE/PACKAGE.apk or .apkm, where ROOT holds a library
    marker. None for any other launch. The launch's own target decides, so
    no settings are read. Raises InvalidMarker for a damaged marker, and
    Missing when an APK named by an absolute path is not there."""
    if not target:
        return None
    raw = Path(os.path.abspath(target))
    if raw.suffix.lower() in FORMATS and os.path.isabs(target) and not os.path.lexists(raw):
        raise Missing(f"The game file is missing: {raw}. If it is on a removable drive or memory card, "
                      "reconnect it, then start the game again. Nothing was changed.")
    real = Path(os.path.realpath(raw))
    # The real location first: a library reached through a linked folder
    # (such as /home on some systems) is still that library.
    for path in dict.fromkeys((real, raw)):
        root, package = path.parent.parent, path.parent.name
        if os.path.lexists(root / MARKER):
            check_marker(root)
            if PACKAGE.fullmatch(package) and path.name in (package + FORMATS[0], package + FORMATS[1]):
                return root, package
            return None
    # A library app's files without the library's marker: never launched as
    # an ordinary APK, which would start a second profile beside the
    # library's.
    for path in dict.fromkeys((real, raw)):
        package = path.parent.name
        if (PACKAGE.fullmatch(package) and path.name in (package + FORMATS[0], package + FORMATS[1])
                and os.path.lexists(path.parent / "config.json")):
            raise InvalidMarker(f"{path.parent.parent} holds Android Library apps but no library marker "
                                f"({MARKER}). Nothing was changed. If the library was moved or copied, move "
                                "it back or restore its marker from a backup.")
    return None


def is_app_entry(directory):
    """Whether DIRECTORY, named like a package, holds a library app, possibly
    damaged or interrupted, rather than unrelated files. It does if it holds
    the package's APK or APKM, a library transaction (.update, .candidate or
    .previous), or a config.json that is unreadable or that names this
    package. Files, symbolic links and unrelated folders whose names merely
    look like a package ("notes.txt", "com.example.backup") are ignored."""
    if directory.is_symlink() or not directory.is_dir() or not PACKAGE.fullmatch(directory.name):
        return False
    if any(exists(directory / name) for name in
           (directory.name + FORMATS[0], directory.name + FORMATS[1], JOURNAL, CANDIDATE, PREVIOUS)):
        return True
    config = directory / "config.json"
    if not exists(config):
        return False
    try:
        regular(config)
        value = json.loads(config.read_text())
    except (ValueError, OSError):
        return True
    return isinstance(value, dict) and value.get("package") == directory.name


def app_entries(root):
    """The library's app directories, by name, for listings."""
    return [directory for directory in sorted(root.iterdir()) if is_app_entry(directory)]


def sha256(path):
    """SHA-256 of PATH, read in 1 MiB chunks. Not hashlib.file_digest: that
    needs Python 3.11, and Lepton supports Python 3.9 (see README.md)."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_file(source, target):
    with source.open("rb") as src, target.open("xb") as out:
        shutil.copyfileobj(src, out)
        out.flush()
        os.fsync(out.fileno())


def obb_files(paths, package):
    name = re.compile(OBB_NAME.format(re.escape(package)))
    result = {}
    for path in paths:
        path = path.expanduser().absolute()
        regular(path)
        if not name.fullmatch(path.name) or path.name in result:
            raise ValueError(f"Invalid or duplicate OBB filename for {package}: {path.name}")
        result[path.name] = path
    return result


def check_metadata(config, package, what):
    """Raise unless CONFIG holds usable metadata for PACKAGE."""
    def digest(value):
        return isinstance(value, str) and DIGEST.fullmatch(value)

    signers = config.get("signers")
    apks = config.get("apks")
    checks = {
        "package": config.get("package") == package,
        "format": config.get("format") in FORMATS,
        "name": isinstance(config.get("name"), str),
        "version_name": isinstance(config.get("version_name"), str),
        "version_code": type(config.get("version_code")) is int and LONG_MIN <= config["version_code"] <= LONG_MAX,
        "sha256": digest(config.get("sha256")),
        "revision": isinstance(config.get("revision"), str) and bool(config["revision"]),
        # None: no host signature check was available.
        "signers": signers is None or (isinstance(signers, list) and bool(signers) and all(map(digest, signers))),
        "apks": isinstance(apks, dict) and "base.apk" in apks and all(map(digest, apks.values())),
    }
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        raise ValueError(f"Invalid {what} for {package} ({', '.join(failed)})")
    return config


def load_app(root, package, verify=False):
    if not PACKAGE.fullmatch(package):
        raise ValueError(f"Invalid Android package: {package}")
    directory = root / package
    real_dir(directory)
    if exists(directory / JOURNAL):
        raise Interrupted(f"Interrupted library update for {package}. Launching the game finishes it (or run "
                          f"leptron library repair {package}).")
    config = check_metadata(read_json(directory / "config.json"), package, "application metadata")
    apk = directory / (package + config["format"])
    regular(apk)
    if verify and sha256(apk) != config["sha256"]:
        raise ValueError(f"APK contents differ from library metadata: {apk}")
    return directory, config, apk


def load_candidate(directory, config, verify=False):
    """The staged update, or None: {"config", "apk", "rejected"}."""
    stage = directory / CANDIDATE
    if not exists(stage):
        return None
    real_dir(stage)
    candidate = check_metadata(read_json(stage / "config.json"), directory.name, "staged update")
    if candidate["format"] != config["format"]:
        raise ValueError("Staged update changes between APK and APKM")
    apk = stage / (directory.name + config["format"])
    regular(apk)
    if verify and sha256(apk) != candidate["sha256"]:
        raise ValueError(f"Staged APK contents differ from its metadata: {apk}")
    rejected = read_json(stage / "rejected.json") if exists(stage / "rejected.json") else None
    return {"config": candidate, "apk": apk, "rejected": rejected}


def default_share(item):
    if not isinstance(item, str):
        return False
    name, separator, mode = item.partition(":")
    return name in DEFAULTS and (not separator or mode in {"ro", "rw"})


def custom_share(item):
    if not isinstance(item, dict):
        return False
    name, path, ro = item.get("name"), item.get("path"), item.get("read_only")
    return (isinstance(name, str) and bool(name) and not any(char in name for char in "=,/:") and
            isinstance(path, str) and path.startswith("/") and "," not in path and type(ro) is bool and
            not any(ord(char) < 32 or ord(char) == 127 for char in name + path))


def share_config(config):
    """Read and validate a Library app's shared-folder settings."""
    settings = config.get("shared_folders", {})
    if not isinstance(settings, dict):
        raise ValueError("Invalid shared-folder configuration")
    defaults = settings.get("defaults")
    custom = settings.get("custom", [])
    if defaults is not None and (not isinstance(defaults, list) or not all(map(default_share, defaults))):
        raise ValueError("Invalid shared-folder defaults")
    if not isinstance(custom, list) or not all(map(custom_share, custom)):
        raise ValueError("Invalid custom shared folder")
    return settings


def sharing(config):
    """Render the app's saved Shared Folders as a Runtime launch option."""
    settings = share_config(config)
    defaults = settings.get("defaults")
    custom = settings.get("custom", [])
    items = [] if defaults is None else list(defaults) or ["none"]   # a copy: never the saved list
    items += [f"{item['name']}={item['path']}:{'ro' if item['read_only'] else 'rw'}" for item in custom]
    return ",".join(items) if items else None


def discard_dir(directory, name):
    """Move NAME out of the way atomically, then delete it."""
    path = directory / name
    if not exists(path):
        return
    check_unmounted_tree(path)
    trash = directory / f".discarded-{uuid.uuid4().hex}"
    os.rename(path, trash)
    sync_dir(directory)
    shutil.rmtree(trash)


def publish_candidate(staged, destination):
    """Publish a durable stage, preserving the old candidate during replacement."""
    if not exists(destination):
        os.rename(staged, destination)
    else:
        real_dir(destination)
        check_unmounted_tree(destination)
        # Exchange the directory names in one filesystem operation. A
        # filesystem without exchange support keeps the existing candidate.
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is None:
            raise ValueError("Atomic candidate replacement is unavailable on this system.")
        rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        if rename(-100, os.fsencode(staged), -100, os.fsencode(destination), 2):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(destination))
    try:
        sync_dir(destination.parent)
        if staged.parent != destination.parent:
            sync_dir(staged.parent)
    except OSError as exc:
        raise CandidatePublicationUncertain(
            f"Candidate publication could not be synchronised. Any prior candidate remains at {staged}.") from exc


def check_unmounted_tree(path):
    """Refuse to move or discard a tree containing a Linux mount."""
    for line in Path("/proc/self/mountinfo").read_text(errors="surrogateescape").splitlines():
        fields = line.split()
        if len(fields) > 4:
            mount = Path(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4]))
            if mount == path or path in mount.parents:
                raise ValueError(f"The Library transaction contains a mounted path: {mount}")


def require_signer_continuity(current, incoming):
    """Protect a known signer even when no Android predecessor is installed."""
    if current.get("signers") and not incoming.get("signers"):
        raise ValueError("A verified signer is recorded for the current APK. Verify the incoming APK first.")
    if current.get("signers") and set(current["signers"]) != set(incoming["signers"]):
        raise ValueError("Verified signing certificates differ. Signer rotation is unsupported.")


def with_catalogue_name(config, name):
    metadata = config.get("display_metadata", {"schema_version": 1})
    if not isinstance(metadata, dict) or metadata.get("schema_version") != 1:
        raise ValueError("Unknown display metadata schema. Use a compatible Library manager.")
    record = metadata.get("name")
    evidence = dict(record) if isinstance(record, dict) else {}
    return dict(config, name=name, display_metadata=dict(metadata, name=dict(evidence, source="user", value=name)))


def merge_revision(old, incoming):
    """Publish package fields while keeping catalogue choices and unknown settings."""
    result = {**old, **{key: incoming.get(key) for key in METADATA}}
    before = old.get("display_metadata")
    after = incoming.get("display_metadata")
    known_before = isinstance(before, dict) and before.get("schema_version") == 1
    known_after = (isinstance(after, dict) and after.get("schema_version") == 1 and
                   after.get("apk_sha256") == incoming["sha256"])
    source = before.get("name") if known_before else None
    kind = source.get("source") if isinstance(source, dict) else None
    automatic = (isinstance(kind, str) and (kind in ("literal", "base", "package", "unresolved") or kind.startswith("split:"))
                 and source.get("value") == old.get("name") and
                 source.get("apk_sha256", before.get("apk_sha256")) == old["sha256"])
    override = (isinstance(source, dict) and source.get("source") == "user" and
                isinstance(source.get("value"), str) and bool(source["value"]))
    if override:
        result["name"] = source["value"]
    elif not automatic:
        result["name"] = old["name"]
    if "display_metadata" not in old or known_before:
        merged = dict(before) if known_before else {}
        for key in ("name", "version_name", "launcher_label", "apk_sha256", "locale", "extractor"):
            merged.pop(key, None)
        if known_after:
            merged.update(after)
        if override:
            merged["name"] = source
        elif not automatic:
            merged.pop("name", None)
        if merged:
            result["display_metadata"] = merged
        else:
            result.pop("display_metadata", None)
    evidence = incoming.get("signature_evidence")
    if isinstance(evidence, dict) and evidence.get("apk_sha256") == incoming["sha256"]:
        old_evidence = old.get("signature_evidence")
        if "signature_evidence" not in old or isinstance(old_evidence, dict) and old_evidence.get("schema_version") == 1:
            result["signature_evidence"] = {**(old_evidence or {}), **evidence}
    elif isinstance(result.get("signature_evidence"), dict) and result["signature_evidence"].get("schema_version") == 1:
        result.pop("signature_evidence")
    if incoming.get("import_sha256"):
        result["import_sha256"] = incoming["import_sha256"]
    elif old.get("sha256") != incoming.get("sha256"):
        result.pop("import_sha256", None)
    return result


def commit_update(directory):
    """Finish the replacement journalled in .update. Idempotent: rerun after an
    interruption at any point. The journal's config.json holds the incoming
    metadata. The app's settings come from the active config.json."""
    pending = directory / JOURNAL
    real_dir(pending)
    check_unmounted_tree(pending)
    package = directory.name
    incoming = check_metadata(read_json(pending / "config.json"), package, "pending update")
    old = read_json(directory / "config.json")
    if old.get("package") != package or old.get("format") != incoming["format"]:
        raise ValueError("Pending update does not match the active library metadata")
    apk = directory / (package + incoming["format"])
    regular(apk)
    staged = pending / apk.name
    if exists(staged):
        regular(staged)
        if sha256(staged) != incoming["sha256"]:
            raise ValueError("Staged APK contents changed")
        if sha256(apk) != old["sha256"]:
            raise ValueError("Active APK no longer matches the previous library metadata")
    elif sha256(apk) != incoming["sha256"]:
        raise ValueError("Missing staged APK and active APK does not match the pending update")
    obb = directory / "obb"
    real_dir(obb)
    additions = {}
    for name, digest in incoming.get("pending_obb", {}).items():
        if not re.fullmatch(OBB_NAME.format(re.escape(package)), name):
            raise ValueError("Unsafe pending OBB name")
        src, dst = pending / name, obb / name
        if exists(dst):
            regular(dst)
            if sha256(dst) != digest:
                raise ValueError(f"Existing OBB differs: {dst}")
        else:
            regular(src)
            if sha256(src) != digest:
                raise ValueError(f"Staged OBB contents changed: {src}")
            additions[src] = dst
    for src, dst in additions.items():
        os.replace(src, dst)
        sync_dir(obb)
    if exists(staged):
        backup = directory / PREVIOUS
        backup.mkdir(mode=0o700, exist_ok=True)
        real_dir(backup)
        backup_stage = pending / "previous"
        backup_stage.unlink(missing_ok=True)
        copy_file(apk, backup_stage)
        os.replace(backup_stage, backup / apk.name)
        atomic_json(backup / "config.json", old)
        os.replace(staged, apk)
        sync_dir(directory)
        sync_dir(pending)
    atomic_json(directory / "config.json", merge_revision(old, incoming))
    # Rename the journal out of the critical path before deleting its contents.
    discard_dir(directory, JOURNAL)


def journal(directory, name):
    """Turn the staging directory NAME into the .update journal, then commit."""
    os.rename(directory / name, directory / JOURNAL)
    sync_dir(directory)
    commit_update(directory)


def promote_candidate(directory):
    """Make the staged update the active APK once Android has accepted it.
    The replaced APK is kept in .previous."""
    stage = directory / CANDIDATE
    (stage / "rejected.json").unlink(missing_ok=True)
    journal(directory, CANDIDATE)


def reject_candidate(directory, revision, error):
    stage = directory / CANDIDATE
    candidate = read_json(stage / "config.json")
    if candidate.get("revision") == revision:
        atomic_json(stage / "rejected.json", {"schema_version": 1, "revision": revision, "error": error,
                                              "time": int(time.time())})


def finish_interrupted(root, package, wait=600):
    """Finish an interrupted library file transaction (.update) of PACKAGE,
    as leptron recover does, before the app is read. The app's own lock keeps
    a second launch of it waiting; commit_update is idempotent."""
    if not PACKAGE.fullmatch(package):
        raise ValueError(f"Invalid Android package: {package}")
    directory = root / package
    if not exists(directory / JOURNAL):
        return False
    real_dir(directory)
    with lock(directory, True, wait=wait):
        if not exists(directory / JOURNAL):
            return False
        commit_update(directory)
    print(f"Finished an interrupted library update for {package}", file=sys.stderr)
    return True


def check_launch_target(root, config, candidate, environment=None):
    """Revalidate independent launch intent while the caller holds the Library lock."""
    environment = os.environ if environment is None else environment
    identity = check_marker(root)
    checked_candidate = candidate["config"]["revision"] if candidate and not candidate["rejected"] else ""
    if (environment.get("LEPTON_EXPECT_LIBRARY", identity) != identity
            or environment.get("LEPTON_EXPECT_REVISION", config["revision"]) != config["revision"]
            or environment.get("LEPTON_EXPECT_CANDIDATE", checked_candidate) != checked_candidate):
        raise ValueError("The selected Library or launch revision changed. Review the app again.")


# Per-app launch switches the Library saves (Leptron's Launcher sets them),
# each applied as its launch option. A launch option the person sets wins.
LAUNCH_SETTINGS = {"video_hwaccel": "LEPTON_VIDEO_HWACCEL", "gamepad_hotplug": "LEPTON_GAMEPAD_HOTPLUG"}


def launch_settings(config):
    """The app's saved launch switches as "NAME=true|false" options, leaving
    out any the launch sets itself. A value that is not true or false is
    ignored: a damaged switch never stops a launch."""
    saved = config.get("launch_settings")
    saved = saved if isinstance(saved, dict) else {}
    return [f"{name}={'true' if saved[key] else 'false'}" for key, name in LAUNCH_SETTINGS.items()
            if type(saved.get(key)) is bool and name not in os.environ]


def runtime_app(root, target):
    """For a launch of TARGET: None if it is not a library APK, else the saved
    shared-folder option, the app directory, the OBB directory, the
    launcher activity of the version this launch installs and the saved
    launch switches (launch_settings)."""
    raw = Path(os.path.abspath(target))
    path = raw.resolve()
    if raw.parent.parent == root and raw != path:
        raise ValueError(f"Managed APK path must contain real files and directories: {raw}")
    if path.parent.parent != root or path.suffix not in FORMATS:
        return None
    if "LEPTON_EXPECT_REVISION" not in os.environ:
        finish_interrupted(root, path.parent.name)
    directory, config, apk = load_app(root, path.parent.name, verify=True)
    if apk != path:
        raise ValueError(f"Expected the managed APK at {apk}")
    value = None if "LEPTON_SHARED_FOLDERS" in os.environ else sharing(config)
    obb = directory / "obb"
    real_dir(obb)
    # A read-only bind of OBB assets is separate from optional shared folders.
    for entry in obb.iterdir():
        regular(entry)
        obb_files([entry], config["package"])
    candidate = load_candidate(directory, config)
    check_launch_target(root, config, candidate)
    target_config = candidate["config"] if candidate and not candidate["rejected"] else config
    return (value, str(directory), str(obb) if any(obb.iterdir()) else "",
            target_config.get("launchable_activity") or "", launch_settings(config))


def profile_key(baked):
    return hashlib.sha256(os.fsencode(baked)).hexdigest()


def restore_previous(directory, config, apk, dry_run):
    """Make the APK kept in .previous the active library APK again. Android
    profiles that already installed a newer version keep it."""
    backup = directory / PREVIOUS
    real_dir(backup)
    previous = check_metadata(read_json(backup / "config.json"), directory.name, "previous APK metadata")
    source = backup / apk.name
    regular(source)
    if sha256(source) != previous["sha256"] or previous["format"] != config["format"]:
        raise ValueError("Previous APK or metadata is invalid")
    if not dry_run:
        stage = Path(tempfile.mkdtemp(prefix=".restore-", dir=directory))
        copy_file(source, stage / apk.name)
        atomic_json(stage / "config.json", {**{key: previous.get(key) for key in METADATA},
                                            "schema_version": 1, "package": directory.name,
                                            "format": config["format"]})
        journal(directory, stage.name)
    return previous


def profile_receipts(directory):
    index = directory / ".profiles"
    if not exists(index):
        return []
    real_dir(index)
    return [read_json(path) for path in sorted(index.glob("*.json"))]


def selected_apkm_names(names):
    abi_names = {f"split_config.{abi}.apk": abi for abi in ("arm64_v8a", "armeabi_v7a", "x86", "x86_64")}
    present = {abi_names[name] for name in names if name in abi_names}
    chosen = next((abi for abi in ("x86_64", "arm64_v8a") if abi in present), None)
    return {name for name in names if name not in abi_names or abi_names[name] == chosen}, chosen


