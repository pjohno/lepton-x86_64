#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Android Library storage, staging and package-manager transaction regressions.

The Runtime's side (lepton_library_core, android-library-runtime) is the
subject; Libraries are written with the test fixture tests/fixtures/
android_library.py, the writer Lepton used before Leptron took it over.

Package metadata comes from a stand-in for the bundled apk-info-extractor
(--json) that reads a JSON "manifest" from each test APK. No Android SDK is
needed. A stand-in apksigner covers the optional host signature check.
"""
import contextlib
import errno
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

tools = Path(__file__).resolve().parents[1] / "compat_tool/tools"
sys.path.insert(0, str(tools))
sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))  # android_library: the test Library writer
import android_library as lib  # noqa: E402
import lepton_library_core as core  # noqa: E402

loader = importlib.machinery.SourceFileLoader("library_runtime", str(tools / "android-library-runtime"))
runtime = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(runtime)
package = "org.example.game"

EXTRACTOR = r'''#!/usr/bin/env python3
import json, sys, zipfile
assert sys.argv[1] == "--json", sys.argv
m = json.loads(zipfile.ZipFile(sys.argv[2]).read("AndroidManifest.xml"))
major, minor = m.get("major") or 0, m["version"] & 0xffffffff
print(json.dumps({"package": m["package"], "split": m["split"] or None, "version_code": minor,
                  "version_code_major": major, "long_version_code": (major << 32) | minor,
                  "version_name": str(m["version"]), "min_sdk": m.get("min_sdk", 24),
                  "min_sdk_codename": m.get("codename"), "label": m.get("label"),
                  "launchable_activity": m.get("activity", ".Main"), "extract_native_libs": None,
                  "abis": m.get("abis", [])}))
'''
APKSIGNER = r'''#!/usr/bin/env python3
import json, sys, zipfile
m = json.loads(zipfile.ZipFile(sys.argv[-1]).read("AndroidManifest.xml"))
if m["key"] is None:
    sys.exit("DOES NOT VERIFY")
if m["key"] == "odd":
    print("Signer one: something new")
else:
    print(f"Signer #1 certificate SHA-256 digest: {m['key'] * 64}")
'''


def script(path, text):
    path.write_text(text)
    path.chmod(0o755)
    return path


class LibraryCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.proc = self.home / "proc"
        self.proc.mkdir()
        self.runtime = self.home / "run"
        self.runtime.mkdir(mode=0o700)
        self.extractor = script(self.home / "extractor", EXTRACTOR)
        self.signer = script(self.home / "apksigner", APKSIGNER)
        env = patch.dict(os.environ, {"HOME": temp.name, "XDG_CONFIG_HOME": str(self.home / "config"),
                                      "LEPTON_APK_EXTRACTOR": str(self.extractor), "LEPTON_APKSIGNER": "none",
                                      # Never the real Podman: no Lepton container exists here.
                                      "LEPTON_PODMAN": str(self.home / "no-podman"),
                                      "LEPTON_PROC_ROOT": str(self.proc),
                                      "XDG_RUNTIME_DIR": str(self.runtime),
                                      "XDG_DATA_HOME": str(self.home / "data"),
                                      "XDG_CACHE_HOME": str(self.home / "cache")})
        env.start()
        self.addCleanup(env.stop)
        self.root = lib.initialize(self.home / "Android Library")

    def apk(self, name, version=1, key="a", split="", pkg=package, **manifest):
        path = self.home / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("AndroidManifest.xml", json.dumps(dict(
                package=pkg, key=key, version=version, split=split, **manifest)))
            archive.writestr("classes.dex", name)
        return path

    def bundle(self, name, version, **split_args):
        path = self.home / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.write(self.apk("base-source.apk", version), "base.apk")
            archive.write(self.apk("split-source.apk", version, split="config.x86_64", **split_args),
                          "split_config.x86_64.apk")
        return path

    def install(self, apk, mode="import", **kwargs):
        return lib.import_app(self.root, apk, mode=mode, verbose=False, **kwargs)

    def promote(self):
        lib.promote_candidate(self.root / package)


class LibraryTests(LibraryCase):
    def test_configured_location_is_separate_from_availability(self):
        self.assertEqual(lib.library(), self.root)
        self.assertEqual(lib.configured()[0], self.root)
        # Container Storage is no longer created or shared (decision 78).
        self.assertFalse(core.exists(self.root / lib.STORAGE))
        other = self.home / "Disconnected"
        self.root.rename(other)
        # A disconnected drive: the location is still known, nothing is made.
        self.assertEqual(lib.configured()[0], self.root)
        with self.assertRaisesRegex(lib.Unavailable, "Reconnect"):
            lib.library()
        with self.assertRaisesRegex(ValueError, "Reconnect"):
            lib.initialize(self.root)
        self.assertFalse(self.root.exists())
        self.root.mkdir()  # an empty mount point is not the library
        with self.assertRaisesRegex(lib.Unavailable, "unavailable"):
            lib.library()
        self.assertEqual(list(self.root.iterdir()), [])
        self.root.rmdir()
        other.rename(self.root)
        self.assertEqual(lib.library(), self.root)

    def snapshot(self, path):
        """Every name, type and content under PATH, to prove nothing changed."""
        result = {}
        for item in sorted(path.rglob("*")):
            key = str(item.relative_to(path))
            result[key] = ("link", os.readlink(item)) if item.is_symlink() else (
                ("dir", oct(item.stat().st_mode)) if item.is_dir() else ("file", item.read_bytes()))
        return result

    def occupied(self, name="Android_Library"):
        lib.settings_path().unlink(missing_ok=True)
        path = self.home / name
        (path / "Photos").mkdir(parents=True)
        (path / "notes.txt").write_text("mine")
        (path / "Photos/cat.jpg").write_bytes(b"jpeg")
        (path / ".hidden").write_text("dot")
        (path / "link").symlink_to("notes.txt")
        return path

    def test_init_refuses_a_file_and_keeps_existing_container_storage(self):
        lib.settings_path().unlink()
        target = self.home / "file"
        target.write_text("not a directory")
        with self.assertRaisesRegex(ValueError, "real directory"):
            lib.initialize(target, allow_existing_files=True)
        self.assertEqual(target.read_text(), "not a directory")
        # A leftover Container Storage folder is kept as it is, never replaced.
        path = self.home / "Leftover"
        (path / lib.STORAGE).mkdir(parents=True)
        (path / lib.STORAGE / "save").write_text("kept")
        with self.assertRaises(lib.NeedsConfirmation):
            lib.initialize(path)
        lib.initialize(path, allow_existing_files=True)
        self.assertEqual((path / lib.STORAGE / "save").read_text(), "kept")

    def inspect_json(self, path, check=True):
        result = self.cli("inspect", str(path), "--json", check=check)
        return json.loads(result.stdout) if result.returncode == 0 else result

    def test_mount_filesystem_reads_the_innermost_mount(self):
        card = self.home / "media/My Card"
        (card / "inner").mkdir(parents=True)
        escaped = str(card).replace(" ", "\\040")
        mountinfo = self.home / "mountinfo"
        mountinfo.write_text(f"36 1 0:1 / / rw - btrfs /dev/a rw\n"
                             f"37 36 8:1 / {escaped} rw,nosuid - exfat /dev/mmcblk0p1 rw\n"
                             f"38 37 8:2 / {escaped}/inner rw - ext4 /dev/b rw\n")
        self.assertEqual(lib.mount_filesystem(card / "Android_Library", mountinfo), "exfat")  # not yet created
        self.assertEqual(lib.mount_filesystem(card / "inner/x", mountinfo), "ext4")
        self.assertEqual(lib.mount_filesystem(self.home / "media/My Cardigan", mountinfo), "btrfs")
        self.assertIsNone(lib.mount_filesystem(card, self.home / "missing"))
        self.assertIsNotNone(lib.mount_filesystem(self.home))  # this computer's own table

    def mounted(self, *points):
        """Describe POINTS as ext4 drives mounted under a btrfs / (no real mounts)."""
        table = self.home / "mountinfo"
        table.write_text("36 1 0:1 / / rw - btrfs /dev/a rw\n" + "".join(
            f"{40 + n} 36 8:{n} / {str(point).replace(' ', chr(92) + '040')} rw - ext4 /dev/sd{n} rw\n"
            for n, point in enumerate(points)))
        environment = patch.dict(os.environ, {"LEPTON_MOUNTINFO": str(table)})
        environment.start()
        self.addCleanup(environment.stop)

    def test_marker_link_failure_is_explained_and_leaves_nothing(self):
        lib.settings_path().unlink()
        occupied = self.occupied("Kept")
        before = self.snapshot(self.home)
        for path in (self.home / "Fresh", occupied):
            with self.subTest(path=path.name), \
                    patch.object(lib.os, "link", side_effect=OSError(errno.EPERM, "Operation not permitted")):
                with self.assertRaisesRegex(ValueError, "Cannot create the library marker .*Operation not "
                                            "permitted.*ext4 or btrfs.*Nothing was left behind"):
                    lib.initialize(path, allow_existing_files=True)
            self.assertEqual(self.snapshot(self.home), before)
        self.assertIsNone(lib.configured())

    def test_failed_initialisation_removes_only_what_it_created(self):
        lib.settings_path().unlink()
        path = self.occupied("Mixed")
        before = self.snapshot(path)
        with patch.object(core, "atomic_json", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                lib.initialize(path, allow_existing_files=True)
        self.assertEqual(self.snapshot(path), before)
        missing = self.home / "Fresh"
        with patch.object(core, "atomic_json", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                lib.initialize(missing)
        self.assertFalse(missing.exists())

    def test_update_is_staged_until_android_accepts_it(self):
        first, new = self.apk("game v1.apk"), self.apk("game v2.apk", 2)
        directory, one, apk, staged = self.install(first)
        self.assertFalse(staged)
        self.assertEqual(self.install(first)[1], one)
        with self.assertRaisesRegex(ValueError, "already in the library"):
            self.install(new)
        _, two, active, staged = self.install(new, "update")
        self.assertTrue(staged)
        self.assertEqual(active, apk)
        self.assertEqual(apk.read_bytes(), first.read_bytes())  # known-good copy untouched
        self.assertEqual(lib.load_candidate(directory, one, verify=True)["config"]["version_code"], 2)
        # Several unaccepted updates replace one another, never the active APK.
        third = self.apk("game v3.apk", 3)
        self.install(third, "update")
        self.assertEqual(apk.read_bytes(), first.read_bytes())
        self.assertEqual(lib.load_candidate(directory, one)["config"]["version_code"], 3)
        self.promote()
        self.assertEqual(apk.read_bytes(), third.read_bytes())
        self.assertEqual((directory / lib.PREVIOUS / apk.name).read_bytes(), first.read_bytes())
        self.assertIsNone(lib.load_candidate(directory, lib.load_app(self.root, package)[1]))
        with self.assertRaisesRegex(ValueError, "downgrade"):
            self.install(new, "update")
        with self.assertRaisesRegex(ValueError, "same-version"):
            self.install(self.apk("variant.apk", 3), "update")
        self.assertTrue(self.install(self.apk("variant.apk", 3), "update", replace=True)[3])

    def test_settings_survive_promotion(self):
        directory, config, _, _ = self.install(self.apk("v1.apk"))
        self.install(self.apk("v2.apk", 2), "update")
        config["shared_folders"] = {"defaults": ["Music:ro"], "custom": []}
        lib.atomic_json(directory / "config.json", config)  # edited after staging
        self.promote()
        promoted = lib.load_app(self.root, package)[1]
        self.assertEqual(promoted["version_code"], 2)
        self.assertEqual(promoted["shared_folders"], {"defaults": ["Music:ro"], "custom": []})

    def test_long_version_codes_are_signed_64_bit(self):
        first = self.apk("v1.apk", version=23, major=2)
        second = self.apk("v2.apk", version=1, major=3)
        self.assertEqual(self.install(first)[1]["version_code"], (2 << 32) + 23)
        self.assertEqual(self.install(second, "update")[1]["version_code"], (3 << 32) + 1)
        self.promote()
        with self.assertRaisesRegex(ValueError, "downgrade"):
            self.install(first, "update")
        # versionCode -1 is the unsigned low word; a negative major is a
        # negative long version code, which Android orders below zero.
        low = self.apk("neg.apk", version=-1, major=-1, pkg="org.example.negative")
        _, config, _, _ = self.install(low)
        self.assertEqual(config["version_code"], -1 << 32 | 0xffffffff)
        lib.check_metadata(config, "org.example.negative", "test")
        self.assertTrue(self.install(self.apk("zero.apk", version=0, pkg="org.example.negative"), "update")[3])

    def test_minimum_sdk_and_preview_builds(self):
        with self.assertRaisesRegex(ValueError, "needs Android API 35"):
            self.install(self.apk("too-new.apk", min_sdk=35))
        with self.assertRaisesRegex(ValueError, "preview"):
            self.install(self.apk("preview.apk", min_sdk=None, codename="Baklava"))
        self.assertEqual(self.install(self.apk("ok.apk", min_sdk=34))[1]["min_sdk"], 34)

    def test_apkm_and_split_validation(self):
        with self.assertRaisesRegex(ValueError, "version differs"):
            self.install(self.bundle("bad.apkm", 1, pkg="org.other.app"))
        _, first, apk, _ = self.install(self.bundle("v1.apkm", 1))
        self.assertEqual(first["splits"], {"split_config.x86_64.apk": "config.x86_64"})
        self.assertEqual(self.install(self.bundle("v2.apkm", 2), "update")[2], apk)
        self.promote()
        self.assertEqual(set(lib.load_app(self.root, package)[1]["apks"]), {"base.apk", "split_config.x86_64.apk"})
        with self.assertRaisesRegex(ValueError, "Changing between"):
            self.install(self.apk("v3.apk", 3), "update")

    def test_optional_host_signature_check(self):
        _, config, _, _ = self.install(self.apk("other.apk", pkg="org.example.other"))
        self.assertIsNone(config["signers"])  # no apksigner: Android checks
        with patch.dict(os.environ, {"LEPTON_APKSIGNER": str(self.signer)}):
            self.assertEqual(self.install(self.apk("v1.apk"))[1]["signers"], ["a" * 64])
            _, staged, _, _ = self.install(self.apk("v2.apk", 2), "update")
            self.assertEqual(staged["signers"], ["a" * 64])
            with self.assertRaisesRegex(ValueError, "did not verify"):
                self.install(self.apk("unsigned.apk", 3, key=None), "update")
            with self.assertRaisesRegex(ValueError, "known format"):
                self.install(self.apk("odd.apk", 3, key="odd"), "update")
            # The host path requires checked continuity before staging.
            with self.assertRaisesRegex(ValueError, "signing certificates differ"):
                lib.import_app(self.root, self.apk("rotated.apk", 3, key="b"), mode="update")
            with self.assertRaisesRegex(ValueError, "Verified signers differ"):
                self.install(self.bundle("mixed.apkm", 1, key="b", pkg=package))
        with patch.dict(os.environ, {"LEPTON_APKSIGNER": str(self.home / "missing")}):
            with self.assertRaisesRegex(ValueError, "not executable"):
                self.install(self.apk("v4.apk", 4), "update")

    def test_restore_is_a_library_file_transaction(self):
        first = self.apk("v1.apk")
        directory, _, apk, _ = self.install(first)
        self.install(self.apk("v2.apk", 2), "update")
        self.promote()
        _, config, _ = lib.load_app(self.root, package)
        config["shared_folders"] = {"defaults": ["Music:ro"]}
        lib.atomic_json(directory / "config.json", config)
        self.assertEqual(lib.restore_previous(directory, config, apk, dry_run=False)["version_code"], 1)
        self.assertEqual(apk.read_bytes(), first.read_bytes())
        restored = lib.load_app(self.root, package)[1]
        self.assertEqual(restored["shared_folders"], {"defaults": ["Music:ro"]})
        self.assertEqual(restored["version_code"], 1)

    def test_unsafe_inputs(self):
        with self.assertRaisesRegex(ValueError, "Invalid Android package"):
            self.install(self.apk("bad.apk", pkg="../etc"))
        path = self.home / "malformed.apk"
        path.write_text("plain text")
        with self.assertRaisesRegex(ValueError, "malformed.apk is not a complete APK"):
            self.install(path)
        valid = self.apk("valid.apk").read_bytes()
        (self.home / "truncated.apk").write_bytes(valid[:len(valid) // 2])
        with self.assertRaisesRegex(ValueError, "not a complete APK"):
            self.install(self.home / "truncated.apk")
        # A damaged compressed member is refused, not a traceback.
        damaged = self.home / "damaged.apk"
        with zipfile.ZipFile(damaged, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("AndroidManifest.xml", json.dumps(dict(package=package, key="a", version=1, split="")))
            archive.writestr("classes.dex", os.urandom(4096) + b"x" * 65536)
        data = bytearray(damaged.read_bytes())
        offset = data.find(b"x" * 64) - 2000
        data[offset:offset + 64] = b"\xff" * 64
        damaged.write_bytes(bytes(data))
        with self.assertRaisesRegex(ValueError, "damaged.apk is damaged"):
            self.install(damaged)
        bundle = self.home / "damaged.apkm"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.write(damaged, "base.apk")
        with self.assertRaisesRegex(ValueError, "base.apk in damaged.apkm is damaged"):
            self.install(bundle)
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("../bad", "no")
        with self.assertRaisesRegex(ValueError, "Unsafe archive"):
            self.install(path)
        (self.root / package).symlink_to(self.home, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "real directory"):
            self.install(self.apk("valid.apk"))

    def test_missing_or_old_extractor_fails_clearly(self):
        with patch.dict(os.environ, {"LEPTON_APK_EXTRACTOR": str(self.home / "absent")}):
            with self.assertRaisesRegex(ValueError, "Reinstall the Lepton bundle"):
                self.install(self.apk("v1.apk"))
        old = script(self.home / "old-extractor", "#!/bin/sh\necho \"error: unexpected argument '--json'\" >&2; exit 2\n")
        with patch.dict(os.environ, {"LEPTON_APK_EXTRACTOR": str(old)}):
            with self.assertRaisesRegex(ValueError, "Cannot read Android package metadata.*--json"):
                self.install(self.apk("v1.apk"))

    def test_interrupted_staging_keeps_the_active_apk(self):
        first = self.apk("v1.apk")
        directory, _, apk, _ = self.install(first)
        self.install(self.apk("v2.apk", 2), "update")
        with patch.object(core.ctypes, "CDLL", side_effect=OSError("power loss")), self.assertRaisesRegex(OSError, "power loss"):
            self.install(self.apk("v3.apk", 3), "update")
        self.assertEqual(apk.read_bytes(), first.read_bytes())
        self.assertEqual(lib.load_app(self.root, package, verify=True)[1]["version_code"], 1)
        self.assertEqual(lib.load_candidate(directory, lib.load_app(self.root, package)[1], verify=True)
                         ["config"]["version_code"], 2)
        self.assertEqual([p.name for p in directory.iterdir() if p.name.startswith(".discarded")], [])

    def test_lock_readers_exclude_writers(self):
        path = self.apk("v1.apk")
        with lib.lock(self.root, False):
            self.install(path, dry_run=True)
            with self.assertRaisesRegex(ValueError, "busy"):
                self.install(path)
        self.assertEqual(self.install(path)[1]["version_code"], 1)

    def test_fsync_failure_after_exchange_keeps_both_candidate_directories(self):
        directory, _, _, _ = self.install(self.apk("v1.apk"))
        self.install(self.apk("v2.apk", 2), "update")
        before = core.load_candidate(directory, core.load_app(self.root, package)[1])["config"]
        sync = core.sync_dir

        def interrupt(path):
            if path == directory:
                raise OSError("directory could not be synchronised")
            return sync(path)

        with patch.object(core, "sync_dir", interrupt), self.assertRaises(core.CandidatePublicationUncertain):
            self.install(self.apk("v3.apk", 3), "update")
        _, active, _ = core.load_app(self.root, package, verify=True)
        current = core.load_candidate(directory, active, verify=True)["config"]
        preserved, = directory.glob(".import-*")
        self.assertEqual(core.read_json(preserved / "config.json"), before)
        self.assertEqual((active["version_code"], current["version_code"]), (1, 3))

    def test_configuration_precedence(self):
        directory, config, apk, _ = self.install(self.apk("v1.apk", activity=".Old"))
        config["shared_folders"] = {"defaults": [], "custom": [
            {"path": str(self.home / "Books and Comics"), "name": "Books", "read_only": True}]}
        lib.atomic_json(directory / "config.json", config)
        self.assertEqual(lib.runtime_app(self.root, str(apk))[0], f"none,Books={self.home / 'Books and Comics'}:ro")
        for value in ("", "Music"):
            with patch.dict(os.environ, {"LEPTON_SHARED_FOLDERS": value}):
                self.assertIsNone(lib.runtime_app(self.root, str(apk))[0])
        self.assertIsNone(lib.runtime_app(self.root, str(self.home / "download.apk")))
        # The launch starts the activity of the version it installs.
        self.assertEqual(lib.runtime_app(self.root, str(apk))[3], ".Old")
        self.install(self.apk("v2.apk", 2, activity=".New"), "update")
        self.assertEqual(lib.runtime_app(self.root, str(apk))[3], ".New")
        lib.reject_candidate(directory, lib.load_candidate(directory, config)["config"]["revision"], "refused")
        self.assertEqual(lib.runtime_app(self.root, str(apk))[3], ".Old")
        config["shared_folders"]["custom"][0]["read_only"] = "no"
        with self.assertRaisesRegex(ValueError, "Invalid custom"):
            lib.sharing(config)

    def test_saved_launch_switches(self):
        directory, config, apk, _ = self.install(self.apk("v1.apk"))
        self.assertEqual(lib.runtime_app(self.root, str(apk))[4], [])
        config["launch_settings"] = {"video_hwaccel": True, "gamepad_hotplug": False, "later": 1}
        lib.atomic_json(directory / "config.json", config)
        with patch.dict(os.environ):
            os.environ.pop("LEPTON_VIDEO_HWACCEL", None)
            os.environ.pop("LEPTON_GAMEPAD_HOTPLUG", None)
            self.assertEqual(lib.runtime_app(self.root, str(apk))[4],
                             ["LEPTON_VIDEO_HWACCEL=true", "LEPTON_GAMEPAD_HOTPLUG=false"])
            # A launch option the person set wins.
            os.environ["LEPTON_VIDEO_HWACCEL"] = "false"
            self.assertEqual(lib.runtime_app(self.root, str(apk))[4], ["LEPTON_GAMEPAD_HOTPLUG=false"])
        # A damaged switch is ignored; it never stops a launch.
        for damaged in ({"video_hwaccel": "yes"}, ["video_hwaccel"], None):
            self.assertEqual(lib.launch_settings({"launch_settings": damaged}), [])
        # An update keeps the switches.
        self.install(self.apk("v2.apk", 2), "update")
        self.promote()
        self.assertEqual(lib.load_app(self.root, package)[1]["launch_settings"], config["launch_settings"])

@contextlib.contextmanager
def without_file_digest():
    """Python 3.9 and 3.10, as on older SteamOS and distributions: no
    hashlib.file_digest (v0.4.0-beta.1 APKM installs failed on it)."""
    saved = hashlib.__dict__.get("file_digest")
    if saved:
        del hashlib.file_digest
    try:
        yield
    finally:
        if saved:
            hashlib.file_digest = saved


class ChecksumTests(LibraryCase):
    """APK and APKM installs and their SHA-256 checks on every supported Python."""

    def library_files(self):
        return sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*")
                      if lib.STORAGE not in path.relative_to(self.root).parts)

    def test_sha256_reads_files_in_chunks(self):
        chunk = 1 << 20
        with without_file_digest():
            for size in (0, 1, chunk - 1, chunk, chunk + 1, 3 * chunk + 17):
                path = self.home / f"data-{size}"
                data = os.urandom(size)
                path.write_bytes(data)
                self.assertEqual(lib.sha256(path), hashlib.sha256(data).hexdigest(), size)

    def test_apk_and_apkm_install_without_file_digest(self):
        with without_file_digest():
            apk = self.apk("game.apk", pkg="org.example.single")
            _, config, active, _ = self.install(apk)
            self.assertEqual(config["sha256"], hashlib.sha256(apk.read_bytes()).hexdigest())
            self.assertEqual(active.read_bytes(), apk.read_bytes())
            self.assertEqual(config["apks"], {"base.apk": config["sha256"]})
            lib.load_app(self.root, "org.example.single", verify=True)

            bundle = self.bundle("game.apkm", 1)
            directory, config, active, _ = self.install(bundle)
            self.assertEqual(config["sha256"], hashlib.sha256(bundle.read_bytes()).hexdigest())
            with zipfile.ZipFile(bundle) as archive:
                self.assertEqual(config["apks"], {name: hashlib.sha256(archive.read(name)).hexdigest()
                                                  for name in ("base.apk", "split_config.x86_64.apk")})
            self.install(self.bundle("game v2.apkm", 2), "update")
            lib.load_candidate(directory, config, verify=True)
            self.promote()
            self.assertEqual(lib.load_app(self.root, package, verify=True)[1]["version_code"], 2)

    def test_checksum_validation_detects_changed_files(self):
        directory, config, apk, _ = self.install(self.bundle("v1.apkm", 1))
        self.install(self.bundle("v2.apkm", 2), "update")
        staged = directory / lib.CANDIDATE / apk.name

        def flip_last_byte(path):  # same size, different contents
            data = bytearray(path.read_bytes())
            data[-1] ^= 0xff
            path.write_bytes(bytes(data))

        flip_last_byte(staged)
        with self.assertRaisesRegex(ValueError, "Staged APK contents differ"):
            lib.load_candidate(directory, config, verify=True)
        flip_last_byte(apk)
        with self.assertRaisesRegex(ValueError, "APK contents differ from library metadata"):
            lib.load_app(self.root, package, verify=True)
        # A further update refuses to build on a library APK that changed.
        with self.assertRaisesRegex(ValueError, "APK contents differ"):
            self.install(self.bundle("v3.apkm", 3), "update")

    def test_failed_update_keeps_the_library_app_unchanged(self):
        directory, _, apk, _ = self.install(self.bundle("v1.apkm", 1))
        before = self.library_files()
        damaged = self.home / "damaged.apkm"
        whole = self.bundle("v2.apkm", 2).read_bytes()
        damaged.write_bytes(whole[:len(whole) // 2])
        with self.assertRaises(ValueError):
            self.install(damaged, "update")
        with patch.object(core, "sha256", side_effect=AttributeError("no file_digest")), \
                self.assertRaises(AttributeError):
            self.install(self.bundle("v2.apkm", 2), "update")
        self.assertEqual(self.library_files(), before)
        self.assertIsNone(lib.load_candidate(directory, lib.load_app(self.root, package, verify=True)[1]))


class FakeAndroid:
    """Android's package manager, as far as the runtime installer sees it."""
    timeout = 5

    def __init__(self, refuse=None):
        self.code = None
        self.refuse = refuse
        self.installs = []
        self.abandoned = []

    def wait_ready(self):
        pass

    def installed(self, package):
        # Android uses a new code directory for every installation.
        return self.code and {"code": self.code, "dir": f"/data/app/~~x{len(self.installs)}==/{package}-y=="}

    def checked(self, *args, **kwargs):
        return ""

    def abandon(self, session):
        self.abandoned.append(session)

    def obb(self, package, check=False):
        pass

    def install(self, sources, on_created):
        on_created("7")
        hashes = {}
        for name, size, digest, opener in sources:
            with opener() as stream:
                data = stream.read()
            if len(data) != size:
                raise ValueError("size differs")
            hashes[name] = hashlib.sha256(data).hexdigest()
            if hashes[name] != digest:
                raise ValueError("changed while installing")
        if self.refuse:
            raise runtime.Rejected(self.refuse)
        self.installs.append(hashes)
        base = hashes.pop("base.apk")
        self.code = {"version_code": self.version_for(base), "base": base, "splits": sorted(hashes.values())}

    def version_for(self, digest):
        return self.versions[digest]


class BuiltInAppTests(unittest.TestCase):
    """An app in the Android image (the Play Store in a GApps Runtime) is
    not the Library's installation; the Library APK updates over it."""

    def android(self, replies):
        android = runtime.Android("ctx")
        calls = iter(replies)

        def run(*args, timeout=30):
            code, out = next(calls)
            return subprocess.CompletedProcess(args, code, out, "")

        android.run = run
        return android

    def test_only_a_built_in_copy_counts_as_not_installed(self):
        for path in ("/product/priv-app/Phonesky/Phonesky.apk", "/system/app/Foo/Foo.apk",
                     "/system_ext/priv-app/Bar/Bar.apk"):
            self.assertIsNone(self.android([(0, f"package:{path}\n")]).installed("com.android.vending"))

    def test_an_update_over_a_built_in_copy_is_the_library_installation(self):
        digest = "a" * 64
        android = self.android([
            (0, "package:/data/app/~~x==/com.android.vending-y==/base.apk\n"
                "package:/product/priv-app/Phonesky/Phonesky.apk\n"),
            (0, f"{digest}  /data/app/~~x==/com.android.vending-y==/base.apk\n"),
            (0, "Packages:\n    versionCode=85292100 minSdk=24\n")])
        live = android.installed("com.android.vending")
        self.assertEqual(live["code"], {"version_code": 85292100, "base": digest, "splits": []})
        self.assertEqual(live["dir"], "/data/app/~~x==/com.android.vending-y==")

    def test_other_code_paths_are_still_refused(self):
        for out in ("package:/mnt/expand/x/base.apk\n", "package:/system/../data/app/x/base.apk\n"):
            with self.assertRaisesRegex(ValueError, "Cannot establish"):
                self.android([(0, out)]).installed("com.example")


class ProfileTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.android = FakeAndroid()
        patcher = patch.object(runtime, "Android", lambda context: self.android)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.profiles = {}

    def profile(self, name):
        baked = self.home / "profiles" / name / "baked"
        if not baked.exists():
            baked.mkdir(parents=True)
            lib.atomic_json(baked / "lepton-managed.json",
                            dict(schema_version=1, package=package, installed=None, pending=None))
        return baked

    def launch(self, name="steam", android=None):
        if android is not None:
            self.android = android
        self.android.versions = {}
        directory = self.root / package
        for config in [lib.load_app(self.root, package)[1]] + [
                c["config"] for c in [lib.load_candidate(directory, lib.load_app(self.root, package)[1])] if c]:
            self.android.versions[config["apks"]["base.apk"]] = config["version_code"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()) as err:
            runtime.profile_install(self.root, package, self.profile(name), "ctx", False)
        self.messages = err.getvalue()
        return out.getvalue().splitlines()

    def receipt(self, name="steam"):
        return lib.read_json(self.profile(name) / "lepton-managed.json")

    def test_last_successful_runtime_replaces_missing_preference(self):
        self.install(self.apk("v1.apk"))
        config = self.root / package / "config.json"
        lib.atomic_json(config, dict(lib.read_json(config), preferred_runtime={"tool_id": "missing"}))
        self.launch()
        baked = self.profile("steam")
        overlay = baked / "data_overlay"
        overlay.mkdir()
        (overlay / "lepton-on-app-exit").touch()
        before = config.read_bytes()
        runtime.remember_launch(self.root, package, baked)
        self.assertEqual(config.read_bytes(), before)
        (overlay / "lepton-on-app-start").touch()
        for name in ("steam-runtime", "cli-runtime"):
            tool = {"tool_id": name, "path": str(self.home / name)}
            with patch("lepton_runtime.tool_metadata", return_value=tool):
                runtime.remember_launch(self.root, package, baked)
            saved = lib.read_json(config)
            self.assertEqual(saved["preferred_runtime"], tool)
            self.assertEqual(saved["standalone_tool"], tool)
            self.assertEqual(saved["revision"], json.loads(before)["revision"])

    def test_an_ended_session_counts_only_when_the_game_started(self):
        # #79: the launcher calls this after a normal session.
        self.install(self.apk("v1.apk"))
        self.launch()
        baked = self.profile("steam")
        overlay = baked / "data_overlay"
        overlay.mkdir()
        with patch("lepton_migrate.session_ended") as counted:
            runtime.session_ended(self.root, package, baked)
            counted.assert_not_called()
            marker = overlay / "lepton-on-app-start"
            marker.touch()
            started = marker.stat().st_mtime
            # The game ran only 10 s: a crash on start is not a normal session.
            runtime.session_ended(self.root, package, baked, moment=started + 10)
            counted.assert_not_called()
            runtime.session_ended(self.root, package, baked, moment=started + 31)
            counted.assert_called_once()
            self.assertEqual(counted.call_args.args, (self.root, baked.parent))
            with self.assertRaises(ValueError):
                runtime.session_ended(self.root, "org.example.other", baked, moment=started + 31)

    def test_accepted_update_is_promoted(self):
        directory, _, apk, _ = self.install(self.apk("v1.apk"))
        self.launch()
        new = self.apk("v2.apk", 2)
        self.install(new, "update")
        self.assertTrue(runtime.install_pending(self.root, package, self.profile("steam")))
        self.launch()
        self.assertEqual(apk.read_bytes(), new.read_bytes())
        self.assertFalse((directory / lib.CANDIDATE).exists())
        self.assertIn("now the library version", self.messages)
        self.assertFalse(runtime.install_pending(self.root, package, self.profile("steam")))

    def test_transient_failure_is_retried(self):
        self.install(self.apk("v1.apk"))
        self.launch()
        self.install(self.apk("v2.apk", 2), "update")
        with patch.object(FakeAndroid, "install", side_effect=ValueError("Package upload failed: timeout")):
            with self.assertRaisesRegex(ValueError, "upload failed"):
                self.launch()
        candidate = lib.load_candidate(self.root / package, lib.load_app(self.root, package)[1])
        self.assertIsNone(candidate["rejected"])
        self.assertEqual(self.receipt()["pending"]["code"]["version_code"], 2)
        self.launch()
        self.assertEqual(self.android.code["version_code"], 2)

    def test_interruption_after_android_commit(self):
        directory, _, apk, _ = self.install(self.apk("v1.apk"))
        self.launch()
        new = self.apk("v2.apk", 2)
        self.install(new, "update")
        real_save = lib.atomic_json
        calls = []

        def crash_after_commit(path, value):
            # The receipt write after Android's commit never happens.
            if path.name == "lepton-managed.json" and value.get("installed", {}) and \
                    value["installed"]["code"]["version_code"] == 2:
                raise OSError("host interrupted")
            calls.append(path)
            real_save(path, value)

        with patch.object(core, "atomic_json", crash_after_commit), self.assertRaisesRegex(OSError, "interrupted"):
            self.launch()
        self.assertEqual(self.android.code["version_code"], 2)
        self.assertNotEqual(apk.read_bytes(), new.read_bytes())  # not yet promoted
        installs = len(self.android.installs)
        self.launch()
        self.assertEqual(len(self.android.installs), installs)  # verified, not repeated
        self.assertEqual(self.android.abandoned, ["7"])
        self.assertEqual(apk.read_bytes(), new.read_bytes())
        self.assertEqual(self.receipt()["installed"]["code"]["version_code"], 2)

    def test_interruption_after_install_before_promotion(self):
        directory, _, apk, _ = self.install(self.apk("v1.apk"))
        self.launch()
        new = self.apk("v2.apk", 2)
        self.install(new, "update")
        with patch.object(core, "promote_candidate", side_effect=OSError("host interrupted")):
            with self.assertRaises(OSError):
                self.launch()
        self.assertEqual(self.receipt()["installed"]["code"]["version_code"], 2)
        installs = len(self.android.installs)
        self.launch()
        self.assertEqual(len(self.android.installs), installs)
        self.assertEqual(apk.read_bytes(), new.read_bytes())

    def test_unexplained_installed_code_is_refused(self):
        self.install(self.apk("v1.apk"))
        self.android.code = {"version_code": 9, "base": "f" * 64, "splits": []}
        with self.assertRaisesRegex(ValueError, "differs from the last verified state"):
            self.launch()
        self.assertEqual(self.receipt()["installed"], None)

    def test_profile_newer_than_library_keeps_its_version(self):
        directory, config, apk, _ = self.install(self.apk("v1.apk"))
        self.launch()
        self.install(self.apk("v2.apk", 2), "update")
        self.launch()
        lib.restore_previous(directory, lib.load_app(self.root, package)[1], apk, dry_run=False)
        self.assertFalse(runtime.install_pending(self.root, package, self.profile("steam")))
        self.launch()
        self.assertEqual(self.android.code["version_code"], 2)
        self.assertIn("newer than the library", self.messages)

    def test_apkm_streams_only_selected_members(self):
        self.install(self.bundle("v1.apkm", 1))
        self.launch()
        self.assertEqual(set(self.android.installs[0]), {"split_config.x86_64.apk"})  # base popped
        directory, config, apk = lib.load_app(self.root, package)
        sources = runtime.install_sources(config, apk)
        self.assertEqual([name for name, *_ in sources], ["base.apk", "split_config.x86_64.apk"])
        with self.assertRaisesRegex(ValueError, "lacks split_config.arm64_v8a.apk"):
            runtime.install_sources(dict(config, apks={"base.apk": "0" * 64,
                                                        "split_config.arm64_v8a.apk": "0" * 64}), apk)

    def test_digest_mismatch_aborts_installation(self):
        self.install(self.apk("v1.apk"))
        directory, config, apk = lib.load_app(self.root, package)
        lib.atomic_json(directory / "config.json", dict(config, apks={"base.apk": "0" * 64}))
        with self.assertRaisesRegex(ValueError, "differ from library metadata|changed while installing"):
            self.launch()
        self.assertIsNone(self.android.code)


RECORDER = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["RECORD"], "a") as log:
    log.write(json.dumps(dict(tool=os.environ.get("TOOL") or os.path.basename(sys.argv[0]), argv=sys.argv[1:],
                              apply_only=os.environ.get("LEPTON_LIBRARY_APPLY_ONLY"))) + "\n")
'''
COMMANDS = {"version", "tools", "shortcuts", "containers", "init", "status", "inspect", "list", "forget", "install", "update", "info", "run", "apply", "add-to-steam",
            "discard", "recover", "restore-apk", "reinstall", "uninstall", "config", "profiles", "library",
            "remove-from-steam", "retained", "reset", "add-to-menu", "remove-from-menu", "migrate", "storage"}


if __name__ == "__main__":
    unittest.main()
