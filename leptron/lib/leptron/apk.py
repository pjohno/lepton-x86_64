# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Valve Corporation
# Copyright (c) 2026 The Leptron contributors
"""Inspect Android packages without choosing an Android Runtime."""

import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import zipfile
import zlib

from leptron import library_format as fmt

MAX_ARCHIVE_BYTES = 8 * 1024 ** 3
MAX_ARCHIVE_ENTRY = 4 * 1024 ** 3
MAX_APK_ENTRIES = 100000
MAX_CONTAINER_ENTRIES = 10000
MAX_CENTRAL_DIRECTORY = 64 * 1024 ** 2
SIGNER = re.compile(r"^Signer (?:#\d+|\(minSdkVersion=[^\r\n]+\)) certificate SHA-256 digest: ([a-f0-9]{64})[ \t]*$",
                    re.MULTILINE | re.IGNORECASE)
TABLE_LIMIT = 24 * 1024 * 1024
SPLIT_TABLE_LIMIT = 48 * 1024 * 1024
MAX_SPLIT_TABLES = 64
FLAT_APK = re.compile(r"[A-Za-z0-9_.-]+\.apk")


class ExtractorUnavailable(RuntimeError):
    pass


class SignatureVerificationError(ValueError):
    pass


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


def run_tool(argv, *, required=False):
    try:
        result = subprocess.run([str(arg) for arg in argv], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=120)
    except OSError as exc:
        if required:
            raise ExtractorUnavailable("The bundled APK metadata reader could not start. Reinstall Leptron.") from exc
        raise ValueError("Could not run the optional signature verifier.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Reading APK metadata or verifying its signature timed out.") from exc
    if result.returncode:
        message = (result.stderr or result.stdout).strip()[:1000]
        raise ValueError(message or "The APK reader could not read this file.")
    return result.stdout


def manifest(path, locale=None, tables=()):
    """The helper is shipped with the installed program, beside its Python modules."""
    helper = Path(__file__).with_name("apk-info-extractor")
    if not helper.is_file() or not os.access(helper, os.X_OK):
        raise ExtractorUnavailable("The bundled APK metadata reader is missing. Install a built Leptron artifact.")
    command = [helper, "--json", path]
    if locale:
        command.extend(("--locale", locale))
    for table in tables:
        command.extend(("--resource-table", table))
    value = json.loads(run_tool(command, required=True))
    if not isinstance(value, dict):
        raise ValueError("The APK reader returned unexpected metadata.")
    return value


def display_metadata(data, package, sources=()):
    def origin(value):
        if isinstance(value, str) and value.startswith("split:"):
            number = int(value.split(":", 1)[1])
            if 0 < number <= len(sources):
                return "split:" + sources[number - 1]
        return value

    return {
        "name": data.get("label") or package,
        "name_source": origin(data.get("label_source")) or "package",
        "launcher_label": data.get("launcher_label") or package,
        "launcher_label_source": origin(data.get("launcher_label_source")) or "package",
        "version_name": data.get("version_name") or "",
        "version_name_source": origin(data.get("version_name_source")),
        "resources_incomplete": bool(data.get("resources_incomplete")),
    }


def apk_metadata(path, label, verifier, locale=None):
    with open_archive(path, label, MAX_APK_ENTRIES) as archive:
        if "AndroidManifest.xml" not in archive_entries(archive, label):
            raise ValueError(f"{label} has no AndroidManifest.xml")
        damaged = archive.testzip()
        if damaged is not None:
            raise ValueError(f"{label} is damaged ({damaged}).")
    data = manifest(path, locale)
    package, code = data.get("package"), data.get("long_version_code")
    if not isinstance(package, str) or not fmt.PACKAGE.fullmatch(package):
        raise ValueError(f"{label} has an invalid Android package name.")
    if type(code) is not int or not fmt.LONG_MIN <= code <= fmt.LONG_MAX:
        raise ValueError(f"{label} has an invalid Android version code.")
    signers = None
    if verifier:
        try:
            verified = run_tool([verifier, "verify", "--print-certs", path])
        except ValueError as exc:
            raise SignatureVerificationError(f"Signature verification failed for {label}: {exc}") from exc
        signers = sorted({digest.lower() for digest in SIGNER.findall(verified)})
        if not signers:
            raise SignatureVerificationError(f"The signature verifier returned no signer digests for {label}.")
    return {
        "package": package, **display_metadata(data, package),
        "version_code": code, "min_sdk": data.get("min_sdk"), "min_sdk_codename": data.get("min_sdk_codename"),
        "split": data.get("split") or "", "abis": data.get("abis") or [],
        "launchable_activity": data.get("launchable_activity"), "extract_native_libs": data.get("extract_native_libs"),
        "signers": signers, "sha256": fmt.sha256(path),
    }


def copy_split_table(apk, target, maximum):
    with zipfile.ZipFile(apk) as archive:
        try:
            table = archive.getinfo("resources.arsc")
        except KeyError:
            return 0
        if not 0 < table.file_size <= min(TABLE_LIMIT, maximum):
            return None
        with archive.open(table) as contents, target.open("xb") as output:
            shutil.copyfileobj(contents, output, 1 << 20)
        return table.file_size


def read_container(path, suffix, verifier, locale):
    entries = {}
    tables, table_names = [], []
    budget = SPLIT_TABLE_LIMIT
    incomplete = False
    base_name, base_path = None, None
    with open_archive(path, path.name, MAX_CONTAINER_ENTRIES) as archive, tempfile.TemporaryDirectory() as scratch:
        names = extraction_entries(archive, path.name)
        apk_names = sorted(name for name in names if name.lower().endswith(".apk"))
        if not apk_names:
            raise ValueError("The container has no APKs.")
        if suffix == ".apkm" and ("base.apk" not in apk_names or not all(map(FLAT_APK.fullmatch, apk_names))):
            raise ValueError("APKM requires base.apk and flat split APK filenames.")
        for index, name in enumerate(apk_names):
            # Scratch filenames are allocated here, never taken from archive paths.
            dest = Path(scratch) / f"part-{index}.apk"
            with archive.open(name) as source, dest.open("xb") as output:
                shutil.copyfileobj(source, output, 1 << 20)
            entry = entries[name] = apk_metadata(dest, name, verifier, locale)
            if not entry["split"]:
                if base_name is not None or (suffix == ".apkm" and name != "base.apk"):
                    raise ValueError("The container requires exactly one base APK.")
                base_name, base_path = name, dest
                continue
            if entry["split"].startswith("config."):
                table = Path(scratch) / f"table-{index}.arsc"
                size = copy_split_table(dest, table, budget) if len(tables) < MAX_SPLIT_TABLES else None
                if size is None:
                    incomplete = True
                elif size:
                    budget -= size
                    tables.append(table)
                    table_names.append(name)
            dest.unlink()
        if base_name is None:
            raise ValueError("The container requires exactly one base APK.")
        base = entries[base_name]
        validate_splits(entries, base_name)
        if tables:
            base.update(display_metadata(manifest(base_path, locale, tables), base["package"], table_names))
        base["resources_incomplete"] |= incomplete
        return entries, base_name, obb_inventory(archive, names, base["package"], suffix)


def validate_splits(entries, base_name):
    base = entries[base_name]
    if base["split"]:
        raise ValueError("Expected a base APK, not a split.")
    splits = {}
    for name, entry in entries.items():
        if any(entry[key] != base[key] for key in ("package", "version_code")):
            raise ValueError(f"Package or version differs in {name}.")
        if entry["signers"] != base["signers"]:
            raise SignatureVerificationError(f"Verified signers differ in {name}.")
        if name != base_name:
            split = entry["split"]
            if not FLAT_APK.fullmatch(split + ".apk") or not split or split in splits.values():
                raise ValueError(f"Missing, unsafe or duplicate split ID in {name}.")
            splits[name] = split
    return splits


def obb_inventory(archive, names, package, suffix):
    if suffix != ".xapk":
        return []
    result = {}
    pattern = re.compile(fmt.OBB_NAME.format(re.escape(package)))
    for name in sorted(names):
        if not name.lower().endswith(".obb"):
            continue
        basename = PurePosixPath(name).name
        if (name not in (basename, f"Android/obb/{package}/{basename}", f"obb/{package}/{basename}")
                or basename in result or not pattern.fullmatch(basename)):
            raise ValueError(f"Conflicting or unexpected XAPK OBB path: {name}")
        result[basename] = {"name": basename, "path": name, "size": archive.getinfo(name).file_size}
    return list(result.values())


def verifier_metadata(verifier):
    if verifier is None:
        return None
    try:
        version = run_tool([verifier, "version"]).strip()
    except ValueError:
        version = ""
    if len(version) > 80 or not version.isprintable():
        version = ""
    return {"tool": "apksigner", "version": version or None, "scope": "all-apks"}


def inspect(path, locale=None, *, verify_signatures=True):
    """Validate the container and report content without importing or normalising it."""
    path = Path(path).expanduser().absolute()
    suffix = path.suffix.lower()
    if suffix not in (*fmt.FORMATS, ".xapk"):
        raise ValueError("Choose an APK, APKM or XAPK file.")
    fmt.regular(path)
    verifier = shutil.which("apksigner") if verify_signatures else None
    try:
        if suffix == ".apk":
            entries, base_name, obbs = {"base.apk": apk_metadata(path, path.name, verifier, locale)}, "base.apk", []
        else:
            entries, base_name, obbs = read_container(path, suffix, verifier, locale)
        base = entries[base_name]
        splits = validate_splits(entries, base_name)
        data = {key: value for key, value in base.items() if key not in ("split", "sha256", "abis")}
        return dict(data, format=suffix, sha256=base["sha256"] if suffix == ".apk" else fmt.sha256(path),
                    abis=sorted({abi for entry in entries.values() for abi in entry["abis"]}),
                    base_apk=base_name, apks={name: entry["sha256"] for name, entry in entries.items()},
                    splits=splits, obbs=obbs, signature_verification="host" if verifier else "unverified",
                    signature_verifier=verifier_metadata(verifier))
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError) as exc:
        raise ValueError(f"{path.name} contains unreadable archive data: {exc}") from exc


def normalize_xapk(incoming, file, folder, *, apkm):
    """Unwrap the reviewed APKs and OBBs without rewriting signed APK bytes."""
    try:
        return unpack_xapk(incoming, file, folder, apkm=apkm)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError) as exc:
        raise ValueError(f"{file.name} contains unreadable APK or OBB data: {exc}") from exc


def unpack_xapk(incoming, file, folder, *, apkm):
    package = incoming["package"]
    extension = ".apkm" if apkm or incoming["splits"] else ".apk"
    destination = folder / (package + extension)
    logical = {incoming["base_apk"]: "base.apk",
               **{name: "split_" + split + ".apk" for name, split in incoming["splits"].items()}}
    with open_archive(file, file.name, MAX_CONTAINER_ENTRIES) as outer:
        if extension == ".apk":
            with outer.open(incoming["base_apk"]) as source, destination.open("xb") as target:
                shutil.copyfileobj(source, target, 1 << 20)
            if fmt.sha256(destination) != incoming["apks"][incoming["base_apk"]]:
                raise ValueError("The base APK changed during preparation.")
        else:
            with zipfile.ZipFile(destination, "x") as archive:
                for member, name in sorted(logical.items(), key=lambda pair: pair[1]):
                    info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                    info.external_attr = (stat.S_IFREG | 0o644) << 16
                    with outer.open(member) as source, archive.open(info, "w", force_zip64=True) as target:
                        shutil.copyfileobj(source, target, 1 << 20)
        for item in incoming["obbs"]:
            with outer.open(item["path"]) as source, (folder / item["name"]).open("xb") as target:
                shutil.copyfileobj(source, target, 1 << 20)
    return destination, dict(incoming, import_sha256=incoming["sha256"], format=extension,
                             sha256=fmt.sha256(destination), base_apk="base.apk",
                             apks={logical[k]: v for k, v in incoming["apks"].items()},
                             splits={logical[k]: v for k, v in incoming["splits"].items()})
