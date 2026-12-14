#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Android runtime identity, profile metadata and per-profile locks.

Identities, kept apart (notes: image-transitions-assessment.md section 2):

- image id: digest of the Android image's content (images/rootfs). The same
  image packaged by two tool versions has the same id; any change to the
  image's files (a rebuild, a customised translator or GApps) changes it.
  images/rootfs_overlay is host-side tooling (Lepton's own helpers, the status
  APK) and is not part of it, so host-only updates never force a migration.
- base id: digest of the first-boot /data (sysbake) and its xattr list.
- runtime: (image id, base id), what a profile needs to boot.
- legacy fingerprint: the four-file digest every release since v0.4.3 keeps
  in baked/lepton-runtime-fingerprint. Still written and checked, so older
  tools refuse what they cannot run, and used to adopt existing profiles.

Content digests are expensive (1-2 GB), so they are cached per installed tool
together with a stat stamp of every file (path, type, mode, size, mtime, link
target). A launch compares the stamp only; any difference means a full
recomputation, never trust in a stale id.

Profile metadata lives in baked/profile.json (Lepton's own folder, so profile
discovery, reset and removal keep their rules). Writes are atomic.

The profile lock is flock(2) on the profile folder itself: every path to the
profile (symlinks, renamed parents) reaches the same lock, and a rename keeps
it. A folder renamed into the profile's place (restore, rollback) is locked
before the rename, and a lock is only granted on the folder the path still
names. Launches hold it through a helper (hold-lock) that ends with the
launcher, so containers never inherit it.
"""
import argparse
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import select
import shutil
import stat
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lepton_bundle_lib as bundle  # noqa: E402

PROFILE_SCHEMA = 1
IDENTITY_SCHEMA = 1
BASE_SCHEMA = 1
PROFILE_JSON = "profile.json"
FINGERPRINT = "lepton-runtime-fingerprint"
STATES = ("ready", "migrating", "importing", "restoring")
HEX64 = re.compile(r"[0-9a-f]{64}")
PROFILE_ID = re.compile(r"[0-9a-f]{32}")
HISTORY_LIMIT = 50
LAYOUT = 1  # media/0 points at the fixed guest path /lepton/profile-external
PARTITION_PROPS = (("system", "system/build.prop"), ("vendor", "vendor/build.prop"),
                   ("odm", "odm/etc/build.prop"), ("product", "product/etc/build.prop"),
                   ("system_ext", "system_ext/etc/build.prop"))


class RuntimeError_(Exception):
    """Identity or metadata cannot be established; nothing was changed."""


class Busy(RuntimeError_):
    """The profile is in use by another launch or operation."""


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def cache_home():
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def atomic_json(path, value):
    """Write VALUE to PATH via a temporary file in the same folder and rename."""
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
        with contextlib.suppress(OSError):
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


# ---------------------------------------------------------------- stamps and digests

def stat_stamp(root):
    """Digest of every entry's path, type, mode, size, mtime, inode and link
    target.

    Cheap (no file content), and different whenever a file is added, removed,
    replaced (new inode) or rewritten in place (mtime). ctime is left out on
    purpose: the launcher restores the sysbake's xattrs on every launch. A
    rewrite that also forges the mtime is not detected here; `identity
    --refresh` (leptron tools verify) hashes everything."""
    root = Path(root)
    digest = hashlib.sha256()
    if not root.is_dir() or root.is_symlink():
        raise RuntimeError_(f"Missing directory: {root}")
    for parent, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        for name in dirs + sorted(files):
            path = os.path.join(parent, name)
            try:
                info = os.lstat(path)
            except OSError as exc:
                raise RuntimeError_(f"Cannot read {path}: {exc.strerror}") from None
            if stat.S_ISSOCK(info.st_mode):
                continue
            target = os.readlink(path) if stat.S_ISLNK(info.st_mode) else ""
            relative = os.path.relpath(path, root)
            digest.update(f"{relative}\0{stat.S_IFMT(info.st_mode):o}\0{stat.S_IMODE(info.st_mode):o}\0"
                          f"{info.st_size}\0{info.st_mtime_ns}\0{info.st_ino}\0{target}\n"
                          .encode("utf-8", "surrogateescape"))
    return digest.hexdigest()


def content_digest(root):
    """tree_digest of ROOT: names, kinds, permissions, file contents and link
    targets (lepton_bundle_lib, the same records bundles are checked with)."""
    try:
        return bundle.tree_digest(bundle.scan_directory(root))
    except bundle.BundleError as exc:
        raise RuntimeError_(str(exc)) from None


def file_digest(path):
    path = Path(path)
    return bundle.file_sha256(path) if path.is_file() and not path.is_symlink() else None


def base_digest(sysbake, xattrs):
    """Base id: the sysbake tree and its xattr list (ownership and SELinux
    labels Android sees live there, not in the files); the same definition
    lepton_bundle_lib records for bundles."""
    return bundle.base_identity(content_digest(sysbake), file_digest(xattrs))


def legacy_fingerprint(rootfs, sysbake):
    """lepton_runtime_fingerprint (liblepton.sh) for ROOTFS with SYSBAKE."""
    rootfs, sysbake = Path(rootfs), Path(sysbake)
    digest = hashlib.sha256()
    for path in (rootfs / "system/build.prop", rootfs / "vendor/build.prop",
                 rootfs / "system/framework/services.jar", sysbake / "system/packages.xml"):
        try:
            with path.open("rb") as stream:
                while chunk := stream.read(1 << 20):
                    digest.update(chunk)
        except OSError as exc:
            raise RuntimeError_(f"Fingerprint input unreadable: {path}: {exc.strerror}") from None
    return digest.hexdigest()


def read_props(path):
    values = {}
    with contextlib.suppress(OSError):
        for line in Path(path).read_text(errors="replace").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values.setdefault(key.strip(), value.strip())
    return values


def image_manifest(rootfs):
    """What migration rules need to know about an image, read from its props."""
    rootfs = Path(rootfs)
    props = {name: read_props(rootfs / relative) for name, relative in PARTITION_PROPS}
    system = props["system"]
    fingerprints = {}
    for name, values in props.items():
        value = values.get(f"ro.{name}.build.fingerprint") or (values.get("ro.build.fingerprint")
                                                                if name == "system" else None)
        if value:
            fingerprints[name] = value
    sdk = system.get("ro.build.version.sdk") or system.get("ro.system.build.version.sdk")
    android = fingerprints.get("system", "")
    tags = android.rsplit(":", 1)[-1].split("/")[-1] if ":" in android else None
    try:
        components = bundle.stage_components(rootfs)
    except (bundle.BundleError, OSError):
        components = {}
    try:
        translator = bundle.stage_translator(rootfs)
    except (bundle.BundleError, OSError):
        translator = None
    return {
        "sdk": int(sdk) if sdk and sdk.isdigit() else None,
        "security_patch": system.get("ro.build.version.security_patch") or None,
        "build_id": system.get("ro.build.id") or system.get("ro.system.build.id") or None,
        "build_type": system.get("ro.build.type") or system.get("ro.system.build.type") or None,
        "build_tags": tags,
        "android_fingerprint": android or None,
        "partition_fingerprints": fingerprints,
        "gapps": bool(components.get("gapps")),
        "translator": translator,
        "platform_certificate": platform_certificate(rootfs),
        "keymint": keymint_hals(rootfs),
    }


MANIFEST_KEYS = ("platform_certificate", "keymint")  # added after the first v0.5.0 builds


# ---------------------------------------------------------------- signing and keystore

APK_SIGNATURE_SCHEMES = (0xF05368C0, 0x7109871A)  # v3, v2
APK_SIG_BLOCK_MAGIC = b"APK Sig Block 42"


def _der(data, pos):
    """(tag, value start, value end) of the DER element at POS."""
    tag, length = data[pos], data[pos + 1]
    pos += 2
    if length & 0x80:
        count = length & 0x7F
        length = int.from_bytes(data[pos:pos + count], "big")
        pos += count
    if pos + length > len(data):
        raise ValueError("truncated DER element")
    return tag, pos, pos + length


def pkcs7_first_certificate(data):
    """DER of the first certificate in a PKCS#7 SignedData (a v1 APK signature file)."""
    _, start, _ = _der(data, 0)                       # ContentInfo
    _, oid_start, oid_end = _der(data, start)         # contentType
    _, explicit, _ = _der(data, oid_end)              # [0] EXPLICIT
    _, signed, signed_end = _der(data, explicit)      # SignedData
    pos = signed
    while pos < signed_end:
        tag, value, end = _der(data, pos)
        if tag == 0xA0:                               # [0] IMPLICIT certificates
            _, _, cert_end = _der(data, value)
            return data[value:cert_end]
        pos = end
    raise ValueError("no certificate in the signature")


def _u32(data, pos):
    return int.from_bytes(data[pos:pos + 4], "little")


def _prefixed(data, pos):
    length = _u32(data, pos)
    if pos + 4 + length > len(data):
        raise ValueError("truncated length-prefixed field")
    return data[pos + 4:pos + 4 + length], pos + 4 + length


def apk_signing_block_certificate(path):
    """DER of the first signer's certificate in an APK Signature Scheme v3/v2 block, or None."""
    with open(path, "rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        tail_size = min(size, 65535 + 22)
        stream.seek(size - tail_size)
        tail = stream.read()
        eocd = tail.rfind(b"PK\x05\x06")
        if eocd < 0:
            return None
        central = _u32(tail, eocd + 16)
        if central < 32:
            return None
        stream.seek(central - 24)
        footer = stream.read(24)
        if footer[8:] != APK_SIG_BLOCK_MAGIC:
            return None
        block_size = int.from_bytes(footer[:8], "little")
        if block_size > central:
            return None
        stream.seek(central - block_size - 8)
        block = stream.read(block_size + 8 - 24)
    pairs = {}
    pos = 8
    while pos + 12 <= len(block):
        length = int.from_bytes(block[pos:pos + 8], "little")
        pairs.setdefault(_u32(block, pos + 8), block[pos + 12:pos + 8 + length])
        pos += 8 + length
    for scheme in APK_SIGNATURE_SCHEMES:
        if scheme in pairs:
            signers, _ = _prefixed(pairs[scheme], 0)
            signer, _ = _prefixed(signers, 0)
            signed_data, _ = _prefixed(signer, 0)
            _, after_digests = _prefixed(signed_data, 0)
            certificates, _ = _prefixed(signed_data, after_digests)
            certificate, _ = _prefixed(certificates, 0)
            return certificate
    return None


def apk_certificate(path):
    """SHA-256 of the DER certificate an APK is signed with (v3/v2 block, else
    v1 META-INF), or None when it cannot be read."""
    import zipfile
    try:
        certificate = apk_signing_block_certificate(path)
        if certificate is None:
            with zipfile.ZipFile(path) as archive:
                names = sorted(name for name in archive.namelist()
                               if re.fullmatch(r"META-INF/[^/]+\.(RSA|DSA|EC)", name, re.I))
                if not names:
                    return None
                certificate = pkcs7_first_certificate(archive.read(names[0]))
    except (OSError, ValueError, IndexError, zipfile.BadZipFile):
        return None
    return hashlib.sha256(certificate).hexdigest()


def platform_certificate(rootfs):
    """The platform signing certificate (framework-res.apk's): the key system
    apps, shared UIDs and signature permissions of the image's data depend on."""
    path = Path(rootfs) / "system/framework/framework-res.apk"
    return apk_certificate(path) if path.is_file() else None


def keymint_hals(rootfs):
    """Sorted "name@version/fqname" of the KeyMint and Keymaster HALs the image
    declares: app keys in Android Keystore are blobs only that implementation
    reads. None when the image declares none (fixtures, very old images)."""
    found = set()
    for folder in ("vendor/etc/vintf/manifest", "vendor/etc/vintf", "odm/etc/vintf/manifest"):
        for path in sorted((Path(rootfs) / folder).glob("*.xml")):
            with contextlib.suppress(OSError):
                text = path.read_text(errors="replace")
                for hal in re.findall(r"<hal\b[^>]*>(.*?)</hal>", text, re.S):
                    name = re.search(r"<name>\s*([^<\s]+)\s*</name>", hal)
                    if not name or not re.search(r"keymint|keymaster", name.group(1)):
                        continue
                    version = re.search(r"<version>\s*([^<\s]+)\s*</version>", hal)
                    names = re.findall(r"<fqname>\s*([^<\s]+)\s*</fqname>", hal) or [""]
                    for fqname in names:
                        found.add(f"{name.group(1)}@{version.group(1) if version else '?'}/{fqname}")
    return sorted(found) or None


# ---------------------------------------------------------------- tool identity

def tool_paths(compat_tool=None, rootfs=None, sysbake=None, xattrs=None):
    """The runtime parts of a tool (its compat_tool folder); the launcher
    passes the rootfs and sysbake it actually uses."""
    compat_tool = Path(compat_tool) if compat_tool else Path(rootfs).parent.parent
    sysbake = Path(sysbake) if sysbake else compat_tool / "sysbake"
    return dict(compat_tool=compat_tool, rootfs=Path(rootfs) if rootfs else compat_tool / "images/rootfs",
                sysbake=sysbake, xattrs=Path(xattrs) if xattrs else sysbake.parent / "sysbake.xattrs")


def identity_cache(paths):
    key = hashlib.sha256(f"{os.path.realpath(paths['rootfs'])}\0{os.path.realpath(paths['sysbake'])}\0"
                         f"{os.path.realpath(paths['xattrs'])}".encode()).hexdigest()[:32]
    return cache_home() / "lepton/runtime-identity" / f"{key}.json"


def identity(compat_tool=None, refresh=False, log=None, rootfs=None, sysbake=None, xattrs=None):
    """Identity of a tool's runtime: {image_id, base_id, legacy_fingerprint,
    manifest, stamps, ...}.

    Uses the cache only when both stamps still match; otherwise hashes the
    image and base again (and says so through LOG)."""
    paths = tool_paths(compat_tool, rootfs, sysbake, xattrs)
    for key in ("rootfs", "sysbake"):
        if not paths[key].is_dir() or paths[key].is_symlink():
            raise RuntimeError_(f"This tool has no {key} folder: {paths[key]}")
    stamps = dict(rootfs=stat_stamp(paths["rootfs"]), sysbake=stat_stamp(paths["sysbake"]),
                  xattrs=file_digest(paths["xattrs"]))
    cache = identity_cache(paths)
    where = dict(rootfs=os.path.realpath(paths["rootfs"]), sysbake=os.path.realpath(paths["sysbake"]))
    if not refresh:
        with contextlib.suppress(OSError, ValueError):
            cached = json.loads(cache.read_text())
            if (isinstance(cached, dict) and cached.get("schema") == IDENTITY_SCHEMA and
                    cached.get("paths") == where and cached.get("stamps") == stamps and
                    HEX64.fullmatch(str(cached.get("image_id"))) and HEX64.fullmatch(str(cached.get("base_id")))):
                manifest = cached.get("manifest")
                if isinstance(manifest, dict) and not all(key in manifest for key in MANIFEST_KEYS):
                    # Cached by an earlier v0.5.0 build: the ids still hold (the
                    # stamps match); only the manifest gains the newer facts.
                    cached["manifest"] = image_manifest(paths["rootfs"])
                    with contextlib.suppress(OSError):
                        atomic_json(cache, cached)
                return cached
    if log:
        log("Computing the Android image and base identity of this tool (first use or files changed)")
    result = dict(schema=IDENTITY_SCHEMA, paths=where, computed=now(), stamps=stamps,
                  image_id=content_digest(paths["rootfs"]),
                  base_id=base_digest(paths["sysbake"], paths["xattrs"]),
                  legacy_fingerprint=legacy_fingerprint(paths["rootfs"], paths["sysbake"]),
                  manifest=image_manifest(paths["rootfs"]))
    # The stamps must not have moved while hashing; otherwise do not cache.
    if stat_stamp(paths["rootfs"]) == stamps["rootfs"] and stat_stamp(paths["sysbake"]) == stamps["sysbake"]:
        with contextlib.suppress(OSError):
            cache.parent.mkdir(parents=True, exist_ok=True)
            atomic_json(cache, result)
    return result


def tool_metadata(compat_tool):
    root = Path(compat_tool).parent
    with contextlib.suppress(OSError, ValueError):
        data = json.loads((root / "BUNDLE.json").read_text())
        if isinstance(data, dict):
            return dict(tool_id=data.get("tool_id") or root.name, display_name=data.get("display_name") or root.name,
                        path=str(root))
    return dict(tool_id=root.name, display_name=root.name, path=str(root))


def installed_tool_roots():
    """Install folders of Lepton tools (as android_profiles.installed_tools)."""
    parents = [data_home()]
    steam = Path.home() / ".steam/root/compatibilitytools.d"
    if steam.is_dir():
        parents.append(steam)
    roots = []
    for parent in parents:
        with contextlib.suppress(OSError):
            for path in sorted(parent.iterdir()):
                if path.is_dir() and not path.is_symlink() and (path / "BUNDLE.json").is_file() and \
                        (path / "compat_tool/sysbake").is_dir():
                    roots.append(path)
    return roots


def tools_for(image_id=None, base_id=None, legacy=None, log=None):
    """Installed tools whose runtime matches the given parts."""
    found = []
    for root in installed_tool_roots():
        try:
            ident = identity(root / "compat_tool", log=log)
        except RuntimeError_:
            continue
        if image_id and ident["image_id"] != image_id:
            continue
        if base_id and ident["base_id"] != base_id:
            continue
        if legacy and ident["legacy_fingerprint"] != legacy:
            continue
        found.append(dict(tool_metadata(root / "compat_tool"), identity=ident))
    return found



def profile_runtime(profile, preferred=(), log=None):
    """Which installed tool can run PROFILE's existing Android data.

    Returns {"status", "tool", "message", "pin"}: status "new" (no Android
    data yet, any tool may create it), "found" (tool is the install folder of
    a tool whose image matches the profile's pin, or whose legacy fingerprint
    matches an unpinned profile), "missing" (no installed tool matches) or
    "damaged" (profile.json cannot be read). PREFERRED install folders win
    among matching tools, then a tool with the pinned base, so a choice is
    deterministic. Never changes anything."""
    profile = Path(profile)
    baked = profile / "baked"
    if not baked.is_dir() or baked.is_symlink():
        return dict(status="new", tool=None, message=None, pin=None)
    try:
        data = read_profile(profile)
    except RuntimeError_ as exc:
        return dict(status="damaged", tool=None, message=str(exc), pin=None)
    legacy_path = baked / FINGERPRINT
    legacy = ""
    with contextlib.suppress(OSError):
        if legacy_path.is_file() and not legacy_path.is_symlink():
            legacy = legacy_path.read_text().strip()
    if data:
        pin = data["runtime"]
        candidates = tools_for(image_id=pin["image_id"], log=log)
        hint = (data.get("tool_hint") or {})
        creator = hint.get("display_name") or hint.get("tool_id") or "the tool that created it"
        manifest = pin.get("android_fingerprint")
        wanted = f"image {pin['image_id'][:12]}" + (f" (Android {manifest})" if manifest else "")
    elif legacy:
        pin = dict(legacy_fingerprint=legacy)
        candidates = tools_for(legacy=legacy, log=log)
        creator = "the tool that created it"
        wanted = f"runtime fingerprint {legacy[:12]}"
    else:
        return dict(status="new", tool=None, message=None, pin=None)
    if not candidates:
        return dict(status="missing", tool=None, pin=pin,
                    message=(f"The Android data of this game needs {wanted}, made by {creator}, and no installed "
                             "Lepton tool has it. Reinstall that tool (leptron tools list shows what is installed). "
                             "The data is kept."))
    order = [str(Path(path)) for path in preferred if path]

    def rank(entry):
        path = entry["path"]
        position = order.index(path) if path in order else len(order)
        same_base = entry["identity"]["base_id"] == pin.get("base_id", entry["identity"]["base_id"])
        return (not same_base, position, path)

    chosen = sorted(candidates, key=rank)[0]
    return dict(status="found", tool=chosen["path"], tool_id=chosen["tool_id"],
                display_name=chosen["display_name"], message=None, pin=pin,
                matches=[entry["path"] for entry in candidates])




# ---------------------------------------------------------------- install seal

SEAL = ".lepton-runtime-seal.json"


SEAL_SCHEMA = 2


def seal(compat_tool, log=None, expect_image=None, expect_base=None):
    """Record the tool's image and base IDs as installed (lepton-install-bundle
    runs this after promoting a verified extraction), hashing everything
    afresh; it also fills the identity cache. EXPECT_IMAGE and EXPECT_BASE are
    the installed ids computed from the verified archive: the installed tool
    must have exactly those, or nothing is recorded."""
    compat_tool = Path(compat_tool)
    ident = identity(compat_tool, refresh=True, log=log)
    for part, expected in (("image", expect_image), ("base", expect_base)):
        if expected and expected != ident[f"{part}_id"]:
            raise RuntimeError_(f"The installed Android {part} ({ident[part + '_id'][:12]}) is not the one the "
                                f"verified archive gives ({expected[:12]}); the installation is damaged. "
                                "Install it again.")
    record = dict(schema=SEAL_SCHEMA, image_id=ident["image_id"], base_id=ident["base_id"],
                  legacy_fingerprint=ident["legacy_fingerprint"], permissions=bundle.INSTALLED_PERMISSIONS,
                  verified=bool(expect_image and expect_base), sealed=now())
    atomic_json(compat_tool / SEAL, record)
    return record


def read_seal(compat_tool):
    try:
        record = json.loads((Path(compat_tool) / SEAL).read_text())
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def non_canonical_paths(compat_tool, limit=10):
    """Entries of the tool's rootfs and sysbake whose mode has bits that no
    canonical installation gives (setuid/setgid/sticky, group/other write)."""
    paths = tool_paths(compat_tool)
    found = []
    for key in ("rootfs", "sysbake"):
        top = paths[key]
        for parent, dirs, files in os.walk(top, followlinks=False):
            for path in ([parent] if parent == str(top) else []) + [os.path.join(parent, n) for n in dirs + files]:
                with contextlib.suppress(OSError):
                    info = os.lstat(path)
                    if not stat.S_ISLNK(info.st_mode) and stat.S_IMODE(info.st_mode) & ~bundle.INSTALLED_MODE_MASK:
                        found.append(f"{os.path.relpath(path, paths['compat_tool'].parent)} "
                                     f"(mode {stat.S_IMODE(info.st_mode):04o})")
                        if len(found) == limit:
                            return found
    return found


def verify_tool(compat_tool, log=None):
    """D5 diagnostics: problems that make an installed tool non-canonical, as
    lines a person can act on ([] when it is canonical). Never repairs."""
    record = read_seal(compat_tool)
    reinstall = "Reinstall this tool from its bundle; no profile or app data is affected."
    if record is None:
        return ["This tool has no installation record (it was not installed by lepton-install-bundle, or the "
                "record was removed). Its Android image cannot be verified. " + reinstall]
    if record.get("permissions") != bundle.INSTALLED_PERMISSIONS or record.get("schema") != SEAL_SCHEMA:
        return ["This tool was installed by a build from before the v0.5.0 baseline, which did not give its "
                "files canonical permissions. " + reinstall]
    ident = identity(compat_tool, refresh=True, log=log)
    problems = []
    for part in ("image", "base"):
        if record.get(f"{part}_id") != ident[f"{part}_id"]:
            problems.append(f"The Android {part} changed after installation (installed "
                            f"{str(record.get(part + '_id'))[:12]}, now {ident[part + '_id'][:12]}).")
    if problems:
        problems += [f"Non-canonical permissions: {path}" for path in non_canonical_paths(compat_tool)]
        problems.append(reinstall + " Nothing was changed.")
    return problems


def seal_changes(compat_tool, ident=None, log=None):
    """None when the tool has no seal (installed before v0.5.0), else the
    parts that changed since installation: [] or a subset of ["image", "base"]."""
    record = read_seal(compat_tool)
    if record is None:
        return None
    ident = ident or identity(compat_tool, log=log)
    return [part for part in ("image", "base") if record.get(f"{part}_id") != ident[f"{part}_id"]]


def runtime_report(profiles=None, log=None):
    """Installed runtimes (with their seal state) and the profiles whose
    runtime is not installed, with what to reinstall."""
    tools = []
    for root in installed_tool_roots():
        entry = dict(tool_metadata(root / "compat_tool"))
        try:
            ident = identity(root / "compat_tool", log=log)
            entry.update(image_id=ident["image_id"], base_id=ident["base_id"],
                         android=(ident.get("manifest") or {}).get("android_fingerprint"),
                         changed=seal_changes(root / "compat_tool", ident))
        except RuntimeError_ as exc:
            entry.update(error=str(exc))
        tools.append(entry)
    images = {t.get("image_id") for t in tools}
    legacies = set()
    missing = []
    for item in discovered_profiles() if profiles is None else profiles:
        try:
            pin = profile_pin(item["path"])
        except RuntimeError_ as exc:
            missing.append(dict(item, problem=str(exc)))
            continue
        if not pin:
            continue
        if "image_id" in pin:
            if pin["image_id"] in images:
                continue
        else:
            if not legacies:
                legacies = {t["legacy"] for t in installed_runtimes(log=log)} or {None}
            if pin["legacy_fingerprint"] in legacies:
                continue
        missing.append(dict(item, pin=pin))
    return dict(tools=tools, missing=missing)


# ---------------------------------------------------------------- dependents

def installed_runtimes(roots=None, log=None):
    """[{path, tool_id, display_name, image_id, base_id, legacy}] of installed tools (readable ones)."""
    found = []
    for root in installed_tool_roots() if roots is None else roots:
        root = Path(root)
        try:
            ident = identity(root / "compat_tool", log=log)
        except RuntimeError_:
            continue
        found.append(dict(tool_metadata(root / "compat_tool"), image_id=ident["image_id"], base_id=ident["base_id"],
                          legacy=ident["legacy_fingerprint"]))
    return found


def profile_pin(profile):
    """The runtime PROFILE's data needs: its profile.json pin, {"legacy_fingerprint"} for an
    older profile, None when it has no Android data yet. RuntimeError_ when damaged."""
    profile = Path(profile)
    if not (profile / "baked").is_dir() or (profile / "baked").is_symlink():
        return None
    data = read_profile(profile)
    if data:
        return dict(data["runtime"], tool_hint=data.get("tool_hint"), profile_id=data["profile_id"])
    legacy = profile / "baked" / FINGERPRINT
    with contextlib.suppress(OSError):
        if legacy.is_file() and not legacy.is_symlink():
            value = legacy.read_text().strip()
            if HEX64.fullmatch(value):
                return dict(legacy_fingerprint=value)
    return None


def discovered_profiles():
    """[{path, package, library_root}] of every Lepton profile android_profiles finds."""
    import android_profiles
    found = []
    for item in android_profiles.discover(android_profiles.Environment(sizes=False, tools=False))[0]:
        library = item.get("library") if isinstance(item.get("library"), dict) else {}
        found.append(dict(path=item["path"], package=item.get("package"), name=item.get("name"),
                          id=item.get("id"), location=item.get("location"),
                          library_root=library.get("path") if library.get("available", True) else None))
    return found


def dependents(removing, profiles, installed=None, log=None):
    """What removing the tools at REMOVING (install folders) means for each
    of PROFILES ({path, package, library_root}) that one of them can run.

    status "kept": another installed tool has the same image and base;
    "base": another tool has the image, and the profile's base must be (or
    already is) in the base store; "stranded": no other installed tool has
    the image (or the legacy fingerprint); "damaged": profile.json cannot be
    read, so nothing can be promised. Profiles none of them can run are not
    listed."""
    installed = installed_runtimes(log=log) if installed is None else installed
    removing = {os.path.realpath(path) for path in removing}
    going = [tool for tool in installed if os.path.realpath(tool["path"]) in removing]
    staying = [tool for tool in installed if os.path.realpath(tool["path"]) not in removing]
    results = []
    for item in profiles:
        try:
            pin = profile_pin(item["path"])
        except RuntimeError_ as exc:
            if going:
                results.append(dict(item, status="damaged", message=str(exc)))
            continue
        if not pin:
            continue
        if "image_id" in pin:
            served = [t for t in going if t["image_id"] == pin["image_id"]]
            after = [t for t in staying if t["image_id"] == pin["image_id"]]
        else:
            served = [t for t in going if t["legacy"] == pin["legacy_fingerprint"]]
            after = [t for t in staying if t["legacy"] == pin["legacy_fingerprint"]]
        if not served:
            continue
        entry = dict(item, pin=pin, tools=[t["path"] for t in served])
        if not after:
            entry["status"] = "stranded"
        elif "image_id" not in pin or any(t["base_id"] == pin["base_id"] for t in after):
            entry["status"] = "kept"
        else:
            source = [t for t in served if t["base_id"] == pin["base_id"]]
            stored = stored_base(pin["base_id"], item.get("library_root"))
            entry.update(status="base", stored=bool(stored), base_source=source[0]["path"] if source else None)
        results.append(entry)
    return results


def describe_dependent(entry):
    who = entry.get("name") or entry.get("package") or entry["path"]
    pin = entry.get("pin") or {}
    if entry["status"] == "stranded":
        hint = (pin.get("tool_hint") or {}).get("display_name") or "the tool being removed"
        image = f"image {pin['image_id'][:12]}" if pin.get("image_id") else \
            f"runtime fingerprint {pin['legacy_fingerprint'][:12]}"
        return (f"{who}: no other installed tool has its Android {image} ({hint}). Its data is kept but cannot "
                f"run until a tool with that image is installed again. Profile: {entry['path']}")
    if entry["status"] == "base":
        state = "already stored" if entry["stored"] else (
            "stored before removal" if entry["base_source"] else "NOT available: no tool being removed has it")
        return f"{who}: runs on another tool with the same image; its Android base {pin['base_id'][:12]} is {state}."
    if entry["status"] == "damaged":
        return f"{who}: {entry['message']} Its runtime cannot be checked. Profile: {entry['path']}"
    return f"{who}: another installed tool has the same image and base."


def protect(entries, log=None):
    """Store the base of every "base" entry that is not stored yet, from a
    tool that is still installed. Returns the entries whose base could not be
    stored (with "error")."""
    failed = []
    done = set()
    for entry in entries:
        if entry["status"] != "base" or entry["stored"]:
            continue
        key = (entry["pin"]["base_id"], entry.get("library_root"))
        if key in done:
            entry["stored"] = True
            continue
        if not entry["base_source"]:
            failed.append(dict(entry, error="no tool being removed has the base"))
            continue
        try:
            store_base(Path(entry["base_source"]) / "compat_tool", entry.get("library_root"), log=log)
            entry["stored"] = True
            done.add(key)
        except (RuntimeError_, OSError) as exc:
            failed.append(dict(entry, error=str(exc)))
    return failed


# ---------------------------------------------------------------- base store

def base_store(library_root=None):
    """Bases of library profiles live in the library (they travel with it);
    others in the user's data folder."""
    if library_root:
        return Path(library_root) / ".lepton/bases"
    return data_home() / "lepton/bases"


def stored_base(base_id, library_root=None):
    """(sysbake, xattrs) of a stored base, verified by its stamp, or None."""
    if not HEX64.fullmatch(str(base_id)):
        return None
    for store in ([base_store(library_root)] if library_root else []) + [base_store()]:
        directory = store / base_id
        try:
            record = json.loads((directory / "base.json").read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or record.get("base_id") != base_id:
            continue
        sysbake = directory / "sysbake"
        try:
            if stat_stamp(sysbake) != record.get("stamp") or \
                    file_digest(directory / "sysbake.xattrs") != record.get("xattrs_sha256"):
                continue
        except RuntimeError_:
            continue
        return sysbake, directory / "sysbake.xattrs"
    return None


def store_base(compat_tool, library_root=None, log=None):
    """Copy the tool's base into the store (if not there yet) and return its
    folder. The copy is verified against the base id before it is published."""
    ident = identity(compat_tool, log=log)
    store = base_store(library_root)
    target = store / ident["base_id"]
    if stored_base(ident["base_id"], library_root):
        return target
    if target.exists() or target.is_symlink():
        raise RuntimeError_(f"A damaged copy of base {ident['base_id'][:12]} is in the way: {target}. "
                            "Nothing was changed; move it aside by hand.")
    store.mkdir(parents=True, exist_ok=True)
    paths = tool_paths(compat_tool)
    temporary = Path(tempfile.mkdtemp(prefix=".import-", dir=store))
    try:
        if log:
            log(f"Copying Android base {ident['base_id'][:12]} into {store}")
        copy_tree(paths["sysbake"], temporary / "sysbake")
        if paths["xattrs"].is_file():
            shutil.copy2(paths["xattrs"], temporary / "sysbake.xattrs")
        if base_digest(temporary / "sysbake", temporary / "sysbake.xattrs") != ident["base_id"]:
            raise RuntimeError_("The copied base does not match its source; nothing was stored")
        atomic_json(temporary / "base.json", dict(
            schema=BASE_SCHEMA, base_id=ident["base_id"], stored=now(), stamp=stat_stamp(temporary / "sysbake"),
            xattrs_sha256=file_digest(temporary / "sysbake.xattrs"), source=tool_metadata(compat_tool),
            image_id=ident["image_id"], manifest=ident["manifest"]))
        os.rename(temporary, target)
    except BaseException:
        remove_tree(temporary)
        raise
    return target


def copy_tree(source, target):
    """cp -a semantics (modes, times, links, user xattrs; reflinks where the
    filesystem has them). Hard links are copied as separate files."""
    import subprocess
    result = subprocess.run(["cp", "-a", "--reflink=auto", "--no-preserve=links", "--", str(source), str(target)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError_(f"Copy failed: {result.stderr.strip() or result.returncode}")


def remove_tree(path):
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return

    def writable(function, name, _info):
        with contextlib.suppress(OSError):
            os.chmod(os.path.dirname(name), 0o700)
            os.chmod(name, 0o700)
        function(name)
    shutil.rmtree(path, onerror=writable)


# ---------------------------------------------------------------- profile.json

def profile_json_path(profile):
    return Path(profile) / "baked" / PROFILE_JSON


def validate_profile(data):
    """Raise RuntimeError_ unless DATA is a profile.json this version understands."""
    problems = []
    if not isinstance(data, dict):
        raise RuntimeError_("profile.json is not an object")
    if data.get("schema") != PROFILE_SCHEMA:
        problems.append(f"unknown schema {data.get('schema')!r}")
    if not PROFILE_ID.fullmatch(str(data.get("profile_id"))):
        problems.append("no valid profile_id")
    runtime = data.get("runtime")
    if not isinstance(runtime, dict) or not all(HEX64.fullmatch(str(runtime.get(key)))
                                                for key in ("image_id", "base_id", "legacy_fingerprint")):
        problems.append("no valid runtime pin")
    if data.get("state") not in STATES:
        problems.append(f"unknown state {data.get('state')!r}")
    if not isinstance(data.get("history", []), list):
        problems.append("history is not a list")
    if problems:
        raise RuntimeError_("profile.json is damaged or from a newer Lepton: " + "; ".join(problems))
    return data


def read_profile(profile):
    """profile.json of PROFILE, None when there is none, RuntimeError_ when damaged."""
    path = profile_json_path(profile)
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_file():
        raise RuntimeError_(f"{path} is not a regular file")
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise RuntimeError_(f"{path} cannot be read: {exc}") from None
    return validate_profile(data)


def runtime_pin(ident):
    manifest = ident.get("manifest") or {}
    return dict(image_id=ident["image_id"], base_id=ident["base_id"], legacy_fingerprint=ident["legacy_fingerprint"],
                android_fingerprint=manifest.get("android_fingerprint"), sdk=manifest.get("sdk"),
                security_patch=manifest.get("security_patch"), build_tags=manifest.get("build_tags"),
                build_type=manifest.get("build_type"), gapps=manifest.get("gapps"),
                translator=manifest.get("translator"), platform_certificate=manifest.get("platform_certificate"),
                keymint=manifest.get("keymint"))


def write_profile(profile, data, event=None, **details):
    data = dict(data)
    data["updated"] = now()
    if event:
        history = list(data.get("history") or [])
        history.append(dict(details, time=data["updated"], event=event))
        data["history"] = history[-HISTORY_LIMIT:]
    validate_profile(data)
    atomic_json(profile_json_path(profile), data)
    return data


def new_profile(ident, tool, package=None, library_id=None, profile_id=None, event="created", history=()):
    return dict(schema=PROFILE_SCHEMA, profile_id=profile_id or uuid.uuid4().hex, created=now(),
                app=dict(package=package, library_id=library_id), runtime=runtime_pin(ident),
                tool_hint=dict(tool_id=tool.get("tool_id"), display_name=tool.get("display_name")),
                state="ready", operation=None, layout=LAYOUT, history=list(history))


# ---------------------------------------------------------------- locks

class ProfileLock:
    """The descriptors a profile_lock holds: the profile folder's, and any
    folder about to replace it (also())."""

    def __init__(self, path, fd):
        self.path = Path(path)
        self.fds = [fd]

    @property
    def fd(self):
        return self.fds[0]

    def also(self, folder):
        """Lock FOLDER too, before it is renamed into the profile's place: a
        launch that opens the profile path afterwards finds it locked. FOLDER
        is new to the caller (a backup), so nothing else may hold it."""
        fd = _open_folder(folder)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise Busy(f"{folder} is in use by another Lepton operation; nothing was changed.") from None
        self.fds.append(fd)

    def close(self):
        while self.fds:
            os.close(self.fds.pop())


def _open_folder(path):
    try:
        return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError as exc:
        raise RuntimeError_(f"Cannot open profile {path}: {exc.strerror}") from None


@contextlib.contextmanager
def profile_lock(profile, wait=0.0):
    """Exclusive lock on the profile folder; Busy if another launch or
    operation holds it. The descriptor is not inherited by child processes.

    The lock belongs to the folder the path names when it is granted: if the
    folder was replaced meanwhile (a restore or rollback renames a backup into
    its place), the new folder is opened and locked instead, so a waiting
    launch never ends up holding a folder that is no longer the profile."""
    profile = Path(profile)
    deadline = time.monotonic() + wait
    while True:
        fd = _open_folder(profile)
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise Busy(f"{profile} is in use by a running app or another Lepton operation. "
                                   "Quit the app or wait for the operation to finish; nothing was changed.") from None
                    time.sleep(0.2)
            try:
                current = os.stat(profile)
            except FileNotFoundError:
                raise RuntimeError_(f"{profile} was removed while waiting for it; nothing was changed.") from None
            held = os.fstat(fd)
        except BaseException:
            os.close(fd)
            raise
        if (current.st_dev, current.st_ino) == (held.st_dev, held.st_ino):
            break
        os.close(fd)  # replaced while waiting: lock what the path names now
    lock = ProfileLock(profile, fd)
    try:
        yield lock
    finally:
        lock.close()


def containers_using(profile, own_name=None):
    """Names of Lepton containers whose profile is PROFILE (android_profiles)."""
    import android_profiles
    containers, ok = android_profiles.lepton_containers()
    if not ok:
        raise RuntimeError_("Podman did not answer, so Lepton cannot tell whether this profile is in use")
    real = os.path.realpath(profile)
    return [item["name"] for item in containers
            if item.get("data") and os.path.realpath(item["data"]) == real and item["name"] != own_name]


def wait_for_exit(pid):
    """Block until process PID ends (pidfd when available, else polling)."""
    try:
        fd = os.pidfd_open(pid)
    except (AttributeError, OSError):
        fd = None
    if fd is not None:
        try:
            select.select([fd], [], [])
        finally:
            os.close(fd)
        return
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            pass
        time.sleep(1)


def hold_lock(profile, pid, own_container=None, check_containers=True, out=sys.stdout, wait=10.0):
    """Take the profile lock for launcher PID and keep it until PID ends.

    Prints one line: "locked", or "busy <reason>". Containers of other
    entry points that still use the profile count as busy too. Waits up to
    WAIT seconds: after a confirmed recovery the previous launcher's holder
    may still be ending."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        print("busy the launcher has already ended", file=out, flush=True)
        return 3
    try:
        with profile_lock(profile, wait=wait):
            if check_containers:
                using = containers_using(profile, own_container)
                if using:
                    print(f"busy its Android container {using[0]} still uses this profile", file=out, flush=True)
                    return 3
            print("locked", file=out, flush=True)
            with contextlib.suppress(OSError):
                out.close()
            wait_for_exit(pid)
            return 0
    except Busy:
        print("busy another launch or Lepton operation is using this profile", file=out, flush=True)
        return 3
    except RuntimeError_ as exc:
        print(f"busy {exc}", file=out, flush=True)
        return 3


# ---------------------------------------------------------------- launch check

def launch_check(profile, compat_tool=None, package=None, library_root=None, library_id=None, existing=True,
                 log=lambda message: print(message, file=sys.stderr), rootfs=None, sysbake=None, xattrs=None, adopt=True):
    """Decide whether the launcher may mount PROFILE with this tool.

    Returns {"status": "ok"|"new"|"refused", "reason", "message", "base"}.
    "base" is the sysbake folder to mount (the tool's own, or a stored base
    when the profile is pinned to another one). Never changes Android data;
    it may write profile.json (adoption of a legacy profile)."""
    paths = tool_paths(compat_tool, rootfs, sysbake, xattrs)
    try:
        ident = identity(paths["compat_tool"], log=log, rootfs=paths["rootfs"], sysbake=paths["sysbake"],
                         xattrs=paths["xattrs"])
    except RuntimeError_ as exc:
        return dict(status="refused", reason="tool", message=f"This tool's Android runtime cannot be read: {exc}")
    tool = tool_metadata(paths["compat_tool"])
    own_base = str(paths["sysbake"])
    try:
        data = read_profile(profile)
    except RuntimeError_ as exc:
        return dict(status="refused", reason="metadata", message=str(exc))
    if not existing:
        return dict(status="new", base=own_base, image_id=ident["image_id"], base_id=ident["base_id"])
    legacy_path = Path(profile) / "baked" / FINGERPRINT
    try:
        stored = legacy_path.read_text().strip() if legacy_path.is_file() and not legacy_path.is_symlink() else ""
    except OSError:
        stored = ""
    if data is None:
        if stored and stored == ident["legacy_fingerprint"]:
            data = new_profile(ident, tool, package, library_id, event="adopted")
            try:
                if adopt:
                    data = write_profile(profile, data, "adopted", tool=tool.get("tool_id"),
                                         note="existing profile recognised by its runtime fingerprint")
            except OSError as exc:
                return dict(status="refused", reason="metadata", message=f"Cannot record profile.json: {exc}")
            if adopt:
                log(f"Profile adopted: id {data['profile_id']}; image {ident['image_id'][:12]}; base {ident['base_id'][:12]}")
            return dict(status="ok", base=own_base, profile_id=data["profile_id"])
        return dict(status="refused", reason="fingerprint", stored=stored,
                    message="The profile's runtime fingerprint does not match this tool")
    pin = data["runtime"]
    operation = data.get("operation") if isinstance(data.get("operation"), dict) else {}
    # leptron migrate's validation boot is the one launch a migrating profile allows.
    migration_boot = data["state"] == "migrating" and operation.get("token") and \
        os.environ.get("LEPTON_MIGRATION") == operation["token"]
    if data["state"] != "ready" and not migration_boot:
        return dict(status="refused", reason="state", state=data["state"],
                    message=f"The profile is marked '{data['state']}' (an interrupted migration, import or "
                            "restore). Run: leptron profiles recover. Nothing was changed.")
    if pin["image_id"] != ident["image_id"]:
        changed = seal_changes(paths["compat_tool"], ident) if compat_tool else None
        modified = (" This tool's Android image was changed after it was installed; install it again "
                    "(lepton_runtime.py verify shows what differs)." if changed and "image" in changed else "")
        return dict(status="refused", reason="image", stored=pin.get("legacy_fingerprint"),
                    pinned_image=pin["image_id"],
                    message=f"The profile needs Android image {pin['image_id'][:12]}; this tool has "
                            f"{ident['image_id'][:12]}. Select a tool with that image, or migrate the app explicitly (leptron migrate). Nothing was changed." + modified)
    base = own_base
    if pin["base_id"] != ident["base_id"]:
        found = stored_base(pin["base_id"], library_root)
        if found is None:
            return dict(status="refused", reason="base", pinned_base=pin["base_id"],
                        message=f"The profile's Android base {pin['base_id'][:12]} is not available (not this "
                                "tool's, and not in the base store). Reinstall the tool it came from; "
                                "nothing was changed.")
        base = str(found[0])
        log(f"Using the profile's pinned Android base {pin['base_id'][:12]} from {found[0].parent}")
    expected = pin["legacy_fingerprint"]
    if stored and stored != expected:
        return dict(status="refused", reason="metadata",
                    message="profile.json and lepton-runtime-fingerprint disagree; nothing was changed")
    if package and (data.get("app") or {}).get("package") not in (None, package):
        return dict(status="refused", reason="package",
                    message=f"This profile belongs to {data['app']['package']}, not {package}; nothing was changed")
    return dict(status="ok", base=base, profile_id=data["profile_id"], legacy_fingerprint=expected)


def record_new(profile, compat_tool=None, package=None, library_id=None, rootfs=None, sysbake=None, xattrs=None):
    """After the launcher created a new profile (or reset one): pin it to
    this tool's runtime. A reset keeps the profile id and its history."""
    paths = tool_paths(compat_tool, rootfs, sysbake, xattrs)
    ident = identity(paths["compat_tool"], rootfs=paths["rootfs"], sysbake=paths["sysbake"], xattrs=paths["xattrs"])
    tool = tool_metadata(paths["compat_tool"])
    try:
        previous = read_profile(profile)
    except RuntimeError_:
        previous = None
    data = new_profile(ident, tool, package, library_id,
                       profile_id=previous["profile_id"] if previous else None,
                       history=previous.get("history", []) if previous else ())
    if previous:
        data["created"] = previous.get("created", data["created"])
    return write_profile(profile, data, "reset" if previous else "created", tool=tool.get("tool_id"))


# ---------------------------------------------------------------- command line

def shell_lines(result):
    """key=value lines for the launcher; values never contain newlines."""
    lines = []
    for key in ("status", "reason", "base", "profile_id", "stored", "legacy_fingerprint"):
        value = result.get(key)
        if value is not None:
            lines.append(f"{key}={str(value).replace(chr(10), ' ')}")
    if result.get("message"):
        lines.append("message=" + result["message"].replace("\n", " "))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="lepton_runtime.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("identity", help="print a tool's runtime identity as JSON")
    p.add_argument("compat_tool")
    p.add_argument("--refresh", action="store_true")
    p = sub.add_parser("launch-check")
    p.add_argument("profile")
    p.add_argument("--tool")
    p.add_argument("--rootfs")
    p.add_argument("--sysbake")
    p.add_argument("--package")
    p.add_argument("--library-root")
    p.add_argument("--library-id")
    p.add_argument("--new", action="store_true", help="the profile holds no Android data yet")
    p = sub.add_parser("record-new")
    p.add_argument("profile")
    p.add_argument("--tool")
    p.add_argument("--rootfs")
    p.add_argument("--sysbake")
    p.add_argument("--package")
    p.add_argument("--library-id")
    p = sub.add_parser("hold-lock")
    p.add_argument("profile")
    p.add_argument("--pid", type=int, required=True)
    p.add_argument("--container")
    p.add_argument("--no-container-check", action="store_true")
    p.add_argument("--wait", type=float, default=10.0)
    p = sub.add_parser("store-base")
    p.add_argument("compat_tool")
    p.add_argument("--library-root")
    p = sub.add_parser("show")
    p.add_argument("profile")
    p = sub.add_parser("seal", help="record a tool's image and base as installed")
    p.add_argument("compat_tool")
    p.add_argument("--expect-image", help="installed image id the verified archive gives")
    p.add_argument("--expect-base", help="installed base id the verified archive gives")
    p = sub.add_parser("verify", help="report whether an installed tool is canonical (never repairs)")
    p.add_argument("compat_tool")
    p = sub.add_parser("report", help="installed runtimes and profiles whose runtime is missing (JSON)")
    p = sub.add_parser("dependents", help="what removing tools means for every profile (JSON)")
    p.add_argument("tools", nargs="+", help="install folders about to be removed or replaced")
    p.add_argument("--protect", action="store_true", help="store the bases profiles will need")
    p = sub.add_parser("resolve", help="the installed tool that can run a profile's data")
    p.add_argument("profile")
    p.add_argument("--prefer", action="append", default=[])
    args = parser.parse_args(argv)
    log = lambda message: print(message, file=sys.stderr)  # noqa: E731
    try:
        if args.command == "identity":
            print(json.dumps(identity(args.compat_tool, refresh=args.refresh, log=log), indent=2, sort_keys=True))
        elif args.command == "launch-check":
            if not (args.tool or args.rootfs):
                parser.error("launch-check needs --tool or --rootfs")
            result = launch_check(args.profile, args.tool, args.package, args.library_root, args.library_id,
                                  existing=not args.new, log=log, rootfs=args.rootfs, sysbake=args.sysbake)
            print(shell_lines(result))
            return 0 if result["status"] in ("ok", "new") else 4
        elif args.command == "record-new":
            if not (args.tool or args.rootfs):
                parser.error("record-new needs --tool or --rootfs")
            data = record_new(args.profile, args.tool, args.package, args.library_id, rootfs=args.rootfs,
                              sysbake=args.sysbake)
            print(f"profile_id={data['profile_id']}")
        elif args.command == "hold-lock":
            return hold_lock(args.profile, args.pid, args.container, not args.no_container_check, wait=args.wait)
        elif args.command == "store-base":
            print(store_base(args.compat_tool, args.library_root, log=log))
        elif args.command == "show":
            print(json.dumps(read_profile(args.profile), indent=2, sort_keys=True))
        elif args.command == "seal":
            print(json.dumps(seal(args.compat_tool, log=log, expect_image=args.expect_image,
                                  expect_base=args.expect_base), indent=2, sort_keys=True))
        elif args.command == "verify":
            problems = verify_tool(args.compat_tool, log=log)
            for line in problems or [f"{args.compat_tool}: canonical installation, matches its installation record"]:
                print(line)
            return 1 if problems else 0
        elif args.command == "report":
            print(json.dumps(runtime_report(log=log), indent=2, sort_keys=True, default=str))
        elif args.command == "dependents":
            entries = dependents(args.tools, discovered_profiles(), log=log)
            failed = protect(entries, log=log) if args.protect else []
            print(json.dumps(dict(profiles=entries, failed=failed), indent=2, sort_keys=True, default=str))
            return 4 if failed else 0
        elif args.command == "resolve":
            result = profile_runtime(args.profile, args.prefer, log=log)
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0 if result["status"] in ("new", "found") else 4
    except RuntimeError_ as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
