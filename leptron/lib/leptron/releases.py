# SPDX-License-Identifier: MIT
# Copyright (c) 2026, Valve Corporation
# Copyright (c) 2026 The Leptron contributors
# Valve's licence notice: LICENSES/Valve-MIT.txt
"""Published Lepton Runtime releases: listing, downloading and verifying.

Derived from Lepton's release manager; PROVENANCE.md names the source file
and revision. Nothing here installs anything or runs downloaded code.

Trust:
- Only https, only GitHub's release hosts, also after redirects.
- A release's .sha256 manifest lists exactly its archive and installer, and
  both must match it. Files are written under temporary names and kept only
  once verified; a partial file is never used.
- Leptron ships the Lepton release key (keys/allowed_signers). A signed
  release must carry a valid signature by that key: an invalid signature is
  refused, always, and is never treated as unsigned. A release without a
  signature is "unsigned": checksums only show the files were not damaged,
  so installing one needs the person's explicit confirmation.
"""
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import leptron

REPOSITORY = "pjohno/lepton-x86_64"
API = "https://api.github.com/repos/%s/releases?per_page=100" % REPOSITORY
ALLOWED_HOSTS = frozenset({
    "api.github.com", "github.com", "objects.githubusercontent.com",
    "release-assets.githubusercontent.com", "github-releases.githubusercontent.com"})
PREFIX = "lepton-x86_64-"
LEGACY_PREFIX = "lepton-x86_64-steamdeck-"
SIGNATURE_NAMESPACE = "lepton-release"
SIGNER = "lepton-release"
KEYS = leptron.PROGRAM / "keys" / "allowed_signers"
MANIFEST_LIMIT = 4096
SIGNATURE_LIMIT = 16384
_IDENT = r"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-(%s(?:\.%s)*))?" % (_IDENT, _IDENT))
SHA256_LINE = re.compile(r"([0-9a-f]{64}) [ *](\S+)")


class ReleaseError(Exception):
    """A problem to explain; nothing was installed. `reason` is stable."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason
        self.message = message


# ---------------------------------------------------------------- versions

@functools.total_ordering
class Version:
    """vMAJOR.MINOR.PATCH[-PRERELEASE], ordered by Semantic Versioning 2.0:
    v0.1.0-alpha < v0.1.0-alpha.2 < v0.1.0-alpha.10 < v0.1.0-beta < v0.1.0."""

    def __init__(self, tag):
        match = TAG.fullmatch(tag or "")
        if not match:
            raise ValueError("not a Lepton release version: %r" % tag)
        self.tag = tag
        self.core = tuple(int(match.group(i)) for i in (1, 2, 3))
        self.pre = tuple(match.group(4).split(".")) if match.group(4) else ()

    @property
    def is_prerelease(self):
        return bool(self.pre)

    def key(self):
        pre = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in self.pre)
        return self.core + ((0, pre) if self.pre else (1, ()),)

    def __eq__(self, other):
        return self.key() == other.key()

    def __lt__(self, other):
        return self.key() < other.key()

    def __hash__(self):
        return hash(self.key())

    def __str__(self):
        return self.tag


def parse_version(text):
    """A Version from "v0.5.0" or "0.5.0"; None if it is not one."""
    text = str(text or "")
    try:
        return Version(text if text.startswith("v") else "v" + text)
    except ValueError:
        return None


def asset_names(tag, prefix=PREFIX):
    archive = prefix + tag + ".tar.gz"
    return {"archive": archive, "manifest": archive + ".sha256",
            "installer": prefix + tag + ".install.sh", "signature": archive + ".sha256.sig"}


def file_names(archive):
    """The names beside a bundle archive NAME.tar.gz given as a file."""
    name = Path(archive).name
    if not name.endswith(".tar.gz") or name == ".tar.gz":
        raise ReleaseError("usage", "A Lepton Runtime bundle is a .tar.gz file: %s" % archive)
    stem = name[:-len(".tar.gz")]
    return {"archive": name, "manifest": name + ".sha256",
            "installer": stem + ".install.sh", "signature": name + ".sha256.sig"}


# ---------------------------------------------------------------- network

def check_url(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "").lower() not in ALLOWED_HOSTS:
        raise ReleaseError("address", "Leptron refused to download from an unexpected address: %s" % url)
    return url


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Transport:
    """HTTPS access to GitHub, anonymous. Tests use a fake with the same two
    methods; every address is checked before it is opened."""

    def __init__(self):
        self.opener = urllib.request.build_opener(_SafeRedirect)
        self.user_agent = "leptron/%s" % leptron.__version__

    def _open(self, url, accept):
        request = urllib.request.Request(check_url(url), headers={"User-Agent": self.user_agent, "Accept": accept})
        try:
            return self.opener.open(request, timeout=30)
        except urllib.error.HTTPError as exc:
            if exc.code == 429 or (exc.code == 403 and exc.headers.get("X-RateLimit-Remaining") == "0"):
                reset = exc.headers.get("X-RateLimit-Reset")
                when = time.strftime("%H:%M", time.localtime(int(reset))) if reset and reset.isdigit() else "later"
                raise ReleaseError("network", "GitHub's limit for anonymous requests was reached. "
                                   "Try again after %s." % when) from None
            raise ReleaseError("network", "GitHub answered %d (%s) for %s" % (exc.code, exc.reason, url)) from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, ReleaseError):
                raise exc.reason from None
            raise ReleaseError("network", "Leptron could not connect to GitHub (%s). Check the internet "
                               "connection and try again." % exc.reason) from None
        except ReleaseError:
            raise
        except OSError as exc:
            raise ReleaseError("network", "Leptron could not connect to GitHub (%s)." % exc) from None

    def get_json(self, url):
        """(data, next page URL or None)."""
        with self._open(url, "application/vnd.github+json") as response:
            data = json.loads(response.read().decode("utf-8"))
            link = response.headers.get("Link") or ""
        match = re.search(r'<([^>]+)>;\s*rel="next"', link)
        return data, (match.group(1) if match else None)

    def download(self, url, destination, progress=None):
        """Write url into the new file destination; the number of bytes."""
        written = 0
        with self._open(url, "application/octet-stream") as response, open(str(destination), "xb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                written += len(chunk)
                if progress:
                    progress(written, total)
        return written


# ---------------------------------------------------------------- releases

class Release:
    def __init__(self, tag, version, prerelease, published, assets, url, names):
        self.tag, self.version, self.published, self.assets, self.url = tag, version, published, assets, url
        self.prerelease = bool(prerelease) or version.is_prerelease
        self.names = names
        self.signed = names["signature"] in assets

    @property
    def date(self):
        return (self.published or "")[:10] or None

    @property
    def size(self):
        return int(self.assets[self.names["archive"]].get("size") or 0)

    def as_dict(self):
        return {"version": self.tag, "published": self.date, "prerelease": self.prerelease,
                "signed": self.signed, "size": self.size, "url": self.url or None}


def parse_releases(items):
    """Published releases holding exactly a Lepton base bundle, newest first,
    and (tag, reason) for each published release left out."""
    releases, skipped = [], []
    for item in items:
        if not isinstance(item, dict) or item.get("draft") or not item.get("published_at"):
            continue
        tag = item.get("tag_name") or ""
        version = parse_version(tag) if tag.startswith("v") else None
        if version is None:
            skipped.append((tag, "not a Lepton version tag"))
            continue
        names = asset_names(tag)
        assets = {a.get("name"): a for a in item.get("assets") or [] if isinstance(a, dict)}
        legacy = asset_names(tag, LEGACY_PREFIX)
        if assets and set(assets) <= set(legacy.values()):
            names = legacy
        unexpected = sorted(str(n) for n in assets if n not in names.values())
        missing = [names[k] for k in ("archive", "manifest", "installer") if names[k] not in assets]
        incomplete = sorted(str(n) for n, a in assets.items() if a.get("state", "uploaded") != "uploaded")
        if unexpected or missing or incomplete:
            skipped.append((tag, "unexpected files %s" % unexpected if unexpected else
                            "missing %s" % (missing or incomplete)))
            continue
        releases.append(Release(tag, version, item.get("prerelease"), item.get("published_at"),
                                assets, item.get("html_url", ""), names))
    releases.sort(key=lambda r: r.version, reverse=True)
    return releases, skipped


def fetch(transport=None, pages=5):
    transport = transport or Transport()
    items, url = [], API
    while url and pages:
        data, url = transport.get_json(url)
        if not isinstance(data, list):
            raise ReleaseError("network", "GitHub's release list had an unexpected form.")
        items += data
        pages -= 1
    return parse_releases(items)


def offered(releases, prereleases=False):
    """What `runtime available` shows: stable releases, and prereleases when
    asked or while no stable release exists yet (the prerelease period)."""
    if prereleases or not any(not r.prerelease for r in releases):
        return list(releases)
    return [r for r in releases if not r.prerelease]


def newest_after(releases, version=None):
    """The newest release newer than version (a Version or None). A stable
    version is offered only stable releases while one exists."""
    newer = [r for r in releases if version is None or r.version > version]
    if version is None or not version.is_prerelease:
        newer = [r for r in newer if not r.prerelease] or newer
    return newer[0] if newer else None


def find(releases, wanted):
    version = parse_version(wanted)
    return next((r for r in releases if version is not None and r.version == version), None)


# ---------------------------------------------------------------- verification

def sha256_file(path):
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def parse_manifest(text, names):
    """{name: sha256}; the manifest must list exactly the archive and installer."""
    sums = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        match = SHA256_LINE.fullmatch(line.strip())
        if not match or match.group(2) in sums:
            raise ReleaseError("manifest", "The release's checksum file is malformed.")
        sums[match.group(2)] = match.group(1)
    if set(sums) != {names["archive"], names["installer"]}:
        raise ReleaseError("manifest", "The release's checksum file does not list exactly the archive and "
                           "the installer.")
    return sums


def release_keys(keys=None):
    """The allowed_signers file Leptron trusts; None if it lists no key."""
    path = Path(keys) if keys is not None else KEYS
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    return path if any(l.strip() and not l.lstrip().startswith("#") for l in lines) else None


def verify_signature(manifest, signature, keys):
    """Raise unless signature is a valid lepton-release signature of manifest
    by a key in keys. An invalid signature is always refused."""
    keygen = shutil.which("ssh-keygen")
    if not keygen:
        raise ReleaseError("no-ssh-keygen", "Checking a release signature needs ssh-keygen (OpenSSH). "
                           "Nothing was installed.")
    with open(str(manifest), "rb") as data:
        result = subprocess.run([keygen, "-Y", "verify", "-f", str(keys), "-I", SIGNER,
                                 "-n", SIGNATURE_NAMESPACE, "-s", str(signature)],
                                stdin=data, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                universal_newlines=True)
    if result.returncode != 0:
        raise ReleaseError("signature-invalid", "The release's signature is not valid, so it may not come from "
                           "the Lepton project. Leptron deleted the download and changed nothing.")


def check_signature(manifest, signature, keys):
    """"signed" (valid) or "unsigned" (no signature). Never "unsigned" for a
    signature that is present: it is valid, or refused."""
    if signature is None:
        return "unsigned"
    if keys is None:
        raise ReleaseError("no-release-key", "This Leptron has no Lepton release key, so it cannot check the "
                           "release's signature. Reinstall Leptron.")
    if os.path.getsize(str(signature)) > SIGNATURE_LIMIT:
        raise ReleaseError("signature-invalid", "The release's signature file is too large to be one.")
    verify_signature(manifest, signature, keys)
    return "signed"


class Verified:
    """A bundle whose files match its manifest. `trust` is "signed" or
    "unsigned"; `installer_sha256` is re-checked before it is run."""

    def __init__(self, directory, names, sums, trust):
        self.directory, self.names, self.sums, self.trust = Path(directory), names, sums, trust
        self.archive = self.directory / names["archive"]
        self.installer = self.directory / names["installer"]
        self.installer_sha256 = sums[names["installer"]]

    def installer_intact(self):
        return (self.installer.is_file() and not self.installer.is_symlink()
                and sha256_file(self.installer) == self.installer_sha256)


def private_dir(directory):
    """Create directory (0700) inside the home; refuse a link or a folder
    that is not the user's own."""
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = os.lstat(str(directory))
    home = os.path.realpath(os.path.expanduser("~"))
    resolved = os.path.realpath(str(directory))
    if (directory.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o022
            or not resolved.startswith(home + os.sep)):
        raise ReleaseError("download-folder", "Leptron refused to download into %s." % directory)
    return Path(resolved)


def _intact(path, digest):
    return path.is_file() and not path.is_symlink() and sha256_file(path) == digest


def download(release, directory, transport=None, keys=None, progress=None):
    """Download (or reuse verified copies of) a release's bundle into
    directory. Returns Verified. Raises ReleaseError and keeps nothing new
    that is not verified."""
    transport = transport or Transport()
    directory = private_dir(directory)
    keys = release_keys(keys)
    names = release.names
    work = Path(tempfile.mkdtemp(prefix=".partial-", dir=str(directory)))
    try:
        manifest = work / names["manifest"]
        _fetch(transport, release, "manifest", manifest)
        if manifest.stat().st_size > MANIFEST_LIMIT:
            raise ReleaseError("manifest", "The release's checksum file is too large.")
        signature = None
        if release.signed:
            signature = work / names["signature"]
            _fetch(transport, release, "signature", signature)
        trust = check_signature(manifest, signature, keys)
        sums = parse_manifest(manifest.read_text(encoding="utf-8", errors="replace"), names)
        needed = sum(int(release.assets[names[k]].get("size") or 0) for k in ("installer", "archive")
                     if not _intact(directory / names[k], sums[names[k]]))
        free = shutil.disk_usage(str(directory)).free
        if needed and free < needed + 256 * 1024 ** 2:
            raise ReleaseError("space", "Not enough free space in %s: %.1f GB needed, %.1f GB free."
                               % (directory, needed / 1e9, free / 1e9))
        for key in ("installer", "archive"):
            name, final = names[key], directory / names[key]
            if _intact(final, sums[name]):
                continue
            part = work / name
            _fetch(transport, release, key, part, progress)
            size = int(release.assets[name].get("size") or 0)
            if size and part.stat().st_size != size:
                raise ReleaseError("incomplete", "%s is incomplete (%d of %d bytes). Leptron deleted it and "
                                   "changed nothing; try again." % (name, part.stat().st_size, size))
            if sha256_file(part) != sums[name]:
                raise ReleaseError("checksum", "%s did not match its published checksum, so Leptron deleted it "
                                   "and changed nothing." % name)
            os.replace(str(part), str(final))
        os.replace(str(manifest), str(directory / names["manifest"]))
        stale = directory / names["signature"]
        if signature is not None:
            os.replace(str(signature), str(stale))
        elif stale.exists() or stale.is_symlink():
            stale.unlink()
        return Verified(directory, names, sums, trust)
    finally:
        shutil.rmtree(str(work), ignore_errors=True)


def _fetch(transport, release, key, destination, progress=None):
    asset = release.assets[release.names[key]]
    url = asset.get("browser_download_url") or ""
    check_url(url)
    try:
        transport.download(url, destination, progress)
    except ReleaseError:
        raise
    except OSError as exc:
        raise ReleaseError("network", "The download of %s was interrupted (%s). Nothing was installed; try "
                           "again." % (release.names[key], exc)) from None


def verify_files(archive, keys=None):
    """Verify a bundle given as a file: NAME.tar.gz with NAME.install.sh and
    NAME.tar.gz.sha256 beside it, and NAME.tar.gz.sha256.sig when signed."""
    archive = Path(archive)
    names = file_names(archive)
    directory = archive.parent
    for key in ("archive", "installer", "manifest"):
        path = directory / names[key]
        if not path.is_file() or path.is_symlink():
            raise ReleaseError("bundle-incomplete", "%s is missing beside the archive (a bundle is NAME.tar.gz "
                               "with NAME.install.sh and NAME.tar.gz.sha256)." % names[key])
    manifest = directory / names["manifest"]
    if manifest.stat().st_size > MANIFEST_LIMIT:
        raise ReleaseError("manifest", "The bundle's checksum file is too large.")
    signature = directory / names["signature"]
    present = signature.exists() or signature.is_symlink()
    if present and (signature.is_symlink() or not signature.is_file()):
        raise ReleaseError("signature-invalid", "The bundle's signature is not a regular file.")
    trust = check_signature(manifest, signature if present else None, release_keys(keys))
    sums = parse_manifest(manifest.read_text(encoding="utf-8", errors="replace"), names)
    for key in ("installer", "archive"):
        if sha256_file(directory / names[key]) != sums[names[key]]:
            raise ReleaseError("checksum", "%s does not match the bundle's checksum file (damaged or altered). "
                               "Nothing was installed." % names[key])
    return Verified(directory, names, sums, trust)
