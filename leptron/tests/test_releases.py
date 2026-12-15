# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Releases: listing, downloading and verifying, with a fake transport.

No test reaches the network: every download goes through FakeTransport.
Signatures are made with a key generated for the test.
"""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock
import urllib.request

from support import HomeTestCase, ROOT

from leptron import cli, releases

BASE = "https://github.com/pjohno/lepton-x86_64/releases/download/"
HAVE_KEYGEN = shutil.which("ssh-keygen") is not None


class FakeTransport:
    def __init__(self, pages=None, files=None):
        self.pages = pages or {}
        self.files = files or {}
        self.downloads = []

    def get_json(self, url):
        releases.check_url(url)
        data = self.pages[url]
        if isinstance(data, Exception):
            raise data
        return data

    def download(self, url, destination, progress=None):
        releases.check_url(url)
        self.downloads.append(url.rsplit("/", 1)[-1])
        data = self.files[url]
        if isinstance(data, Exception):
            raise data
        with open(str(destination), "xb") as out:
            out.write(data)
        return len(data)


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Signer:
    def __init__(self, folder, namespace="lepton-release"):
        self.key = folder / "key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(self.key)],
                       check=True)
        public = (folder / "key.pub").read_text().split()
        self.keys = folder / "allowed_signers"
        self.keys.write_text('lepton-release namespaces="{}" {} {}\n'.format(namespace, public[0], public[1]))

    def sign(self, data, namespace="lepton-release"):
        path = self.key.parent / "to-sign"
        path.write_bytes(data)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(self.key), "-n", namespace, str(path)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        signature = Path(str(path) + ".sig").read_bytes()
        os.unlink(str(path) + ".sig")
        return signature


def published(tag, archive=b"archive bytes", installer=b"#!/bin/sh\nexit 0\n", signature=None,
              prerelease=False, manifest=None, sizes=None, extra=()):
    """(GitHub release item, {url: bytes}) for one release."""
    names = releases.asset_names(tag)
    if manifest is None:
        manifest = "{}  {}\n{}  {}\n".format(sha(archive), names["archive"], sha(installer), names["installer"])
    contents = {names["archive"]: archive, names["installer"]: installer, names["manifest"]: manifest.encode()}
    if signature is not None:
        contents[names["signature"]] = signature
    for name in extra:
        contents[name] = b"x"
    assets, files = [], {}
    for name, data in contents.items():
        url = BASE + tag + "/" + name
        size = (sizes or {}).get(name, len(data))
        assets.append({"name": name, "size": size, "state": "uploaded", "browser_download_url": url})
        files[url] = data
    item = {"tag_name": tag, "draft": False, "prerelease": prerelease, "published_at": "2026-12-01T10:00:00Z",
            "html_url": "https://github.com/pjohno/lepton-x86_64/releases/tag/" + tag, "assets": assets}
    return item, files


def manifest_for(tag, archive=b"archive bytes", installer=b"#!/bin/sh\nexit 0\n"):
    names = releases.asset_names(tag)
    return "{}  {}\n{}  {}\n".format(sha(archive), names["archive"], sha(installer), names["installer"]).encode()


class Versions(unittest.TestCase):
    def test_semantic_ordering(self):
        tags = ["v0.1.0", "v0.1.0-alpha.10", "v0.1.0-alpha", "v0.1.0-beta", "v0.1.0-alpha.2", "v0.2.0-rc.1",
                "v0.1.1", "v0.1.0-alpha.beta"]
        ordered = sorted(tags, key=lambda t: releases.Version(t))
        self.assertEqual(ordered, ["v0.1.0-alpha", "v0.1.0-alpha.2", "v0.1.0-alpha.10", "v0.1.0-alpha.beta",
                                   "v0.1.0-beta", "v0.1.0", "v0.1.1", "v0.2.0-rc.1"])

    def test_parse_accepts_with_and_without_v_and_rejects_others(self):
        self.assertEqual(releases.parse_version("0.5.0"), releases.Version("v0.5.0"))
        self.assertEqual(releases.parse_version("v0.5.0-separation-storage.1").pre, ("separation-storage", "1"))
        for bad in ("", None, "0.5", "v01.0.0", "latest", "v0.5.0-", "../v0.5.0"):
            self.assertIsNone(releases.parse_version(bad), bad)

    def test_prerelease_period_and_update_choice(self):
        items = [published(t, prerelease=releases.Version(t).is_prerelease)[0]
                 for t in ("v0.5.0-beta.1", "v0.5.0-rc.1")]
        found, _ = releases.parse_releases(items)
        self.assertEqual([r.tag for r in releases.offered(found)], ["v0.5.0-rc.1", "v0.5.0-beta.1"])
        items.append(published("v0.4.3")[0])
        items.append(published("v0.6.0-alpha", prerelease=True)[0])
        found, _ = releases.parse_releases(items)
        self.assertEqual([r.tag for r in releases.offered(found)], ["v0.4.3"])
        self.assertEqual(len(releases.offered(found, prereleases=True)), 4)
        # A stable Runtime is offered stable releases; a prerelease any newer one.
        self.assertEqual(releases.newest_after(found, releases.Version("v0.4.3")).tag, "v0.6.0-alpha")
        found_stable = [r for r in found] + releases.parse_releases([published("v0.5.0")[0]])[0]
        found_stable.sort(key=lambda r: r.version, reverse=True)
        self.assertEqual(releases.newest_after(found_stable, releases.Version("v0.4.3")).tag, "v0.5.0")
        self.assertEqual(releases.newest_after(found_stable, releases.Version("v0.5.0-rc.1")).tag, "v0.6.0-alpha")
        self.assertIsNone(releases.newest_after(found_stable, releases.Version("v0.6.0-alpha")))


class Listing(unittest.TestCase):
    def test_only_complete_base_bundles_are_offered(self):
        good = published("v0.5.0")[0]
        draft = dict(published("v0.5.1")[0], draft=True)
        unpublished = dict(published("v0.5.2")[0], published_at=None)
        odd_tag = published("nightly")[0]
        extra = published("v0.4.9", extra=["lepton-x86_64-v0.4.9-gapps.tar.gz"])[0]
        missing = published("v0.4.8")[0]
        missing["assets"] = [a for a in missing["assets"] if not a["name"].endswith(".install.sh")]
        uploading = published("v0.4.7")[0]
        uploading["assets"][0]["state"] = "starter"
        found, skipped = releases.parse_releases([good, draft, unpublished, odd_tag, extra, missing, uploading])
        self.assertEqual([r.tag for r in found], ["v0.5.0"])
        self.assertEqual(sorted(t for t, _ in skipped), ["nightly", "v0.4.7", "v0.4.8", "v0.4.9"])

    def test_pages_are_followed_and_a_bad_answer_is_an_error(self):
        second = releases.API + "&page=2"
        transport = FakeTransport(pages={releases.API: ([published("v0.5.0")[0]], second),
                                         second: ([published("v0.4.0")[0]], None)})
        found, _ = releases.fetch(transport)
        self.assertEqual([r.tag for r in found], ["v0.5.0", "v0.4.0"])
        with self.assertRaises(releases.ReleaseError) as caught:
            releases.fetch(FakeTransport(pages={releases.API: ({"message": "nope"}, None)}))
        self.assertEqual(caught.exception.reason, "network")


class Addresses(unittest.TestCase):
    def test_only_https_to_githubs_release_hosts(self):
        for url in (BASE + "v0.5.0/x", "https://objects.githubusercontent.com/x",
                    "https://release-assets.githubusercontent.com/x"):
            self.assertEqual(releases.check_url(url), url)
        for url in ("http://github.com/x", "https://example.com/x", "https://github.com.example.com/x",
                    "ftp://github.com/x", "file:///etc/passwd", "https://evil@example.com/x"):
            with self.assertRaises(releases.ReleaseError, msg=url) as caught:
                releases.check_url(url)
            self.assertEqual(caught.exception.reason, "address")

    def test_redirects_are_checked(self):
        handler = releases._SafeRedirect()
        request = urllib.request.Request(BASE + "v0.5.0/x")
        allowed = handler.redirect_request(request, None, 302, "Found", {}, "https://objects.githubusercontent.com/y")
        self.assertIsNotNone(allowed)
        for target in ("http://objects.githubusercontent.com/y", "https://example.com/y"):
            with self.assertRaises(releases.ReleaseError):
                handler.redirect_request(request, None, 302, "Found", {}, target)

    def test_the_transport_refuses_before_connecting(self):
        transport = releases.Transport()
        with mock.patch.object(transport.opener, "open", side_effect=AssertionError("connected")):
            with self.assertRaises(releases.ReleaseError):
                transport.get_json("http://api.github.com/repos/x")


class Downloads(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.patch = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.target = self.home / ".cache/leptron/downloads/v0.5.0"
        if HAVE_KEYGEN:
            self.signer = Signer(self.work)

    def release(self, **kwargs):
        item, files = published("v0.5.0", **kwargs)
        found, skipped = releases.parse_releases([item])
        self.assertEqual(skipped, [])
        return found[0], FakeTransport(files=files)

    def leftovers(self):
        return sorted(p.name for p in self.target.iterdir()) if self.target.exists() else []

    def test_unsigned_release_is_verified_by_checksum_and_marked_unsigned(self):
        release, transport = self.release()
        verified = releases.download(release, self.target, transport, keys=os.devnull)
        self.assertEqual(verified.trust, "unsigned")
        self.assertTrue(verified.installer_intact())
        self.assertEqual(self.leftovers(), sorted(releases.asset_names("v0.5.0")[k]
                                                  for k in ("archive", "installer", "manifest")))
        self.assertEqual(os.stat(str(self.target)).st_mode & 0o777, 0o700)

    @unittest.skipUnless(HAVE_KEYGEN, "ssh-keygen is needed")
    def test_signatures_valid_invalid_wrong_namespace_and_unverifiable(self):
        good = self.signer.sign(manifest_for("v0.5.0"))
        release, transport = self.release(signature=good)
        self.assertEqual(releases.download(release, self.target, transport, keys=self.signer.keys).trust, "signed")
        shutil.rmtree(str(self.target))
        cases = {
            "another manifest": self.signer.sign(b"something else"),
            "wrong namespace": self.signer.sign(manifest_for("v0.5.0"), namespace="file"),
            "garbage": b"-----BEGIN SSH SIGNATURE-----\nnot one\n-----END SSH SIGNATURE-----\n",
        }
        for name, signature in cases.items():
            with self.subTest(name):
                release, transport = self.release(signature=signature)
                with self.assertRaises(releases.ReleaseError) as caught:
                    releases.download(release, self.target, transport, keys=self.signer.keys)
                self.assertEqual(caught.exception.reason, "signature-invalid")
                self.assertEqual(self.leftovers(), [], "nothing is kept")
                # Refused before the installer or archive is downloaded.
                names = releases.asset_names("v0.5.0")
                self.assertEqual(transport.downloads, [names["manifest"], names["signature"]])
        # A signed release without a key to check it is refused, not unsigned.
        release, transport = self.release(signature=good)
        with self.assertRaises(releases.ReleaseError) as caught:
            releases.download(release, self.target, transport, keys=os.devnull)
        self.assertEqual(caught.exception.reason, "no-release-key")

    @unittest.skipUnless(HAVE_KEYGEN, "ssh-keygen is needed")
    def test_a_signature_by_another_key_is_invalid(self):
        (self.work / "other").mkdir()
        other = Signer(self.work / "other")
        release, transport = self.release(signature=other.sign(manifest_for("v0.5.0")))
        with self.assertRaises(releases.ReleaseError) as caught:
            releases.download(release, self.target, transport, keys=self.signer.keys)
        self.assertEqual(caught.exception.reason, "signature-invalid")

    def test_manifest_must_list_exactly_the_archive_and_installer(self):
        names = releases.asset_names("v0.5.0")
        archive, installer = b"archive bytes", b"#!/bin/sh\nexit 0\n"
        for name, manifest in {
            "missing installer": "{}  {}\n".format(sha(archive), names["archive"]),
            "extra file": "{}  {}\n{}  {}\n{}  other\n".format(sha(archive), names["archive"], sha(installer),
                                                               names["installer"], sha(b"")),
            "malformed": "not a checksum\n",
            "duplicate": "{0}  {1}\n{0}  {1}\n".format(sha(archive), names["archive"]),
        }.items():
            with self.subTest(name):
                release, transport = self.release(manifest=manifest)
                with self.assertRaises(releases.ReleaseError) as caught:
                    releases.download(release, self.target, transport, keys=os.devnull)
                self.assertEqual(caught.exception.reason, "manifest")
                self.assertEqual(self.leftovers(), [])

    def test_checksum_mismatch_and_truncated_downloads_keep_nothing(self):
        names = releases.asset_names("v0.5.0")
        manifest = manifest_for("v0.5.0", archive=b"the real archive")
        release, transport = self.release(archive=b"an altered archive", manifest=manifest.decode())
        with self.assertRaises(releases.ReleaseError) as caught:
            releases.download(release, self.target, transport, keys=os.devnull)
        self.assertEqual(caught.exception.reason, "checksum")
        self.assertNotIn(names["archive"], self.leftovers())
        release, transport = self.release(sizes={names["archive"]: 999})
        with self.assertRaises(releases.ReleaseError) as caught:
            releases.download(release, self.target, transport, keys=os.devnull)
        self.assertEqual(caught.exception.reason, "incomplete")
        self.assertNotIn(names["archive"], self.leftovers())
        release, transport = self.release()
        transport.files[BASE + "v0.5.0/" + names["archive"]] = ConnectionResetError("reset")
        with self.assertRaises(releases.ReleaseError) as caught:
            releases.download(release, self.target, transport, keys=os.devnull)
        self.assertEqual(caught.exception.reason, "network")
        self.assertNotIn(names["archive"], self.leftovers())
        self.assertFalse([n for n in self.leftovers() if n.startswith(".partial-")])

    def test_an_earlier_download_is_checked_again_and_reused_only_if_it_matches(self):
        names = releases.asset_names("v0.5.0")
        release, transport = self.release()
        releases.download(release, self.target, transport, keys=os.devnull)
        release, transport = self.release()
        releases.download(release, self.target, transport, keys=os.devnull)
        self.assertEqual(transport.downloads, [names["manifest"]])
        # A damaged earlier copy is downloaded again, never used.
        (self.target / names["archive"]).write_bytes(b"damaged")
        release, transport = self.release()
        verified = releases.download(release, self.target, transport, keys=os.devnull)
        self.assertEqual(transport.downloads, [names["manifest"], names["archive"]])
        self.assertEqual(verified.archive.read_bytes(), b"archive bytes")

    def test_the_download_folder_must_be_private_and_inside_the_home(self):
        outside = self.work / "outside"
        with self.assertRaises(releases.ReleaseError):
            releases.private_dir(outside)
        link = self.home / "link"
        os.symlink(str(self.home), str(link))
        with self.assertRaises(releases.ReleaseError):
            releases.private_dir(link)
        shared = self.home / "shared"
        shared.mkdir()
        os.chmod(str(shared), 0o777)
        with self.assertRaises(releases.ReleaseError):
            releases.private_dir(shared)

    def test_installer_changed_after_verification_is_noticed(self):
        release, transport = self.release()
        verified = releases.download(release, self.target, transport, keys=os.devnull)
        verified.installer.write_bytes(b"#!/bin/sh\nrm -rf ~\n")
        self.assertFalse(verified.installer_intact())


class Files(HomeTestCase):
    def setUp(self):
        super().setUp()
        self.folder = self.work / "bundle"
        self.folder.mkdir()
        self.names = releases.file_names(self.folder / "lepton-x86_64-v0.5.0-dev.1.tar.gz")
        (self.folder / self.names["archive"]).write_bytes(b"archive")
        (self.folder / self.names["installer"]).write_bytes(b"installer")
        (self.folder / self.names["manifest"]).write_text("{}  {}\n{}  {}\n".format(
            sha(b"archive"), self.names["archive"], sha(b"installer"), self.names["installer"]))

    def test_names_beside_the_archive(self):
        self.assertEqual(self.names["installer"], "lepton-x86_64-v0.5.0-dev.1.install.sh")
        with self.assertRaises(releases.ReleaseError):
            releases.file_names("bundle.zip")

    def test_unsigned_signed_and_invalid(self):
        archive = self.folder / self.names["archive"]
        self.assertEqual(releases.verify_files(archive, keys=os.devnull).trust, "unsigned")
        if HAVE_KEYGEN:
            signer = Signer(self.work)
            manifest = (self.folder / self.names["manifest"]).read_bytes()
            signature = self.folder / self.names["signature"]
            signature.write_bytes(signer.sign(manifest))
            self.assertEqual(releases.verify_files(archive, keys=signer.keys).trust, "signed")
            signature.write_bytes(signer.sign(b"other"))
            with self.assertRaises(releases.ReleaseError) as caught:
                releases.verify_files(archive, keys=signer.keys)
            self.assertEqual(caught.exception.reason, "signature-invalid")

    def test_missing_or_damaged_files(self):
        archive = self.folder / self.names["archive"]
        (self.folder / self.names["installer"]).write_bytes(b"changed")
        with self.assertRaises(releases.ReleaseError) as caught:
            releases.verify_files(archive, keys=os.devnull)
        self.assertEqual(caught.exception.reason, "checksum")
        (self.folder / self.names["installer"]).unlink()
        with self.assertRaises(releases.ReleaseError) as caught:
            releases.verify_files(archive, keys=os.devnull)
        self.assertEqual(caught.exception.reason, "bundle-incomplete")


class ShippedKey(unittest.TestCase):
    def test_leptron_ships_the_lepton_release_key(self):
        keys = releases.release_keys()
        self.assertEqual(keys, ROOT / "keys" / "allowed_signers")
        line = [l for l in keys.read_text().splitlines() if l and not l.startswith("#")]
        self.assertEqual(len(line), 1)
        self.assertTrue(line[0].startswith('lepton-release namespaces="lepton-release" ssh-ed25519 '))


class AvailableCommand(HomeTestCase):
    def run_cli(self, transport, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=False), \
                mock.patch.object(releases, "Transport", return_value=transport), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for name in ("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "LEPTRON_STEAM_ROOT"):
                os.environ.pop(name, None)
            code = cli.main(["runtime", "available"] + list(args))
        return code, out.getvalue(), err.getvalue()

    def transport(self):
        items = [published("v0.4.3")[0], published("v0.5.0-rc.1", prerelease=True)[0]]
        return FakeTransport(pages={releases.API: (items, None)})

    def test_lists_stable_releases_and_counts_hidden_prereleases(self):
        code, out, err = self.run_cli(self.transport(), "--json")
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual([r["version"] for r in result["releases"]], ["v0.4.3"])
        self.assertEqual(result["hidden_prereleases"], 1)
        self.assertFalse(result["releases"][0]["installed"])
        code, out, err = self.run_cli(self.transport(), "--prereleases")
        self.assertEqual(code, 0, err)
        self.assertIn("0.5.0-rc.1", out)
        self.assertIn("prerelease", out)

    def test_a_network_failure_is_explained(self):
        failing = FakeTransport(pages={releases.API: releases.ReleaseError("network", "No connection.")})
        code, out, err = self.run_cli(failing)
        self.assertEqual(code, 1)
        self.assertIn("Leptron could not list Lepton Runtime releases", err)
        self.assertIn("Next: Check the internet connection", err)
        code, out, err = self.run_cli(failing, "--json")
        self.assertEqual(json.loads(out)["reason"], "network")


if __name__ == "__main__":
    unittest.main()
