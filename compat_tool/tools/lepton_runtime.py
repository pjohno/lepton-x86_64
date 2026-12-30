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
  in baked/lepton-runtime-fingerprint. Still written and checked next to the
  pin. A profile with Android data but no profile.json was made before the
  v0.5.0 baseline: it is refused as unsupported, never adopted.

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
import shlex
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
import lepton_host as host  # noqa: E402

PROFILE_SCHEMA = 1
IDENTITY_SCHEMA = 1
BASE_SCHEMA = 1
PROFILE_JSON = "profile.json"
FINGERPRINT = "lepton-runtime-fingerprint"
STATES = ("ready", "migrating", "importing", "restoring")
HEX64 = re.compile(r"[0-9a-f]{64}")
PROFILE_ID = re.compile(r"[0-9a-f]{32}")
HISTORY_LIMIT = 50
# Layout 1: media/0 in the data layer links to /lepton/profile-external. The
# launch now mounts external/ as /data/media/0 itself and ignores that link,
# which is kept for earlier tools: the layout is unchanged for them.
LAYOUT = 1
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
    purpose (a tool's own sysbake may have its xattrs restored by autobake;
    preserved bases are never written after creation). A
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
        "form_factor": bundle.stage_form_factor(rootfs),
        "translator": translator,
        "platform_certificate": platform_certificate(rootfs),
        "keymint": keymint_hals(rootfs),
    }


MANIFEST_KEYS = ("platform_certificate", "keymint")  # a cached identity without them is computed again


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
    # The launcher passes paths such as compat_tool/liblepton/../images/rootfs:
    # normalise them, or the tool root (and its BUNDLE.json identity) would be
    # taken from the wrong folder (it was recorded as "liblepton").
    compat_tool = Path(os.path.abspath(compat_tool if compat_tool else Path(rootfs).parent.parent))
    sysbake = Path(sysbake) if sysbake else compat_tool / "sysbake"
    return dict(compat_tool=compat_tool, rootfs=Path(rootfs) if rootfs else compat_tool / "images/rootfs",
                sysbake=sysbake, xattrs=Path(xattrs) if xattrs else sysbake.parent / "sysbake.xattrs")


def identity_cache(paths):
    key = hashlib.sha256(f"{os.path.realpath(paths['rootfs'])}\0{os.path.realpath(paths['sysbake'])}\0"
                         f"{os.path.realpath(paths['xattrs'])}".encode()).hexdigest()[:32]
    return cache_home() / "lepton/runtime-identity" / f"{key}.json"


# The identity is also kept inside an installed tool, so that a caller with
# its own XDG_CACHE_HOME (Leptron, a fresh account) does not hash the whole
# image again. Only for a tool that lepton-install-bundle sealed, and only
# for its own image and base; it is checked exactly like the cache record.
IDENTITY_RECORD = ".lepton-runtime-identity.json"


def identity_record(paths):
    compat_tool = Path(os.path.abspath(paths["compat_tool"]))
    own = tool_paths(compat_tool)
    if any(os.path.realpath(paths[key]) != os.path.realpath(own[key]) for key in ("rootfs", "sysbake", "xattrs")):
        return None
    if not (compat_tool / SEAL).is_file():
        return None
    return compat_tool / IDENTITY_RECORD


def keep_identity_record(paths, result):
    record = identity_record(paths)
    if record is not None:
        with contextlib.suppress(OSError):
            atomic_json(record, result)


def identity(compat_tool=None, refresh=False, log=None, rootfs=None, sysbake=None, xattrs=None, *, write_cache=True):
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
    record = identity_record(paths)
    if not refresh:
        for source in ([record] if record else []) + [cache]:
            with contextlib.suppress(OSError, ValueError):
                cached = json.loads(source.read_text())
                if (isinstance(cached, dict) and cached.get("schema") == IDENTITY_SCHEMA and
                        cached.get("paths") == where and cached.get("stamps") == stamps and
                        HEX64.fullmatch(str(cached.get("image_id"))) and
                        HEX64.fullmatch(str(cached.get("base_id"))) and
                        isinstance(cached.get("manifest"), dict) and
                        all(key in cached["manifest"] for key in MANIFEST_KEYS)):
                    # Older records lack it; one file tells, so do not hash again.
                    cached["manifest"].setdefault("form_factor", bundle.stage_form_factor(paths["rootfs"]))
                    if record and source != record and write_cache:
                        keep_identity_record(paths, cached)
                    return cached
    if log:
        log("Computing the Android image and base identity of this tool (first use or files changed)")
    result = dict(schema=IDENTITY_SCHEMA, paths=where, computed=now(), stamps=stamps,
                  image_id=content_digest(paths["rootfs"]),
                  base_id=base_digest(paths["sysbake"], paths["xattrs"]),
                  legacy_fingerprint=legacy_fingerprint(paths["rootfs"], paths["sysbake"]),
                  manifest=image_manifest(paths["rootfs"]))
    # The stamps must not have moved while hashing; otherwise do not cache.
    if stat_stamp(paths["rootfs"]) != stamps["rootfs"] or stat_stamp(paths["sysbake"]) != stamps["sysbake"] or \
            file_digest(paths["xattrs"]) != stamps["xattrs"]:
        raise RuntimeError_("The Android image or base changed while computing its identity")
    if write_cache:
        with contextlib.suppress(OSError):
            cache.parent.mkdir(parents=True, exist_ok=True)
            atomic_json(cache, result)
        keep_identity_record(paths, result)
    return result


def tool_metadata(compat_tool):
    """The tool's identity from its verified installation metadata
    (BUNDLE.json in the tool root); the folder name only without it."""
    root = Path(os.path.abspath(compat_tool)).parent
    with contextlib.suppress(OSError, ValueError):
        data = json.loads((root / "BUNDLE.json").read_text())
        if isinstance(data, dict):
            return dict(tool_id=data.get("tool_id") or root.name, display_name=data.get("display_name") or root.name,
                        path=str(root))
    return dict(tool_id=root.name, display_name=root.name, path=str(root))


def installed_tool_roots():
    """Install folders of Lepton tools (as Leptron finds them)."""
    parents = [data_home(), data_home() / "lepton/compatibilitytools.d"]
    # Match the installer's native Steam lookup even before ~/.steam/root
    # exists. Never scan an untrusted or ambiguous Steam installation.
    import lepton_steam_root as steam
    with contextlib.suppress(steam.SteamError, OSError):
        root = steam.steam_root(required=False)
        if root is not None:
            parents.append(steam.compat_tools_dir(root))
    roots = []
    for parent in parents:
        with contextlib.suppress(OSError):
            for path in sorted(parent.iterdir()):
                if path.is_dir() and not path.is_symlink() and (path / "BUNDLE.json").is_file() and \
                        (path / "compat_tool/sysbake").is_dir():
                    roots.append(path)
    return roots


UNSUPPORTED = ("Its Android data was made by a Lepton build from before v0.5.0 (it has no profile.json). This "
               "Lepton version cannot use it and does not convert it. Nothing was changed.")


def unpinned_data(profile):
    """True when PROFILE holds Android data but no profile.json: made before
    the v0.5.0 baseline, so unsupported. A folder holding only the runtime
    fingerprint has no Android data yet (as liblepton's existing_app_profile)."""
    baked = Path(profile) / "baked"
    if not baked.is_dir() or baked.is_symlink() or (baked / PROFILE_JSON).exists():
        return False
    try:
        return any(entry.name not in (FINGERPRINT, PROFILE_JSON) for entry in baked.iterdir())
    except OSError:
        return True  # unreadable: never treated as empty


def tools_for(image_id=None, base_id=None, log=None):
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
        found.append(dict(tool_metadata(root / "compat_tool"), identity=ident))
    return found



def profile_runtime(profile, preferred=(), log=None):
    """Which installed tool can run PROFILE's existing Android data.

    Returns {"status", "tool", "message", "pin"}: status "new" (no Android
    data yet, any tool may create it), "found" (tool is the install folder of
    a tool whose image matches the profile's pin), "missing" (no installed
    tool matches), "unsupported" (Android data without profile.json, made
    before the v0.5.0 baseline) or "damaged" (profile.json cannot be read). PREFERRED install folders win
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
    if not data:
        if unpinned_data(profile):
            return dict(status="unsupported", tool=None, message=UNSUPPORTED, pin=None)
        return dict(status="new", tool=None, message=None, pin=None)
    pin = data["runtime"]
    candidates = tools_for(image_id=pin["image_id"], log=log)
    hint = (data.get("tool_hint") or {})
    creator = hint.get("display_name") or hint.get("tool_id") or "the tool that created it"
    manifest = pin.get("android_fingerprint")
    wanted = f"image {pin['image_id'][:12]}" + (f" (Android {manifest})" if manifest else "")
    if not candidates:
        return dict(status="missing", tool=None, pin=pin,
                    message=(f"The Android data of this game needs {wanted}, made by {creator}, and no installed "
                             "Lepton tool has it. Reinstall that tool (lepton-runtime describe, in a tool's folder, shows its image). "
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
    keep_identity_record(tool_paths(compat_tool), ident)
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
    """None when the tool has no installation record (not installed by
    lepton-install-bundle, or before v0.5.0), else the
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
    missing = []
    # The profiles to check are the caller's: finding them (Steam, the
    # Library, standalone) is inventory (lepton_profile_inventory.runtime_profiles).
    for item in profiles or ():
        try:
            pin = profile_pin(item["path"])
        except RuntimeError_ as exc:
            missing.append(dict(item, problem=str(exc)))
            continue
        if not pin or pin["image_id"] in images:
            continue
        missing.append(dict(item, pin=pin))
    return dict(tools=tools, missing=missing)


# ---------------------------------------------------------------- dependents

def installed_runtimes(roots=None, log=None):
    """[{path, tool_id, display_name, image_id, base_id}] of installed tools (readable ones)."""
    found = []
    for root in installed_tool_roots() if roots is None else roots:
        root = Path(root)
        try:
            ident = identity(root / "compat_tool", log=log)
        except RuntimeError_:
            continue
        found.append(dict(tool_metadata(root / "compat_tool"), image_id=ident["image_id"], base_id=ident["base_id"]))
    return found


def profile_pin(profile):
    """The runtime PROFILE's data needs: its profile.json pin (with its base
    record, None for a profile pinned before bases were preserved), None when
    it has no Android data yet. RuntimeError_ when damaged, or when it has
    Android data but no profile.json (unsupported: made before the v0.5.0
    baseline)."""
    profile = Path(profile)
    if not (profile / "baked").is_dir() or (profile / "baked").is_symlink():
        return None
    data = read_profile(profile)
    if data:
        return dict(data["runtime"], tool_hint=data.get("tool_hint"), profile_id=data["profile_id"],
                    base_record=data.get("base"))
    if unpinned_data(profile):
        raise RuntimeError_(UNSUPPORTED)
    return None


def base_preserved(profile, pin, library_root=None):
    """True when PROFILE's own base is preserved (its profile.json records it,
    or a copy is in its store): it then needs no installed tool."""
    if pin.get("base_record"):
        return True
    stores = [profile_base_store(profile)] + ([library_base_store(library_root)] if library_root else [])
    return any((store / pin["base_id"] / "base.json").is_file() for store in stores)


def dependents(removing, profiles, installed=None, log=None):
    """What removing the tools at REMOVING (install folders) means for each
    of PROFILES ({path, package, library_root}) that one of them can run.

    A profile's Android base is its own (preserved in lepton-base/ or the
    Library), so only its Android image depends on installed tools.

    status "kept": another installed tool has the image; "stranded": no other
    installed tool has the image; "unpreserved": a profile pinned by a v0.5.0
    development build whose base was never preserved, and that only the
    tools being removed have; "damaged": profile.json cannot be read, so
    nothing can be promised. Profiles none of them can run are not listed;
    nor are unsupported ones (made before the v0.5.0 baseline), which no tool
    can run and whose data removing a tool never touches."""
    installed = installed_runtimes(log=log) if installed is None else installed
    removing = {os.path.realpath(path) for path in removing}
    going = [tool for tool in installed if os.path.realpath(tool["path"]) in removing]
    staying = [tool for tool in installed if os.path.realpath(tool["path"]) not in removing]
    results = []
    for item in profiles:
        if unpinned_data(item["path"]):
            continue
        try:
            pin = profile_pin(item["path"])
        except RuntimeError_ as exc:
            if going:
                results.append(dict(item, status="damaged", message=str(exc)))
            continue
        if not pin:
            continue
        served = [t for t in going if t["image_id"] == pin["image_id"] or t["base_id"] == pin["base_id"]]
        if not served:
            continue
        entry = dict(item, pin=pin, tools=[t["path"] for t in served])
        image_after = any(t["image_id"] == pin["image_id"] for t in staying)
        unpreserved = (not base_preserved(item["path"], pin, item.get("library_root"))
                       and not any(t["base_id"] == pin["base_id"] for t in staying))
        if not image_after and any(t["image_id"] == pin["image_id"] for t in going):
            entry["status"] = "stranded"
        elif unpreserved:
            entry["status"] = "unpreserved"
        else:
            entry["status"] = "kept"
        results.append(entry)
    return results


def describe_dependent(entry):
    who = entry.get("name") or entry.get("package") or entry["path"]
    pin = entry.get("pin") or {}
    if entry["status"] == "stranded":
        hint = (pin.get("tool_hint") or {}).get("display_name") or "the tool being removed"
        return (f"{who}: no other installed tool has its Android image {pin['image_id'][:12]} ({hint}). Its data "
                f"and its preserved Android base are kept, but it cannot run until a tool with that image is "
                f"installed again. Profile: {entry['path']}")
    if entry["status"] == "unpreserved":
        return (f"{who}: its Android base {pin['base_id'][:12]} has not been preserved yet (the profile was made "
                "by a v0.5.0 development build) and only the tool being removed has it. Launch it once before "
                "removing the tool, so Lepton keeps its own copy; otherwise it needs recovery from a tool with "
                f"that base. Profile: {entry['path']}")
    if entry["status"] == "damaged":
        return f"{who}: {entry['message']} Its runtime cannot be checked. Profile: {entry['path']}"
    return f"{who}: another installed tool has its Android image; its Android base is its own."


# ---------------------------------------------------------------- preserved bases
#
# Every profile keeps its own verified copy of the Android base (sysbake) it
# was created on: in lepton-base/ beside baked/ (a profile outside the
# Android Library) or in the Library's shared store (Library profiles, one
# copy per base id). A store holds <base_id>/{sysbake, sysbake.xattrs,
# base.json}; a base is copied into .import-<base_id>-* there, its extended
# attributes restored once, verified against its id, and renamed into place.
# Afterwards nothing writes to it: launches verify it (stat stamp, the
# recorded xattr list and the actual attributes) and mount it read-only as
# the lower layer of /data.
#
# Locks (<store>/.locks/<base_id>.lock): a launch holds the base shared for
# as long as it runs, so any number of apps use one base at once; creating,
# recovering and deleting a base take it exclusively (creating only a base
# that does not exist yet, which nobody can be using). Order: the profile
# lock first, then base locks.

PROFILE_BASES = "lepton-base"
BASE_LOCKS = ".locks"
BASE_SPACE_MARGIN = 1.1
BASE_SPACE_RESERVE = 16 << 20
BASE_WAIT = 120.0


class BaseError(RuntimeError_):
    """A preserved base is missing, damaged, busy or cannot be made."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def profile_base_store(profile):
    return Path(profile) / PROFILE_BASES


def library_base_store(library_root):
    return Path(library_root) / ".lepton/bases"


def retired_global_store():
    """$XDG_DATA_HOME/lepton/bases: earlier v0.5.0 builds stored bases of
    profiles outside the Library here. No launch uses it any more; it is
    reported (leptron storage) and never deleted automatically."""
    return data_home() / "lepton/bases"


def base_store(library_root=None):
    """The Library's base store, or the retired global one (reports only)."""
    return library_base_store(library_root) if library_root else retired_global_store()


def _unescape(text):
    """getfattr's quoted text: backslash-octal escapes and an escaped backslash."""
    out, i = bytearray(), 0
    raw = text.encode("utf-8", "surrogateescape")
    while i < len(raw):
        digits = raw[i + 1:i + 4]
        if raw[i] == 0x5C and len(digits) == 3 and all(0x30 <= c <= 0x37 for c in digits):
            out.append(int(raw[i + 1:i + 4], 8))
            i += 4
        elif raw[i] == 0x5C and i + 1 < len(raw):
            out.append(raw[i + 1])
            i += 2
        else:
            out.append(raw[i])
            i += 1
    return bytes(out)


def read_xattr_list(path):
    """[(relative path, attribute, value)] of a getfattr --dump file."""
    entries, current = [], None
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    except OSError as exc:
        raise RuntimeError_(f"Cannot read {path}: {exc.strerror}") from None
    for line in lines:
        if line.startswith("# file: "):
            current = _unescape(line[len("# file: "):]).decode("utf-8", "surrogateescape")
            continue
        if not line or line.startswith("#"):
            continue
        if current is None or os.path.isabs(current) or ".." in Path(current).parts:
            raise RuntimeError_(f"{path} is not a valid extended-attribute list")
        name, _, value = line.partition("=")
        if value.startswith('"') and value.endswith('"') and len(value) >= 2:
            data = _unescape(value[1:-1])
        elif value[:2] in ("0x", "0X"):
            data = bytes.fromhex(value[2:])
        elif value[:2] in ("0s", "0S"):
            import base64
            data = base64.b64decode(value[2:])
        else:
            data = value.encode("utf-8", "surrogateescape")
        entries.append((current, name, data))
    return entries


def xattr_problems(directory, entries, limit=5):
    """Attributes of ENTRIES that DIRECTORY's files do not actually carry."""
    problems = []
    for relative, name, value in entries:
        try:
            actual = os.getxattr(Path(directory) / relative, name, follow_symlinks=False)
        except OSError:
            actual = None
        if actual != value:
            problems.append(f"{relative}: attribute {name} " + ("missing" if actual is None else "differs"))
            if len(problems) == limit:
                break
    return problems


def restore_xattrs(directory, entries):
    """Set ENTRIES on a base being created (never on a published one). A
    read-only entry is made writable for the moment, then given its mode back."""
    for relative, name, value in entries:
        path = Path(directory) / relative
        try:
            os.setxattr(path, name, value, follow_symlinks=False)
        except PermissionError:
            mode = os.lstat(path).st_mode
            os.chmod(path, stat.S_IMODE(mode) | stat.S_IWUSR)
            try:
                os.setxattr(path, name, value, follow_symlinks=False)
            finally:
                os.chmod(path, stat.S_IMODE(mode))
        except OSError as exc:
            raise RuntimeError_(f"Cannot set {name} on {path}: {exc.strerror}. This filesystem may not support "
                                "extended attributes; nothing was published.") from None


@contextlib.contextmanager
def base_lock(store, base_id, exclusive=False, wait=0.0):
    """Shared (using) or exclusive (creating, recovering, deleting) lock on
    one base of STORE. BaseError "base-busy" when it cannot be had in WAIT s."""
    if not HEX64.fullmatch(str(base_id)):
        raise RuntimeError_(f"Not a base id: {base_id}")
    locks = Path(store) / BASE_LOCKS
    locks.mkdir(parents=True, exist_ok=True)
    fd = os.open(locks / f"{base_id}.lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o644)
    deadline = time.monotonic() + wait
    try:
        while True:
            try:
                fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise BaseError("base-busy", f"Android base {base_id[:12]} is in use" + (
                        " by a running app; quit the apps that use it, then try again" if exclusive else
                        " by another Lepton operation; try again") + ". Nothing was changed.") from None
                time.sleep(0.2)
        yield fd
    finally:
        os.close(fd)


def _base_record(directory):
    try:
        record = json.loads((Path(directory) / "base.json").read_text())
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def check_base(store, base_id, full=False, *, refresh_record=True):
    """{"status": "ok"|"missing"|"corrupt", "path", "problem"} of the preserved
    base BASE_ID in STORE. Read-only, except that a base whose content and
    attributes verify in full gets a fresh stat stamp in base.json (after a
    copy or restore of its folder: new inodes, same content)."""
    directory = Path(store) / base_id
    result = dict(status="ok", path=str(directory), problem=None)
    if not os.path.lexists(directory):
        return dict(result, status="missing")

    def corrupt(problem):
        return dict(result, status="corrupt", problem=problem)
    if directory.is_symlink() or not directory.is_dir():
        return corrupt("it is not a folder")
    record = _base_record(directory)
    if not record or record.get("base_id") != base_id:
        return corrupt("its base.json is missing or names another base")
    sysbake, xattrs = directory / "sysbake", directory / "sysbake.xattrs"
    if not sysbake.is_dir() or sysbake.is_symlink():
        return corrupt("its sysbake folder is missing")
    if file_digest(xattrs) != record.get("xattrs_sha256"):
        return corrupt("its extended-attribute list (sysbake.xattrs) is missing or changed")
    try:
        problems = xattr_problems(directory, read_xattr_list(xattrs)) if xattrs.is_file() else []
        if problems:
            return corrupt("extended attributes differ from its list: " + "; ".join(problems))
        stamp = stat_stamp(sysbake)
        if stamp == record.get("stamp") and not full:
            return result
        if base_digest(sysbake, xattrs) != base_id:
            return corrupt("its files differ from the base it was preserved from")
    except RuntimeError_ as exc:
        return corrupt(str(exc))
    if refresh_record and stamp != record.get("stamp"):
        with contextlib.suppress(OSError):
            atomic_json(directory / "base.json", dict(record, stamp=stamp, verified=now()))
    return result


def _folder_size(path):
    total = 0
    for parent, dirs, files in os.walk(path):
        for name in dirs + files:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(parent, name)).st_blocks * 512
    return total


def _preserve_locked(store, sysbake, xattrs, base_id, log=None, source=None):
    """preserve_base with the exclusive lock held and no base in place."""
    store = Path(store)
    for leftover in store.glob(f".import-{base_id}-*"):
        remove_tree(leftover)  # an interrupted copy of this base: nobody else can be making it now
    xattrs = Path(xattrs)
    entries = read_xattr_list(xattrs) if xattrs.is_file() else []  # a base may have no attribute list
    needed = int(_folder_size(sysbake) * BASE_SPACE_MARGIN) + BASE_SPACE_RESERVE
    free = shutil.disk_usage(store).free
    if free < needed:
        raise BaseError("base-space", f"Not enough free space to preserve Android base {base_id[:12]} in {store}: "
                        f"{needed / 1e6:.0f} MB needed, {free / 1e6:.0f} MB free. Nothing was changed.")
    temporary = Path(tempfile.mkdtemp(prefix=f".import-{base_id}-", dir=store))
    try:
        if log:
            log(f"Preserving Android base {base_id[:12]} in {store}")
        copy_tree(sysbake, temporary / "sysbake")
        if xattrs.is_file():
            shutil.copy2(xattrs, temporary / "sysbake.xattrs")
        restore_xattrs(temporary, entries)
        problems = xattr_problems(temporary, entries)
        if problems:
            raise BaseError("base-corrupt", "The preserved copy does not keep its extended attributes ("
                            + "; ".join(problems) + "); nothing was published.")
        if base_digest(temporary / "sysbake", temporary / "sysbake.xattrs") != base_id:
            raise BaseError("base-corrupt", f"The copy of Android base {base_id[:12]} does not match it (its "
                            "source changed or is damaged); nothing was published.")
        atomic_json(temporary / "base.json", dict(
            schema=BASE_SCHEMA, base_id=base_id, stored=now(), stamp=stat_stamp(temporary / "sysbake"),
            xattrs_sha256=file_digest(temporary / "sysbake.xattrs"), source=source))
        os.rename(temporary, store / base_id)
    except BaseException:
        remove_tree(temporary)
        raise
    return store / base_id


def preserve_base(store, sysbake, xattrs, base_id, log=None, source=None, wait=BASE_WAIT):
    """The verified base BASE_ID in STORE, copied from SYSBAKE and XATTRS
    first if it is not there. An identical base already there is reused; a
    damaged one is never overwritten (BaseError "base-corrupt": recover it)."""
    store = Path(store)
    store.mkdir(parents=True, exist_ok=True)
    found = check_base(store, base_id)
    if found["status"] == "ok":
        return Path(found["path"])
    with base_lock(store, base_id, exclusive=True, wait=wait):
        found = check_base(store, base_id)  # another launch may have made it meanwhile
        if found["status"] == "ok":
            return Path(found["path"])
        if found["status"] == "corrupt":
            raise BaseError("base-corrupt", f"A damaged copy of Android base {base_id[:12]} is in {found['path']} "
                            f"({found['problem']}). It is not replaced automatically; nothing was changed.")
        return _preserve_locked(store, sysbake, xattrs, base_id, log, source)


def stored_base(base_id, library_root=None):
    """(sysbake, xattrs) of a verified base in the Library's store, or None."""
    if not library_root or not HEX64.fullmatch(str(base_id)):
        return None
    found = check_base(library_base_store(library_root), base_id)
    if found["status"] != "ok":
        return None
    return Path(found["path"]) / "sysbake", Path(found["path"]) / "sysbake.xattrs"


def store_base(compat_tool, library_root, log=None):
    """Preserve a tool's base in the Library's store; returns its folder."""
    if not library_root:
        raise RuntimeError_("Bases are stored in an Android Library or in a profile, never globally")
    ident = identity(compat_tool, log=log)
    paths = tool_paths(compat_tool)
    return preserve_base(library_base_store(library_root), paths["sysbake"], paths["xattrs"], ident["base_id"],
                         log=log, source=tool_metadata(compat_tool))


def base_store_of(profile, data, library_root=None, managed=False):
    """(store, kind) where PROFILE's base lives: its profile.json records it;
    otherwise the Library for a Library launch, else the profile itself."""
    kind = ((data or {}).get("base") or {}).get("store") or ("library" if managed else "profile")
    if kind == "library":
        if not library_root:
            raise BaseError("base-unavailable", "This profile's Android base is kept in the Android Library, which "
                            "is not available. Connect the drive that holds it, then try again. Nothing was changed.")
        return library_base_store(library_root), kind
    return profile_base_store(profile), kind


def base_sources(base_id, current=None, log=None):
    """Installed tools whose verified base is exactly BASE_ID, the current
    tool first: [(sysbake, xattrs, tool metadata)]."""
    found = []
    if current is not None and current["ident"]["base_id"] == base_id:
        found.append((current["paths"]["sysbake"], current["paths"]["xattrs"], current["tool"]))
    for entry in tools_for(base_id=base_id, log=log):
        paths = tool_paths(Path(entry["path"]) / "compat_tool")
        if not any(os.path.realpath(paths["sysbake"]) == os.path.realpath(f[0]) for f in found):
            found.append((paths["sysbake"], paths["xattrs"], dict(tool_id=entry["tool_id"],
                                                                  display_name=entry["display_name"],
                                                                  path=entry["path"])))
    return found


def recover_base(profile, data, library_root=None, managed=False, current=None, log=None):
    """Confirmed recovery (or the one-time acquisition of a development
    profile): preserve PROFILE's pinned base again from an installed tool with
    exactly that verified base. A damaged copy is moved aside, never deleted;
    no other base is ever substituted. BaseError when it cannot be done."""
    base_id = data["runtime"]["base_id"]
    store, _ = base_store_of(profile, data, library_root, managed)
    sources = base_sources(base_id, current, log)
    if not sources:
        if library_root and (data.get("app") or {}).get("package"):
            raise BaseError("base-missing", missing_base_hint(data))
        raise BaseError("base-missing", f"No installed Lepton tool has the identical Android base {base_id[:12]}, "
                        "so it cannot be recovered. Install the tool the profile was made with "
                        f"({made_with(data)}), "
                        "then try again. Your game data is kept; nothing was changed.")
    store.mkdir(parents=True, exist_ok=True)
    with base_lock(store, base_id, exclusive=True, wait=0.0):
        found = check_base(store, base_id, full=True)
        if found["status"] == "ok":
            return Path(found["path"])
        if found["status"] == "corrupt":
            aside = store / f".damaged-{base_id[:12]}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
            os.rename(found["path"], aside)
            if log:
                log(f"The damaged copy of base {base_id[:12]} is kept for diagnosis in {aside}")
        sysbake, xattrs, tool = sources[0]
        return _preserve_locked(store, sysbake, xattrs, base_id, log, source=tool)


def _record_base(profile, data, kind, event):
    data = dict(data, base=dict(store=kind, preserved=now()))
    return write_profile(profile, data, event)


def _drop_other_profile_bases(profile, keep):
    """After a reset is committed: the bases of the profile's own store other
    than KEEP (damaged copies set aside for diagnosis stay)."""
    store = profile_base_store(profile)
    with contextlib.suppress(OSError):
        for entry in store.iterdir():
            if HEX64.fullmatch(entry.name) and entry.name != keep:
                with base_lock(store, entry.name, exclusive=True):
                    remove_tree(entry)


def hold_base(store, base_id, pid, out=sys.stdout):
    """A launch's shared hold on the base it mounts, until PID ends. Never
    waits for other apps: they hold it shared too."""
    try:
        with base_lock(store, base_id, exclusive=False, wait=10.0):
            print("locked", file=out, flush=True)
            with contextlib.suppress(OSError):
                out.close()
            wait_for_exit(pid)
            return 0
    except RuntimeError_ as exc:
        print(f"busy {exc}", file=out, flush=True)
        return 3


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
                keymint=manifest.get("keymint"), form_factor=manifest.get("form_factor"))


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


def consume_reconstruction_undo(profile, data):
    """Keep the provenance, but close the undo window before using the data."""
    if data and "reconstruction_undo" in data:
        data = dict(data)
        del data["reconstruction_undo"]
        write_profile(profile, data)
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
    """Names of Lepton containers whose profile is PROFILE."""
    containers, ok = host.lepton_containers()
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
                 log=lambda message: print(message, file=sys.stderr), rootfs=None, sysbake=None, xattrs=None,
                 managed=False):
    """Decide whether the launcher may mount PROFILE with this tool.

    Returns {"status": "ok"|"new"|"refused", "reason", "message", "base"}.
    "base" is the sysbake folder to mount: the profile's own preserved base
    (lepton-base/, or the Library's store for a Library profile; MANAGED is
    a Library launch). Reasons "base-missing" and "base-corrupt" tell a
    missing preserved base from a damaged one. Never changes anything (a
    base copied with new inodes gets a fresh stamp after full verification).
    A profile with Android data but no profile.json is refused as
    unsupported (reason "unsupported": made before the v0.5.0 baseline)."""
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
        if unpinned_data(profile):
            return dict(status="refused", reason="unsupported", stored=stored, message=UNSUPPORTED)
        return dict(status="new", base=own_base, image_id=ident["image_id"], base_id=ident["base_id"])
    pin = data["runtime"]
    operation = data.get("operation") if isinstance(data.get("operation"), dict) else {}
    # leptron migrate's validation boot is the one launch a migrating profile allows.
    migration_boot = data["state"] == "migrating" and operation.get("token") and \
        os.environ.get("LEPTON_MIGRATION") == operation["token"]
    if data["state"] != "ready" and not migration_boot:
        return dict(status="refused", reason="state", state=data["state"],
                    message=f"The profile is marked '{data['state']}' (an interrupted migration, import or "
                            "restore). " + state_hint(data["state"], library_root, (data.get("app") or {}).get("package") or package)
                            + " Nothing was changed.")
    if pin["image_id"] != ident["image_id"]:
        changed = seal_changes(paths["compat_tool"], ident) if compat_tool else None
        modified = (" This tool's Android image was changed after it was installed; install it again "
                    "(lepton_runtime.py verify shows what differs)." if changed and "image" in changed else "")
        return dict(status="refused", reason="image", stored=pin.get("legacy_fingerprint"),
                    pinned_image=pin["image_id"],
                    message=f"The profile needs Android image {pin['image_id'][:12]}; this tool has "
                            f"{ident['image_id'][:12]}. Select a tool with that image, or migrate the app explicitly (leptron profile migrate APP --runtime R, or lepton-runtime migrate plan for an Android Library app). Nothing was changed." + modified)
    try:
        store, kind = base_store_of(profile, data, library_root, managed)
    except BaseError as exc:
        return dict(status="refused", reason=exc.reason, message=str(exc))
    found = check_base(store, pin["base_id"])
    if found["status"] != "ok":
        return dict(status="refused", reason=f"base-{found['status']}", pinned_base=pin["base_id"],
                    store=str(store), recorded=bool(data.get("base")),
                    message=base_refusal(found, pin["base_id"], data, log,
                                         current=dict(ident=ident, paths=paths, tool=tool), profile=profile))
    base = str(Path(found["path"]) / "sysbake")
    log(f"Android base {pin['base_id'][:12]}: preserved copy in {found['path']}")
    # The legacy fingerprint file is no longer compared (R13): the image ID
    # covers the whole image and the base ID the whole preserved base, which
    # includes every input of the old fingerprint.
    expected = pin["legacy_fingerprint"]
    if package and (data.get("app") or {}).get("package") not in (None, package):
        return dict(status="refused", reason="package",
                    message=f"This profile belongs to {data['app']['package']}, not {package}; nothing was changed")
    if library_id and (data.get("app") or {}).get("library_id") not in (None, library_id):
        return dict(status="refused", reason="library-replaced",
                    message="This profile belongs to another Android Library. Reconnect that Library.")
    return dict(status="ok", base=base, base_id=pin["base_id"], base_store=str(store), profile_id=data["profile_id"],
                legacy_fingerprint=expected)


def state_hint(state, library_root=None, package=None):
    """How to finish or undo an interrupted operation, without Leptron where
    the runtime can (a Library app's migration)."""
    if state == "migrating":
        library = shlex.quote(str(library_root)) if library_root else "LIBRARY"
        return (f"Recover it with: lepton-runtime migrate recover --library {library} "
                f"--package {package or 'PACKAGE'} (in this tool's folder).")
    return "Restore a backup to undo it (leptron profile backups, then leptron profile restore)."


def recover_hint(profile=None, tool=None):
    """How to confirm a recovery, with Steam or without: Lepton's own words,
    which need no Leptron. TOOL: the install folder holding lepton-runtime."""
    command = "{}/lepton-runtime recover-base --profile {} --yes".format(
        shlex.quote(str(tool)) if tool else "TOOL_FOLDER", shlex.quote(str(profile)) if profile else "PROFILE")
    return ("To recover it, launch the game once with LEPTON_RECOVER_BASE=true %command% in its launch "
            f"options (Properties > General), then remove the option; or run: {command}. "
            "Your game data is kept.")


RECOVER_HINT = recover_hint()


def made_with(data):
    return (data.get("tool_hint") or {}).get("display_name") or "the tool named in the profile's baked/profile.json"


def missing_base_hint(data, package=None):
    package = package or data["app"]["package"]
    return (f'Install "{made_with(data)}" to recover data or reset the profile with '
            f'leptron profile remove {package} canonical.')


def base_refusal(found, base_id, data, log=None, current=None, profile=None):
    what = "is missing" if found["status"] == "missing" else f"is damaged ({found['problem']})"
    text = f"The profile's own Android base {base_id[:12]} {what}: {found['path']}. Nothing was changed. "
    try:
        sources = base_sources(base_id, current, log=log)
    except RuntimeError_:
        sources = []
    tool = Path(current["paths"]["compat_tool"]).parent if current else None
    if sources:
        return text + (f"An installed Lepton tool ({sources[0][2].get('display_name') or 'this one'}) has the "
                       "identical base. "
                       + recover_hint(profile, tool))
    package = (data.get("app") or {}).get("package")
    if package and profile and Path(profile).name == package and Path(profile).parent.name == "compatdata":
        return text + missing_base_hint(data)
    return text + ("No installed Lepton tool has the identical base; install the tool the profile was made with "
                   f"({made_with(data)}), then recover it. Your game data is kept. A different base is never "
                   "used instead.")


def _current(paths):
    try:
        ident = identity(paths["compat_tool"], rootfs=paths["rootfs"], sysbake=paths["sysbake"],
                         xattrs=paths["xattrs"])
    except RuntimeError_:
        return None
    return dict(ident=ident, paths=paths, tool=tool_metadata(paths["compat_tool"]))


def prepare_launch(profile, compat_tool=None, package=None, library_root=None, library_id=None, managed=False,
                   recover=False, log=lambda message: print(message, file=sys.stderr), rootfs=None, sysbake=None,
                   xattrs=None):
    """launch_check for a launch that holds PROFILE's lock, plus the base
    work it may do: a profile pinned by a v0.5.0 development build (no base
    record) acquires its base once, from an exact verified match only; with
    RECOVER (the user's confirmation), a missing or damaged preserved base is
    recovered from an installed tool with the identical verified base."""
    paths = tool_paths(compat_tool, rootfs, sysbake, xattrs)
    check = dict(package=package, library_root=library_root, library_id=library_id, log=log,
                 rootfs=paths["rootfs"], sysbake=paths["sysbake"], xattrs=paths["xattrs"], managed=managed)
    result = launch_check(profile, compat_tool, **check)
    if result.get("reason") not in ("base-missing", "base-corrupt"):
        if result["status"] == "ok":
            data = consume_reconstruction_undo(profile, read_profile(profile))
            if not data.get("base"):
                _record_base(profile, data, base_store_of(profile, data, library_root, managed)[1], "base preserved")
        return result
    data = read_profile(profile)
    acquire = result["reason"] == "base-missing" and not data.get("base")
    if not (acquire or recover):
        return result
    try:
        recover_base(profile, data, library_root, managed, current=_current(paths), log=log)
    except BaseError as exc:
        return dict(result, reason=exc.reason if exc.reason == "base-busy" else result["reason"],
                    message=str(exc))
    data = consume_reconstruction_undo(profile, read_profile(profile))
    _record_base(profile, data, base_store_of(profile, data, library_root, managed)[1],
                 "base preserved" if acquire else "base recovered")
    log("Android base " + ("preserved" if acquire else "recovered") + f" for {profile}")
    return launch_check(profile, compat_tool, **check)


def prepare_reset(profile, compat_tool=None, library_root=None, managed=False, log=None, rootfs=None,
                  sysbake=None, xattrs=None):
    """Before a confirmed reset deletes anything: preserve the current tool's
    base where PROFILE keeps bases, so the reset can be committed onto it."""
    paths = tool_paths(compat_tool, rootfs, sysbake, xattrs)
    ident = identity(paths["compat_tool"], rootfs=paths["rootfs"], sysbake=paths["sysbake"], xattrs=paths["xattrs"])
    try:
        data = read_profile(profile)
    except RuntimeError_:
        data = None
    store, _ = base_store_of(profile, data, library_root, managed)
    return preserve_base(store, paths["sysbake"], paths["xattrs"], ident["base_id"], log=log,
                         source=tool_metadata(paths["compat_tool"]))


def record_new(profile, compat_tool=None, package=None, library_id=None, rootfs=None, sysbake=None, xattrs=None,
               library_root=None, managed=False, log=None):
    """After the launcher created a new profile (or reset one): preserve this
    tool's base for it (lepton-base/, or the Library's store), then pin it to
    this tool's runtime. A reset keeps the profile id and its history, and
    drops the base it replaced only once the new pin is written."""
    if managed and library_root and package and not library_id:
        import lepton_library_core as core
        root = Path(library_root)
        if Path(profile) == root / core.PROFILES / package:
            library_id = core.check_marker(root)
    paths = tool_paths(compat_tool, rootfs, sysbake, xattrs)
    ident = identity(paths["compat_tool"], rootfs=paths["rootfs"], sysbake=paths["sysbake"], xattrs=paths["xattrs"])
    tool = tool_metadata(paths["compat_tool"])
    try:
        previous = read_profile(profile)
    except RuntimeError_:
        previous = None
    store, kind = base_store_of(profile, previous, library_root, managed)
    directory = preserve_base(store, paths["sysbake"], paths["xattrs"], ident["base_id"], log=log, source=tool)
    data = new_profile(ident, tool, package, library_id,
                       profile_id=previous["profile_id"] if previous else None,
                       history=previous.get("history", []) if previous else ())
    data["base"] = dict(store=kind, preserved=now())
    if previous:
        data["created"] = previous.get("created", data["created"])
    data = write_profile(profile, data, "reset" if previous else "created", tool=tool.get("tool_id"))
    if kind == "profile":
        _drop_other_profile_bases(profile, ident["base_id"])
    return dict(data, base_path=str(directory / "sysbake"))


# ---------------------------------------------------------------- command line

def shell_lines(result):
    """key=value lines for the launcher; values never contain newlines."""
    lines = []
    for key in ("status", "reason", "base", "base_id", "base_store", "profile_id", "stored", "legacy_fingerprint"):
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
    p.add_argument("--managed", action="store_true", help="an Android Library launch (base in the Library)")
    p.add_argument("--prepare", action="store_true",
                   help="the caller holds the profile lock: acquire a development profile's exact base once")
    p.add_argument("--recover", action="store_true",
                   help="with --prepare: the user confirmed recovering a missing or damaged preserved base")
    p = sub.add_parser("record-new")
    p.add_argument("profile")
    p.add_argument("--tool")
    p.add_argument("--rootfs")
    p.add_argument("--sysbake")
    p.add_argument("--package")
    p.add_argument("--library-id")
    p.add_argument("--library-root")
    p.add_argument("--managed", action="store_true")
    p = sub.add_parser("prepare-reset", help="preserve the current tool's base before a confirmed reset")
    p.add_argument("profile")
    p.add_argument("--tool")
    p.add_argument("--rootfs")
    p.add_argument("--sysbake")
    p.add_argument("--library-root")
    p.add_argument("--managed", action="store_true")
    p = sub.add_parser("recover-base", help="recover a profile's missing or damaged preserved base (confirmed)")
    p.add_argument("profile")
    p.add_argument("--tool", help="the tool to check the profile with (default: any installed tool)")
    p.add_argument("--library-root")
    p.add_argument("--managed", action="store_true")
    p.add_argument("--yes", action="store_true", help="confirm: copy the identical base from an installed tool")
    p = sub.add_parser("hold-base", help="hold a base shared while a launch uses it")
    p.add_argument("store")
    p.add_argument("base_id")
    p.add_argument("--pid", type=int, required=True)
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
    p = sub.add_parser("report", help="installed runtimes and, of the given profiles, those whose runtime is "
                       "missing (JSON)")
    p.add_argument("--profile", action="append", default=[], help="a profile to check (repeatable)")
    p = sub.add_parser("dependents", help="what removing tools means for the given profiles (JSON)")
    p.add_argument("tools", nargs="+", help="install folders about to be removed or replaced")
    p.add_argument("--profile", action="append", default=[], help="a profile to check (repeatable)")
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
            if args.prepare and not args.new:
                result = prepare_launch(args.profile, args.tool, args.package, args.library_root, args.library_id,
                                        managed=args.managed, recover=args.recover, log=log, rootfs=args.rootfs,
                                        sysbake=args.sysbake)
            else:
                result = launch_check(args.profile, args.tool, args.package, args.library_root, args.library_id,
                                      existing=not args.new, log=log, rootfs=args.rootfs, sysbake=args.sysbake,
                                      managed=args.managed)
            print(shell_lines(result))
            return 0 if result["status"] in ("ok", "new") else 4
        elif args.command == "record-new":
            if not (args.tool or args.rootfs):
                parser.error("record-new needs --tool or --rootfs")
            data = record_new(args.profile, args.tool, args.package, args.library_id, rootfs=args.rootfs,
                              sysbake=args.sysbake, library_root=args.library_root, managed=args.managed, log=log)
            print(f"base={data['base_path']}")
            print(f"profile_id={data['profile_id']}")
        elif args.command == "prepare-reset":
            if not (args.tool or args.rootfs):
                parser.error("prepare-reset needs --tool or --rootfs")
            print(prepare_reset(args.profile, args.tool, args.library_root, args.managed, log=log,
                                rootfs=args.rootfs, sysbake=args.sysbake))
        elif args.command == "recover-base":
            data = read_profile(args.profile)
            if not data:
                raise RuntimeError_(f"{args.profile} has no profile.json; there is no base to recover")
            store, _ = base_store_of(args.profile, data, args.library_root, args.managed)
            found = check_base(store, data["runtime"]["base_id"], full=True)
            if found["status"] == "ok":
                print(f"The preserved Android base of {args.profile} is complete and verified; nothing to do.")
                return 0
            print(base_refusal(found, data["runtime"]["base_id"], data, log))
            if not args.yes:
                print("Run again with --yes to recover it from the identical installed base.")
                return 4
            current = _current(tool_paths(Path(args.tool))) if args.tool else None
            recover_base(args.profile, data, args.library_root, args.managed, current=current, log=log)
            _record_base(args.profile, read_profile(args.profile),
                         base_store_of(args.profile, data, args.library_root, args.managed)[1], "base recovered")
            print("Recovered; the game can be launched again.")
        elif args.command == "hold-base":
            return hold_base(args.store, args.base_id, args.pid)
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
            print(json.dumps(runtime_report([dict(path=os.path.abspath(path)) for path in args.profile], log=log),
                             indent=2, sort_keys=True, default=str))
        elif args.command == "dependents":
            entries = dependents(args.tools, [dict(path=os.path.abspath(path)) for path in args.profile], log=log)
            print(json.dumps(dict(profiles=entries), indent=2, sort_keys=True, default=str))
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
