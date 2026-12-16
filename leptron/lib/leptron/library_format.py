# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Valve Corporation
# Copyright (c) 2026 The Leptron contributors
"""Generated Library format subset. See PROVENANCE.md for source and synchronisation."""

import contextlib
import fcntl
import hashlib
import json
import os
import re
import time


LONG_MIN, LONG_MAX = -(1 << 63), (1 << 63) - 1


PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")


DIGEST = re.compile(r"[a-f0-9]{64}")


MARKER = ".lepton-library.json"


CANDIDATE = ".candidate"


JOURNAL = ".update"


PREVIOUS = ".previous"


FORMATS = (".apk", ".apkm")


OBB_NAME = r"(?:main|patch)\.[0-9]+\.{}\.obb"


class Interrupted(ValueError):
    """A library file replacement was interrupted and must be finished first."""


class InvalidMarker(ValueError):
    """A folder has a library marker that cannot be trusted; never guessed past."""


def read_json(path):
    regular(path)
    result = json.loads(path.read_text())
    if not isinstance(result, dict) or result.get("schema_version") != 1:
        raise ValueError(f"Unsupported metadata in {path}")
    return result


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
                          f"leptron recover {package}).")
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
