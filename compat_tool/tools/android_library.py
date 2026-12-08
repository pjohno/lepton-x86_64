# SPDX-License-Identifier: MIT
"""Host-side Android Library storage, package metadata and update staging.

Library layout (compat_tool/android-library.md describes the design):

  ROOT/.lepton-library.json       identity marker, matched against the settings
  ROOT/Container Storage/         common folder shared with every profile
  ROOT/PACKAGE/
      PACKAGE.apk | PACKAGE.apkm  active APK: the stable Steam shortcut target
      config.json                 active metadata and per-app settings
      obb/                        versioned OBB files, mounted read-only
      .candidate/                 staged update Android has not yet accepted
      .previous/                  APK replaced by the most recent promotion
      .update/                    journal of an unfinished file replacement
      .profiles/                  one receipt per Android profile

Android's package manager is authoritative for signatures, signing-key
rotation, replacement and downgrades. A staged update becomes the active APK
only after Android has installed it in a profile, so the active APK is always
a version Android accepted (or the original import).
"""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
import zlib

TOOLS = Path(__file__).resolve().parent
PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")
DIGEST = re.compile(r"[a-f0-9]{64}")
SIGNER = re.compile(r"(?im)^Signer (?:#\d+|\(minSdkVersion=[^\r\n]+\)) certificate SHA-256 digest: ([a-f0-9]{64})[ \t]*$")
STORAGE = "Container Storage"
# leptron run's Android profiles: ROOT/compatdata/PACKAGE. Reserved: it is
# not an app (no package name), and never deleted as a whole.
PROFILES = "compatdata"
MARKER = ".lepton-library.json"
CANDIDATE = ".candidate"
JOURNAL = ".update"
PREVIOUS = ".previous"
FORMATS = (".apk", ".apkm")
IMPORT_FORMATS = FORMATS + (".xapk",)
MAX_ARCHIVE_BYTES = 8 * 1024 ** 3
MAX_ARCHIVE_ENTRY = 4 * 1024 ** 3
# Members of one APK. Large commercial apps ship tens of thousands of resource
# files (CapCut 20.5.0's base.apk has 19,046), and APKs may use ZIP64 to exceed
# 65,535. The byte, ratio and path checks bound each member, so this only
# bounds the work per APK.
MAX_APK_ENTRIES = 100000
# Members of an APKM/XAPK envelope: split APKs, OBBs, icons and metadata only.
MAX_CONTAINER_ENTRIES = 10000
# Python's zipfile reads the whole central directory into memory before the
# member count can be checked. Refuse larger directories from the end record:
# 64 MiB holds MAX_APK_ENTRIES members with names averaging over 600 bytes.
MAX_CENTRAL_DIRECTORY = 64 * 1024 ** 2
DEFAULTS = ("Documents", "Downloads", "Videos", "Music", "Pictures")
LONG_MIN, LONG_MAX = -(1 << 63), (1 << 63) - 1
# Package metadata replaced by an update. Everything else in config.json (the
# per-app shared-folder settings) belongs to the user and is kept.
METADATA = ("name", "version_name", "version_code", "min_sdk", "signers", "abis", "apks",
            "splits", "sha256", "launchable_activity", "extract_native_libs", "revision")
OBB_NAME = r"(?:main|patch)\.[0-9]+\.{}\.obb"


class Unavailable(ValueError):
    """The configured library cannot be reached or is not the same library."""


class Interrupted(ValueError):
    """A library file replacement was interrupted and must be finished first."""


def origin_name(config):
    origin = config.get('origin')
    if isinstance(origin, dict):
        return origin.get('type') or 'manual'
    return origin if isinstance(origin, str) and origin else 'manual'


def settings_path():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "lepton-x86_64/android-library.json"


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


def safe_path(path):
    if any(ord(char) < 32 or ord(char) == 127 or char in ',:"\\' for char in str(path)):
        raise ValueError(f"Unsupported character in path: {path}")


def overlap(first, second):
    return first == second or first in second.parents or second in first.parents


def validate_root(path):
    safe_path(path)
    protected = [
        settings_path().parent.resolve(),
        (Path.home() / ".local/share/Steam").resolve(),
        (Path.home() / ".steam/root").resolve(),
        (Path.home() / ".local/share/lepton").resolve(),
        (Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "lepton-compat-data").resolve(),
        TOOLS.parent.parent,
    ]
    if any(overlap(path, other) for other in protected):
        raise ValueError(f"Library location overlaps protected data: {path}")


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


# Library location -----------------------------------------------------------

def configured():
    """(root, settings) from the user's configuration, without checking that
    the library is reachable. None when no library is configured."""
    conf = settings_path()
    if not exists(conf):
        return None
    settings = read_json(conf)
    if not isinstance(settings.get("path"), str) or not isinstance(settings.get("id"), str):
        raise ValueError(f"Invalid Android Library configuration in {conf}")
    root = Path(settings["path"])
    validate_root(root)
    return root, settings


def check_available(root, settings):
    """Raise Unavailable unless ROOT is the configured library, on a connected
    drive. Never creates anything."""
    try:
        real_dir(root)
        real_dir(root / STORAGE)
        if read_json(root / MARKER)["id"] != settings["id"]:
            raise ValueError("library identity changed")
    except (ValueError, OSError) as exc:
        raise Unavailable(f"Android Library unavailable at {root}. Reconnect its drive or restore the "
                          f"directory, or run leptron forget to stop using it. ({exc})") from exc


def library():
    """The configured, available library root; None if none is configured."""
    found = configured()
    if found is None:
        return None
    check_available(*found)
    return found[0]


# Filesystems that cannot hold a library: no hard links (the marker is
# created with one, so it never replaces another) and no Unix permissions
# (the library keeps its own files private). fuseblk is how ntfs-3g and
# exfat-fuse appear.
UNSUPPORTED_FILESYSTEMS = {"vfat": "FAT32", "msdos": "FAT", "fat": "FAT", "exfat": "exFAT", "ntfs": "NTFS",
                           "ntfs3": "NTFS", "fuseblk": "NTFS or exFAT"}
FILESYSTEM_ADVICE = ("The Android Library needs a Linux filesystem such as ext4 or btrfs, because it uses hard "
                     "links and Unix permissions. Choose a location on such a drive, or reformat the card as "
                     "ext4 (on a Steam Deck: Settings > System > Format SD card), which erases it.")


def mount_table():
    # LEPTON_MOUNTINFO lets the tests describe drives without mounting any.
    return os.environ.get("LEPTON_MOUNTINFO") or "/proc/self/mountinfo"


def mount_of(path, mountinfo=None):
    """(mount point, filesystem type) of the mount that holds PATH (or its
    nearest existing parent), from MOUNTINFO; (None, None) if it cannot be
    read."""
    probe = Path(os.path.abspath(path))
    while not os.path.lexists(probe) and probe != probe.parent:
        probe = probe.parent
    probe = probe.resolve()
    best, kind = None, None
    try:
        with open(mountinfo or mount_table(), encoding="utf-8", errors="surrogateescape") as mounts:
            for line in mounts:
                fields, _, rest = line.partition(" - ")
                fields, rest = fields.split(), rest.split()
                if len(fields) < 5 or not rest:
                    continue
                point = Path(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4]))
                if (point == probe or point in probe.parents) and (best is None or len(point.parts) >= len(best.parts)):
                    best, kind = point, rest[0]
    except OSError:
        return None, None
    return best, kind


def mount_filesystem(path, mountinfo=None):
    """The filesystem type of the mount that holds PATH; None if unknown."""
    return mount_of(path, mountinfo)[1]


class MountRoot(ValueError):
    """A new library was requested at the top of a mounted filesystem."""

    def __init__(self, path):
        self.path = path
        self.suggestion = path / "Android_Library"
        super().__init__(
            f"{path} is the top folder of a drive or partition. The Android Library must be in a folder of "
            f"its own on it, so that it never mixes with the drive's other files. Nothing was changed. Use "
            f"a folder inside it, for example:\n  leptron init --path \"{self.suggestion}\"")


def is_mount_root(path):
    return exists(path) and mount_of(path)[0] == Path(path).resolve()


def check_filesystem(path):
    kind = mount_filesystem(path)
    if kind in UNSUPPORTED_FILESYSTEMS:
        raise ValueError(f"{path} is on a {UNSUPPORTED_FILESYSTEMS[kind]} filesystem ({kind}). "
                         f"{FILESYSTEM_ADVICE} Nothing was changed.")


def location_state(path):
    """What is at a proposed library location: "missing", "empty", "library"
    (a valid library marker) or "occupied" (other files, no marker). Reads
    only. A damaged marker is an error: it is never replaced."""
    if not exists(path):
        return "missing"
    real_dir(path)
    marker = path / MARKER
    if exists(marker):
        try:
            state = read_json(marker)
            if not isinstance(state.get("id"), str) or not state["id"]:
                raise ValueError("it has no library identity")
            real_dir(path / STORAGE)
        except (ValueError, OSError) as exc:
            raise ValueError(f"{path} has a damaged or incomplete Android Library marker ({MARKER}): {exc}. "
                             "Nothing was changed. Restore the library from a backup, or choose another "
                             "location.") from exc
        return "library"
    with os.scandir(path) as entries:
        return "occupied" if any(True for _ in entries) else "empty"


class NeedsConfirmation(ValueError):
    """The location already holds other files; initialising there needs consent."""

    def __init__(self, path):
        with os.scandir(path) as entries:
            names = sorted(entry.name for entry in entries)
        shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
        self.path = path
        super().__init__(
            f"{path} already contains files and is not an Android Library ({len(names)} item(s): {shown}). "
            f"Initialising it adds {MARKER} and a \"{STORAGE}\" folder that every Android app can read and "
            "write; existing files are not moved, changed or deleted.")


def initialize(path, dry_run=False, allow_existing_files=False):
    """Create or adopt the library at PATH and remember it. An existing
    library is adopted unchanged. A directory holding other files raises
    NeedsConfirmation unless ALLOW_EXISTING_FILES; nothing is changed then.
    Only the directory itself, the marker and Container Storage are ever
    created, so existing files are never deleted, replaced or moved."""
    path = Path(os.path.abspath(path.expanduser()))
    validate_root(path)
    if path != path.resolve() or path.is_symlink():
        raise ValueError(f"Library location must use real directories: {path}")
    check_filesystem(path)
    conf = settings_path()

    def check_location():
        state = location_state(path)
        # An existing library is still adopted there, so its data stays
        # reachable; only a new one is refused, whatever --yes says.
        if state != "library" and is_mount_root(path):
            raise MountRoot(path)
        if state == "occupied" and not allow_existing_files:
            raise NeedsConfirmation(path)
        return state

    if dry_run:
        found = configured()
        if found is None or found[0] != path:
            check_location()
        return path
    conf.parent.mkdir(parents=True, exist_ok=True)
    with lock(conf.parent, True):
        found = configured()
        if found is not None:
            if found[0] != path:
                raise ValueError(f"Library already configured at {found[0]}. Run leptron forget first "
                                 "to use another location; no files are deleted.")
            check_available(*found)
            return path
        created = []
        try:
            if check_location() == "missing":
                # Only the library directory itself is created, so a mistyped
                # path or a disconnected drive does not produce a chain of
                # directories.
                if not path.parent.is_dir():
                    raise ValueError(f"Parent directory does not exist: {path.parent}. Connect the drive or "
                                     "create it first.")
                path.mkdir(mode=0o700)
                created.append(path)
            real_dir(path)
            with lock(path, True):
                # Checked again now that no other leptron can change it.
                if check_location() == "library":
                    state = read_json(path / MARKER)
                else:
                    if not exists(path / STORAGE):
                        (path / STORAGE).mkdir(mode=0o700)
                        created.append(path / STORAGE)
                    real_dir(path / STORAGE)
                    state = {"schema_version": 1, "id": uuid.uuid4().hex}
                    marker = path / MARKER
                    # Never replaces a marker: link fails if one appeared.
                    with tempfile.NamedTemporaryFile(dir=path, prefix=".metadata-") as out:
                        out.write((json.dumps(state, indent=4) + "\n").encode())
                        out.flush()
                        os.fsync(out.fileno())
                        try:
                            os.link(out.name, marker)
                        except FileExistsError:
                            raise
                        except OSError as exc:
                            # A filesystem the check above did not recognise.
                            raise ValueError(f"Cannot create the library marker in {path}: {exc.strerror}. "
                                             f"{FILESYSTEM_ADVICE} Nothing was left behind.") from exc
                    created.append(marker)
                    sync_dir(path)
                atomic_json(conf, dict(state, path=str(path)))
                remember(state["id"], path)
        except BaseException:
            # Undo only what this call created, and only while it is still
            # empty: files that were already there are never touched.
            for item in reversed(created):
                with contextlib.suppress(OSError):
                    item.unlink() if item.name == MARKER else item.rmdir()
            raise
    return path


def forget():
    """Remove the library association. Library files and profiles are kept,
    and the library stays in the list of known libraries."""
    conf = settings_path()
    found = configured()
    if found is None:
        return None
    with lock(conf.parent, True):
        conf.unlink()
        sync_dir(conf.parent)
    return found[0]


# Libraries used before ----------------------------------------------------
# Every library this user configured, by identity, including forgotten ones,
# so profiles can name their library while its drive is disconnected and an
# old library (for example one at the top of an SD card) can be found again.

def known_path():
    return settings_path().with_name("android-libraries.json")


def known_libraries():
    """{library id: path} of every library configured before. Never fails."""
    try:
        libraries = read_json(known_path()).get("libraries")
    except (OSError, ValueError):
        return {}
    if not isinstance(libraries, dict):
        return {}
    return {key: value["path"] for key, value in libraries.items()
            if isinstance(key, str) and isinstance(value, dict) and isinstance(value.get("path"), str)}


def remember(library_id, path, keep=True):
    """Record (or with KEEP false drop) a known library. The caller holds the
    configuration lock. A failure here never fails the caller."""
    with contextlib.suppress(OSError, ValueError):
        libraries = {key: {"path": value} for key, value in known_libraries().items()}
        if keep:
            libraries[library_id] = {"path": str(path)}
        else:
            libraries.pop(library_id, None)
        atomic_json(known_path(), {"schema_version": 1, "libraries": libraries})


def marker_id(root):
    """The identity in ROOT's library marker, or None if ROOT holds no valid
    library (missing, an empty mount point, or a damaged marker)."""
    try:
        real_dir(root)
        real_dir(root / STORAGE)
        value = read_json(root / MARKER).get("id")
    except (OSError, ValueError):
        return None
    return value if isinstance(value, str) and value else None


def library_state(library_id, path=None):
    """Where the library LIBRARY_ID is and whether it is connected:
    {"id", "path", "configured", "available"}. PATH is a hint from a profile
    receipt; the configuration and the known libraries come first."""
    found = None
    with contextlib.suppress(ValueError, OSError):
        found = configured()
    is_configured = found is not None and found[1].get("id") == library_id
    location = found[0] if is_configured else known_libraries().get(library_id) or path
    available = location is not None and marker_id(Path(location)) == library_id
    return {"id": library_id, "path": str(location) if location else None, "configured": is_configured,
            "available": available}


# Files ----------------------------------------------------------------------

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


def command(args):
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise ValueError(f"{Path(args[0]).name} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def archive_conflicts(entries, label, *, case_sensitive):
    """Check ZIP paths in the namespace used by their consumer.

    Android resolves APK resources case-sensitively. Import envelopes use the
    stricter portable extraction namespace; that policy must never reach the
    signed APKs stored inside them.
    """
    paths = {}
    for entry in entries:
        name = entry.filename.rstrip('/')
        key = name if case_sensitive else name.casefold()
        if key in paths:
            previous = paths[key]
            if previous.is_dir() != entry.is_dir():
                reason = 'conflicting file/directory paths'
            else:
                reason = 'conflicting normalized paths' if case_sensitive else 'case-insensitive extraction collision'
            raise ValueError(f"{label}: {reason}: {previous.filename!r} and {entry.filename!r}")
        paths[key] = entry
    for key, entry in paths.items():
        parts = key.split('/')
        for index in range(1, len(parts)):
            parent = paths.get('/'.join(parts[:index]))
            if parent is not None and not parent.is_dir():
                qualifier = 'case-sensitive' if case_sensitive else 'case-insensitive extraction'
                raise ValueError(f"{label}: {qualifier} file/directory conflict: "
                                 f"{parent.filename!r} is a file but {entry.filename!r} needs it as a directory")


def archive_entries(archive, label=None, max_entries=None):
    """Validate case-sensitive ZIP/APK contents without rewriting any bytes.

    MAX_ENTRIES defaults to the APK limit; envelopes pass their own."""
    label = label or str(archive.filename or 'archive')
    limit = MAX_APK_ENTRIES if max_entries is None else max_entries
    entries = archive.infolist()
    if len(entries) > limit:
        raise ValueError(f"{label}: archive member limit exceeded at {entries[limit].filename!r} ({len(entries)} > {limit})")
    total = sum(e.file_size for e in entries)
    if total > MAX_ARCHIVE_BYTES:
        subtotal = 0
        for entry in entries:
            subtotal += entry.file_size
            if subtotal > MAX_ARCHIVE_BYTES:
                raise ValueError(f"{label}: total decompression limit exceeded at {entry.filename!r} ({total} > {MAX_ARCHIVE_BYTES} bytes)")
    names = set()
    for entry in entries:
        name = entry.filename.rstrip('/')
        if entry.filename in names:
            raise ValueError(f"{label}: exact duplicate archive entry: {entry.filename!r}")
        names.add(entry.filename)
        reason = None
        if not name:
            reason = 'empty path'
        elif PurePosixPath(name).is_absolute():
            reason = 'absolute path'
        elif any(part in {'', '.', '..'} for part in name.split('/')):
            reason = 'unsafe or traversal path component'
        elif '\\' in name:
            reason = 'backslash in path'
        elif any(ord(char) < 32 or ord(char) == 127 for char in entry.orig_filename):
            reason = 'control character in path'
        elif stat.S_ISLNK(entry.external_attr >> 16):
            reason = 'symbolic link'
        elif stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR):
            reason = 'unsupported archive entry type'
        elif entry.flag_bits & 1:
            reason = 'encrypted entry'
        elif entry.file_size > MAX_ARCHIVE_ENTRY:
            reason = f'entry decompression limit exceeded ({entry.file_size} > {MAX_ARCHIVE_ENTRY} bytes)'
        elif entry.file_size > max(1, entry.compress_size) * 1000:
            reason = f'compression ratio limit exceeded ({entry.file_size} expanded / {entry.compress_size} compressed bytes; maximum 1000)'
        if reason:
            raise ValueError(f"{label}: Unsafe archive entry {entry.filename!r}: {reason}")
    archive_conflicts(entries, label, case_sensitive=True)
    return names


def extraction_entries(archive, label=None):
    """Validate an outer APKM/XAPK envelope for portable, unambiguous extraction."""
    label = label or str(archive.filename or 'archive')
    names = archive_entries(archive, label, MAX_CONTAINER_ENTRIES)
    archive_conflicts(archive.infolist(), label, case_sensitive=False)
    return names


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


# Package metadata -----------------------------------------------------------

def extractor():
    path = os.environ.get("LEPTON_APK_EXTRACTOR") or str(TOOLS.parent / "liblepton/apk_extractor/bin/apk-info-extractor")
    if not os.access(path, os.X_OK):
        raise ValueError(f"The bundled APK metadata reader is missing ({path}). Reinstall the Lepton bundle.")
    return path


def manifest(path):
    """The bundled extractor's JSON description of one APK."""
    try:
        data = json.loads(command([extractor(), "--json", str(path)]))
    except ValueError as exc:
        raise ValueError(f"Cannot read Android package metadata from {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Unexpected metadata for {path.name}; reinstall the Lepton bundle")
    return data


def apksigner():
    """Optional host signature check: LEPTON_APKSIGNER (a path, or none), then
    LEPTON_ANDROID_BUILD_TOOLS/apksigner, then apksigner on PATH."""
    choice = os.environ.get("LEPTON_APKSIGNER", "")
    if choice == "none":
        return None
    if choice:
        candidate = str(Path(choice).expanduser())
    elif os.environ.get("LEPTON_ANDROID_BUILD_TOOLS"):
        candidate = str(Path(os.environ["LEPTON_ANDROID_BUILD_TOOLS"]).expanduser() / "apksigner")
    else:
        return shutil.which("apksigner")
    if not os.access(candidate, os.X_OK):
        raise ValueError(f"apksigner is not executable at {candidate}. Unset LEPTON_APKSIGNER and "
                         "LEPTON_ANDROID_BUILD_TOOLS to leave signature checks to Android.")
    return candidate


def host_signers(path):
    """Verified signing-certificate digests, or None when apksigner is not
    available. Android verifies the signature again on installation."""
    tool = apksigner()
    if tool is None:
        return None
    try:
        output = command([tool, "verify", "--print-certs", str(path)])
    except ValueError as exc:
        raise ValueError(f"apksigner did not verify {path.name}: {exc}. Set LEPTON_APKSIGNER=none to leave "
                         "signature checks to Android.") from exc
    signers = sorted(set(SIGNER.findall(output.lower())))
    if not signers:
        # A changed output format must not pass silently as "unsigned".
        raise ValueError(f"apksigner verified {path.name}, but its output did not list signer digests in "
                         "a known format. Set LEPTON_APKSIGNER=none to leave signature checks to Android.")
    return signers


def android_sdk():
    """API level of the bundled Android image (Android 14 for image-14)."""
    try:
        text = (TOOLS.parent / "images/rootfs/system/build.prop").read_text(errors="replace")
        return int(re.search(r"(?m)^ro\.build\.version\.sdk=([0-9]+)$", text)[1])
    except (OSError, TypeError):
        return 34


def declared_directory(path):
    """(member count, central directory bytes) from the ZIP end record, or None
    when there is none (zipfile then reports the damage). Read before zipfile
    parses the whole central directory; archive_entries() still counts what
    was actually parsed, so an understated end record gains nothing."""
    with open(path, 'rb') as stream:
        size = stream.seek(0, os.SEEK_END)
        tail_size = min(size, 22 + 0xFFFF)  # end record plus the longest comment
        stream.seek(size - tail_size)
        tail = stream.read(tail_size)
        at = tail.rfind(b'PK\x05\x06')
        if at < 0 or len(tail) - at < 22:
            return None
        count, directory = struct.unpack('<HI', tail[at + 10:at + 16])
        if count != 0xFFFF and directory != 0xFFFFFFFF:
            return count, directory
        # ZIP64: the locator just before the end record points to the
        # ZIP64 end record, which holds the 64-bit values.
        locator = tail[at - 20:at] if at >= 20 else b''
        if len(locator) != 20 or locator[:4] != b'PK\x06\x07':
            return count, directory
        offset = struct.unpack('<Q', locator[8:16])[0]
        if offset > size - 56:
            return count, directory
        stream.seek(offset)
        record = stream.read(56)
        if record[:4] != b'PK\x06\x06':
            return count, directory
        return struct.unpack('<QQ', record[32:48])


def open_archive(path, label, max_entries):
    """Open an APK (MAX_APK_ENTRIES) or APKM/XAPK envelope (MAX_CONTAINER_ENTRIES)."""
    try:
        declared = declared_directory(path)
    except OSError as exc:
        raise ValueError(f"{label} cannot be read: {exc}") from exc
    if declared:
        count, directory = declared
        if count > max_entries:
            raise ValueError(f"{label}: archive member limit exceeded ({count} declared > {max_entries})")
        if directory > MAX_CENTRAL_DIRECTORY:
            raise ValueError(f"{label}: central directory limit exceeded ({directory} > {MAX_CENTRAL_DIRECTORY} bytes)")
    try:
        return zipfile.ZipFile(path)
    except (zipfile.BadZipFile, EOFError) as exc:
        raise ValueError(f"{label} is not a complete APK or APKM (damaged or unfinished download?): {exc}") from exc


def apk_metadata(path, label=None):
    label = label or path.name
    with open_archive(path, label, MAX_APK_ENTRIES) as archive:
        names = archive_entries(archive, label, MAX_APK_ENTRIES)
        if "AndroidManifest.xml" not in names:
            raise ValueError(f"{label} has no AndroidManifest.xml")
        try:
            damaged = archive.testzip()
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError) as exc:
            damaged = f"unreadable data ({exc})"
        if damaged is not None:
            raise ValueError(f"{label} is damaged ({damaged}); download it again")
    data = manifest(path)
    package = data.get("package")
    if not isinstance(package, str) or not PACKAGE.fullmatch(package):
        raise ValueError(f"Invalid Android package name in {path.name}: {package!r}")
    code = data.get("long_version_code")
    if type(code) is not int or not LONG_MIN <= code <= LONG_MAX:
        raise ValueError(f"Cannot read the Android version code of {path.name}")
    if data.get("min_sdk_codename"):
        raise ValueError(f"{path.name} targets the preview Android release {data['min_sdk_codename']}")
    return {
        "package": package,
        "name": data.get("label") or package,
        "version_name": data.get("version_name") or "",
        "version_code": code,
        "min_sdk": data.get("min_sdk"),
        "split": data.get("split") or "",
        "abis": data.get("abis") or [],
        "launchable_activity": data.get("launchable_activity"),
        "extract_native_libs": data.get("extract_native_libs"),
        "signers": host_signers(path),
        "sha256": sha256(path),
    }


def inspect(path, suffix, label=None):
    """Metadata for an APK or APKM file, checked for internal consistency."""
    label = label or path.name
    if suffix == ".apk":
        entries = {"base.apk": apk_metadata(path, label)}
    else:
        with open_archive(path, label, MAX_CONTAINER_ENTRIES) as archive, tempfile.TemporaryDirectory() as tmp:
            apks = sorted(name for name in extraction_entries(archive, label) if name.lower().endswith(".apk"))
            if "base.apk" not in apks or any(not re.fullmatch(r"[A-Za-z0-9_.-]+\.apk", name) for name in apks):
                raise ValueError("APKM requires base.apk and flat split APK filenames")
            entries = {}
            for name in apks:
                dest = Path(tmp) / name
                try:
                    with archive.open(name) as src, dest.open("xb") as out:
                        shutil.copyfileobj(src, out)
                except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
                    raise ValueError(f"{label} is damaged ({name}: {exc}); download it again") from exc
                entries[name] = apk_metadata(dest, f"{name} in {label}")
                dest.unlink()
    base = entries["base.apk"]
    if base["split"]:
        raise ValueError("Expected a base APK, not a split")
    split_ids = set()
    for name, entry in entries.items():
        if entry["package"] != base["package"] or entry["version_code"] != base["version_code"]:
            raise ValueError(f"Package or version differs in {name}")
        if entry["signers"] != base["signers"]:
            raise ValueError(f"Verified signers differ in {name}")
        if name != "base.apk":
            if not entry["split"] or entry["split"] in split_ids:
                raise ValueError(f"Missing or duplicate split ID in {name}")
            split_ids.add(entry["split"])
    if base["min_sdk"] is not None and base["min_sdk"] > android_sdk():
        raise ValueError(f"{base['package']} needs Android API {base['min_sdk']}; this Lepton image "
                         f"provides API {android_sdk()}")
    info = {key: base[key] for key in ("package", "name", "version_name", "version_code", "min_sdk",
                                       "signers", "launchable_activity", "extract_native_libs")}
    info.update(format=suffix, sha256=sha256(path),
                abis=sorted({abi for entry in entries.values() for abi in entry["abis"]}),
                apks={name: entry["sha256"] for name, entry in entries.items()},
                splits={name: entry["split"] for name, entry in entries.items() if name != "base.apk"})
    return info


@contextlib.contextmanager
def normalized_import(source):
    """Untrusted XAPK -> deterministic APK/APKM plus validated OBB paths.

    Container manifests are advisory only. Identity/signatures come from APKs.
    No paths from the archive are used as extraction destinations.
    """
    if source.suffix.lower() != '.xapk':
        yield source, []
        return
    regular(source)
    with tempfile.TemporaryDirectory(prefix='leptron-xapk-') as scratch, open_archive(source, source.name, MAX_CONTAINER_ENTRIES) as archive:
        work = Path(scratch)
        names = extraction_entries(archive, source.name)
        apk_names = sorted(n for n in names if n.lower().endswith('.apk'))
        if not apk_names:
            raise ValueError('XAPK contains no APKs')
        apks = []; bases = []
        for i, name in enumerate(apk_names):
            target = work / ('part-' + str(i) + '.apk')
            with archive.open(name) as src, target.open('xb') as out:
                shutil.copyfileobj(src, out, 1 << 20)
            metadata = apk_metadata(target, f'{name} in {source.name}')
            apks.append((target, metadata))
            if not metadata['split']:
                bases.append((target, metadata))
        if len(bases) != 1:
            raise ValueError('XAPK requires exactly one base application')
        base_path, base = bases[0]
        abis = {abi for _, metadata in apks for abi in metadata['abis']}
        if abis and not abis.intersection({'x86_64', 'arm64-v8a'}):
            raise ValueError('XAPK provides only unsupported native ABIs: ' + ', '.join(sorted(abis)) +
                             '. This 64-bit platform requires x86_64 or arm64-v8a (with compatible translation).')
        canonical = {}; split_ids = set()
        for target, metadata in apks:
            if any(metadata[k] != base[k] for k in ('package', 'version_code', 'signers')):
                raise ValueError('XAPK APK package, version or verified signers differ')
            split = metadata['split']
            if split and (not re.fullmatch(r'[A-Za-z0-9_.-]+', split) or split in split_ids):
                raise ValueError('Unsafe or duplicate XAPK split identity')
            split_ids.add(split)
            canonical['split_' + split + '.apk' if split else 'base.apk'] = target
        # Preserve existing APKM identity even when an update has only a base.
        root = library()
        existing = None
        if root and exists(root / base['package']):
            existing = load_app(root, base['package'])[1]['format']
        if len(apks) == 1 and existing != '.apkm':
            result = base_path
        else:
            result = work / 'normalized.apkm'
            with zipfile.ZipFile(result, 'w', compression=zipfile.ZIP_STORED) as output:
                for name, target in sorted(canonical.items()):
                    info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                    info.external_attr = (stat.S_IFREG | 0o644) << 16
                    with output.open(info, 'w', force_zip64=True) as out, target.open('rb') as src:
                        shutil.copyfileobj(src, out, 1 << 20)
        obbs = []; seen = set()
        for name in sorted(names):
            if not name.lower().endswith('.obb'):
                continue
            basename = PurePosixPath(name).name
            allowed = (basename, 'Android/obb/' + base['package'] + '/' + basename,
                       'obb/' + base['package'] + '/' + basename)
            if name not in allowed or basename in seen:
                raise ValueError('Conflicting or unexpected XAPK OBB path: ' + name)
            if not re.fullmatch(OBB_NAME.format(re.escape(base['package'])), basename):
                raise ValueError('XAPK OBB belongs to a different application: ' + name)
            seen.add(basename)
            target = work / basename
            with archive.open(name) as src, target.open('xb') as out:
                shutil.copyfileobj(src, out, 1 << 20)
            obbs.append(target)
        yield result, obbs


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


def load_app(root, package, verify=False):
    if not PACKAGE.fullmatch(package):
        raise ValueError(f"Invalid Android package: {package}")
    directory = root / package
    real_dir(directory)
    if exists(directory / JOURNAL):
        raise Interrupted(f"Interrupted library update for {package}. Run leptron recover {package}.")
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


def sharing(config):
    """The LEPTON_SHARED_FOLDERS value for the app's saved settings, or None
    when the app keeps Lepton's defaults."""
    settings = config.get("shared_folders", {})
    if not isinstance(settings, dict):
        raise ValueError("Invalid shared-folder configuration")
    defaults = settings.get("defaults")
    custom = settings.get("custom", [])
    if defaults is not None and (not isinstance(defaults, list) or not all(map(default_share, defaults))):
        raise ValueError("Invalid shared-folder defaults")
    if not isinstance(custom, list) or not all(map(custom_share, custom)):
        raise ValueError("Invalid custom shared folder")
    items = [] if defaults is None else defaults or ["none"]
    items += [f"{item['name']}={item['path']}:{'ro' if item['read_only'] else 'rw'}" for item in custom]
    return ",".join(items) if items else None


def steam_shortcuts(apk, *, removing=False):
    from lepton_steam import shortcuts_for, steam_running

    if removing and steam_running():
        raise ValueError("Exit Steam before removing library apps. Steam may have unsaved shortcuts.")
    yield from shortcuts_for(apk)


# Library transactions -------------------------------------------------------

def discard_dir(directory, name):
    """Move NAME out of the way atomically, then delete it."""
    path = directory / name
    if not exists(path):
        return
    trash = directory / f".discarded-{uuid.uuid4().hex}"
    os.rename(path, trash)
    sync_dir(directory)
    shutil.rmtree(trash)


def commit_update(directory):
    """Finish the replacement journalled in .update. Idempotent: rerun after an
    interruption at any point. The journal's config.json holds the incoming
    metadata. The app's settings come from the active config.json."""
    pending = directory / JOURNAL
    real_dir(pending)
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
    elif sha256(apk) != incoming["sha256"]:
        raise ValueError("Missing staged APK and active APK does not match the pending update")
    obb = directory / "obb"
    real_dir(obb)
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
            os.replace(src, dst)
            sync_dir(obb)
    if exists(staged):
        if sha256(apk) != old["sha256"]:
            raise ValueError("Active APK no longer matches the previous library metadata")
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
    atomic_json(directory / "config.json", {**old, **{key: incoming.get(key) for key in METADATA}})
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


def relation(old, incoming, candidate=None):
    """How the INCOMING package file relates to the library app OLD and its
    staged update CANDIDATE: "format" (APK vs APKM), "older", "installed"
    (the library APK itself), "staged" (the staged update), "same-version"
    (same version, other contents) or "newer"."""
    if incoming["format"] != old["format"]:
        return "format"
    if incoming["version_code"] < old["version_code"]:
        return "older"
    if incoming["sha256"] == old["sha256"]:
        return "installed"
    if candidate and candidate["config"]["sha256"] == incoming["sha256"]:
        return "staged"
    return "same-version" if incoming["version_code"] == old["version_code"] else "newer"


REFUSALS = {
    "format": "Changing between APK and APKM is unsupported because it changes the Steam target",
    "older": "Android version downgrade refused (library has {old}, incoming {new}). Android does not "
             "downgrade an installed app; the library keeps its current version",
    "same-version": "Same version with different contents; use update --replace-same-version",
}


def refusal(kind, old, incoming):
    return REFUSALS[kind].format(old=old["version_code"], new=incoming["version_code"])


def refuse_replacement(old, incoming, candidate, replace, mode, files):
    """None if the incoming APK may be staged, "unchanged" for a no-op, or
    raise with the reason it is refused."""
    kind = relation(old, incoming)
    if kind in {"format", "older"}:
        raise ValueError(refusal(kind, old, incoming))
    if kind == "installed" and not files:
        if mode == "import" or candidate is None:
            return "unchanged"
        raise ValueError("This is the library's current APK; run leptron discard to drop the staged update")
    if mode == "import":
        raise ValueError("Package already in the library. To replace it, run leptron update FILE.")
    if kind == "same-version" and not replace:
        raise ValueError(refusal(kind, old, incoming))
    return None


def import_token(root, incoming, old=None, candidate=None):
    """Bind an inspected proposal to exact APK bytes and current library state."""
    current=candidate['config'] if candidate else {}
    old=old or {}
    values=[str(root),marker_id(root),incoming['package'],incoming['format'],incoming['sha256'],incoming.get('import_sha256'),old,current]
    return hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()


def check_import_token(expected, root, incoming, old=None, candidate=None):
    if expected is not None and expected!=import_token(root,incoming,old,candidate):
        raise ValueError('The APK or library changed since inspection. Inspect and confirm again; nothing was changed.')


def import_app(root, source, **options):
    source = source.expanduser().absolute()
    if source.suffix.lower() not in IMPORT_FORMATS:
        raise ValueError('Expected an APK, APKM or XAPK file')
    with normalized_import(source) as (normalized, assets):
        return _import_app(root, normalized, **dict(options, obbs=list(options.get('obbs', ())) + assets, source_digest=sha256(source) if source.suffix.lower() == '.xapk' else None))


def _import_app(root, source, *, mode, replace=False, obbs=(), dry_run=False, verbose=True, expected=None, source_digest=None):
    """Import a new app as the active APK, or stage an update for an existing
    one. Returns (directory, metadata, path, staged)."""
    source = source.expanduser().absolute()
    regular(source)
    suffix = source.suffix.lower()
    if suffix not in FORMATS:
        raise ValueError("Expected an APK or APKM file")
    root_lock=contextlib.nullcontext() if dry_run and not os.path.lexists(root) else lock(root,not dry_run)
    with root_lock, tempfile.TemporaryDirectory(
            prefix=".import-", dir=None if dry_run else root) as scratch:
        stage = Path(scratch)
        candidate_file = stage / ("candidate" + suffix)
        copy_file(source, candidate_file)
        incoming = inspect(candidate_file, suffix, source.name)
        if source_digest:
            incoming['import_sha256'] = source_digest
        package = incoming["package"]
        files = obb_files(obbs, package)
        directory = root / package
        apk = directory / (package + suffix)
        staged = stage / apk.name
        candidate_file.rename(staged)
        if not exists(directory):
            check_import_token(expected,root,incoming)
            if mode == "update":
                raise ValueError(f"{package} is not in the library; run leptron install FILE")
            return new_app(root, stage, directory, apk, incoming, files, dry_run)
        if exists(directory / JOURNAL):
            if expected is not None or dry_run:
                raise Interrupted(f"Interrupted library update for {package}. Run leptron recover {package} first.")
            commit_update(directory)
        _, old, active = load_app(root, package, verify=True)
        if origin_name(old) != 'manual':
            raise ValueError('This application is repository-managed; manual replacement would overwrite signing provenance')
        current = load_candidate(directory, old, verify=False)
        check_import_token(expected,root,incoming,old,current)
        if verbose:
            print(f"{package}: library {old['version_name']} ({old['version_code']}), "
                  f"incoming {incoming['version_name']} ({incoming['version_code']})")
        if refuse_replacement(old, incoming, current, replace, mode, files) == "unchanged":
            return directory, old, active, False
        if current and current["config"]["sha256"] == incoming["sha256"] and not files:
            return directory, current["config"], active, True
        if verbose and old["signers"] and incoming["signers"] and old["signers"] != incoming["signers"]:
            print("WARNING: the signing certificate differs from the library APK. Android installs it only "
                  "if this is a valid signing-key rotation; otherwise the update is refused and the "
                  "installed version is kept.")
        if verbose and current:
            print(f"Replacing the staged update {current['config']['version_name']} "
                  f"({current['config']['version_code']}), which Android had not accepted.")
        config = dict(incoming, schema_version=1, revision=uuid.uuid4().hex, pending_obb={})
        obb_dir = directory / "obb"
        real_dir(obb_dir)
        for name, src in files.items():
            dst = obb_dir / name
            if exists(dst):
                regular(dst)
                if sha256(src) != sha256(dst):
                    raise ValueError(f"Refusing to replace existing OBB {dst}")
                continue
            if not dry_run:
                copy_file(src, stage / name)
                config["pending_obb"][name] = sha256(stage / name)
        if dry_run:
            return directory, config, apk, True
        staged.rename(stage / apk.name)  # same name; keeps the layout explicit
        atomic_json(stage / "config.json", config)
        stage.chmod(0o700)
        # Replace any previous candidate. The active APK is never touched here.
        discard_dir(directory, CANDIDATE)
        os.rename(stage, directory / CANDIDATE)
        sync_dir(directory)
        return directory, config, apk, True


def new_app(root, stage, directory, apk, incoming, files, dry_run):
    config = dict(incoming, origin={'type': 'manual'}, schema_version=1, revision=uuid.uuid4().hex, shared_folders={"custom": []})
    if dry_run:
        return directory, config, apk, False
    obb_dir = stage / "obb"
    obb_dir.mkdir()
    for name, src in files.items():
        copy_file(src, obb_dir / name)
    sync_dir(obb_dir)
    atomic_json(stage / "config.json", config)
    stage.chmod(0o700)
    os.rename(stage, directory)
    sync_dir(root)
    return directory, config, apk, False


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


def runtime_app(root, target):
    """For a launch of TARGET: None if it is not a library APK, else the saved
    shared-folder option, the app directory, the OBB directory and the
    launcher activity of the version this launch installs."""
    raw = Path(os.path.abspath(target))
    path = raw.resolve()
    if raw.parent.parent == root and raw != path:
        raise ValueError(f"Managed APK path must contain real files and directories: {raw}")
    if path.parent.parent != root or path.suffix not in FORMATS:
        return None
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
    target_config = candidate["config"] if candidate and not candidate["rejected"] else config
    return value, str(directory), str(obb) if any(obb.iterdir()) else "", target_config.get("launchable_activity") or ""


def profile_key(baked):
    return hashlib.sha256(os.fsencode(baked)).hexdigest()


def profile_receipts(directory):
    index = directory / ".profiles"
    if not exists(index):
        return []
    real_dir(index)
    return [read_json(path) for path in sorted(index.glob("*.json"))]


def require_unmounted(directory):
    # A directory can contain bind mounts on the same filesystem. Check the
    # mount table before recursing, including paths with escaped spaces.
    with open("/proc/self/mountinfo") as mounts:
        for line in mounts:
            target = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), line.split()[4])
            path = Path(target)
            if path == directory or directory in path.parents:
                raise ValueError(f"Cannot remove an app containing a mount: {path}")


def selected_apkm_names(names):
    abi_names = {f"split_config.{abi}.apk": abi for abi in ("arm64_v8a", "armeabi_v7a", "x86", "x86_64")}
    present = {abi_names[name] for name in names if name in abi_names}
    chosen = next((abi for abi in ("x86_64", "arm64_v8a") if abi in present), None)
    return {name for name in names if name not in abi_names or abi_names[name] == chosen}, chosen
