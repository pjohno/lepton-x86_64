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
it. Launches hold it through a helper (hold-lock) that ends with the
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
    labels Android sees live there, not in the files)."""
    combined = hashlib.sha256()
    combined.update(content_digest(sysbake).encode())
    combined.update(b"\0")
    combined.update((file_digest(xattrs) or "no-xattrs").encode())
    return combined.hexdigest()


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
    }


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
                gapps=manifest.get("gapps"), translator=manifest.get("translator"))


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

@contextlib.contextmanager
def profile_lock(profile, wait=0.0):
    """Exclusive lock on the profile folder; Busy if another launch or
    operation holds it. The descriptor is not inherited by child processes."""
    profile = Path(profile)
    try:
        fd = os.open(profile, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError as exc:
        raise RuntimeError_(f"Cannot open profile {profile}: {exc.strerror}") from None
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Busy(f"{profile} is in use by a running app or another Lepton operation. "
                               "Quit the app or wait for the operation to finish; nothing was changed.") from None
                time.sleep(0.2)
        yield fd
    finally:
        os.close(fd)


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
                 log=lambda message: print(message, file=sys.stderr), rootfs=None, sysbake=None, xattrs=None):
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
                data = write_profile(profile, data, "adopted", tool=tool.get("tool_id"),
                                     note="existing profile recognised by its runtime fingerprint")
            except OSError as exc:
                return dict(status="refused", reason="metadata", message=f"Cannot record profile.json: {exc}")
            log(f"Profile adopted: id {data['profile_id']}; image {ident['image_id'][:12]}; base {ident['base_id'][:12]}")
            return dict(status="ok", base=own_base, profile_id=data["profile_id"])
        return dict(status="refused", reason="fingerprint", stored=stored,
                    message="The profile's runtime fingerprint does not match this tool")
    pin = data["runtime"]
    if data["state"] != "ready":
        return dict(status="refused", reason="state", state=data["state"],
                    message=f"The profile is marked '{data['state']}' (an interrupted migration, import or "
                            "restore). Run: leptron profiles recover. Nothing was changed.")
    if pin["image_id"] != ident["image_id"]:
        return dict(status="refused", reason="image", stored=pin.get("legacy_fingerprint"),
                    pinned_image=pin["image_id"],
                    message=f"The profile needs Android image {pin['image_id'][:12]}; this tool has "
                            f"{ident['image_id'][:12]}. Select a tool with that image, or migrate the app "
                            "explicitly (leptron migrate). Nothing was changed.")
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
