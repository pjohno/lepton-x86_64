#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""R13: the legacy runtime fingerprint (baked/lepton-runtime-fingerprint, a
SHA-256 of system/build.prop, vendor/build.prop, system/framework/
services.jar and the base's system/packages.xml) is no longer compared at
launch. The profile's pin protects at least as much: the image ID covers the
whole image, and the base ID the whole preserved base. This test changes each
of the four inputs and shows that the launch check refuses it, and that a
missing or different marker file is no longer a reason to refuse. The marker
is still written for new profiles until extraction (Phase 3)."""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compat_tool/tools"))
import lepton_runtime as runtime  # noqa: E402

spec = importlib.util.spec_from_file_location("base_preservation", ROOT / "tests/test-base-preservation.py")
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)

IMAGE_INPUTS = ("system/build.prop", "vendor/build.prop", "system/framework/services.jar")


class FingerprintRetirement(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(self.cleanup)
        if not fixtures.xattrs_supported(self.work):
            self.skipTest("this filesystem has no user extended attributes")
        patcher = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.work / "cache"),
                                               "XDG_DATA_HOME": str(self.work / "data"), "HOME": str(self.work)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tool = fixtures.make_tool(self.work / "data")
        self.profile = self.work / "compatdata/123"
        (self.profile / "baked").mkdir(parents=True)
        ident = runtime.identity(self.tool)
        (self.profile / "baked" / runtime.FINGERPRINT).write_text(ident["legacy_fingerprint"])
        runtime.record_new(self.profile, self.tool, "com.example.game")
        (self.profile / "baked/data_overlay").mkdir()
        self.base = self.profile / runtime.PROFILE_BASES / ident["base_id"]

    def cleanup(self):
        for parent, dirs, files in os.walk(self.work):
            for name in dirs + files:
                path = os.path.join(parent, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)
        shutil.rmtree(self.work, ignore_errors=True)

    def check(self):
        return runtime.launch_check(self.profile, self.tool, "com.example.game", log=lambda _m: None)

    def test_the_fingerprint_covers_exactly_the_four_inputs(self):
        before = runtime.legacy_fingerprint(self.tool / "images/rootfs", self.tool / "sysbake")
        for name in IMAGE_INPUTS:
            path = self.tool / "images/rootfs" / name
            original = path.read_bytes()
            path.write_bytes(original + b"x")
            self.assertNotEqual(runtime.legacy_fingerprint(self.tool / "images/rootfs", self.tool / "sysbake"),
                                before, name)
            path.write_bytes(original)
        self.assertEqual(self.check()["status"], "ok")

    def test_each_image_input_is_protected_by_the_image_id(self):
        for name in IMAGE_INPUTS:
            with self.subTest(input=name):
                path = self.tool / "images/rootfs" / name
                original = path.read_bytes()
                path.write_bytes(original + b"changed")
                result = self.check()
                self.assertEqual((result["status"], result["reason"]), ("refused", "image"), result)
                path.write_bytes(original)
                self.assertEqual(self.check()["status"], "ok")

    def test_the_bases_packages_xml_is_protected_by_the_base_id(self):
        packages = self.base / "sysbake/system/packages.xml"
        original = packages.read_bytes()
        packages.chmod(0o600)
        packages.write_bytes(original + b"changed")
        result = self.check()
        self.assertEqual((result["status"], result["reason"]), ("refused", "base-corrupt"), result)
        # Same size and modification time, other bytes: a full verification
        # still finds it (lepton-runtime recover-base and identity --refresh).
        stamp = packages.stat()
        packages.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        os.utime(packages, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertEqual(runtime.check_base(self.base.parent, self.base.name, full=True)["status"], "corrupt")

    def test_the_tools_own_base_no_longer_matters_for_an_existing_profile(self):
        # The shell compared the fingerprint of the base it mounted; the
        # profile mounts its preserved copy, so the tool's own copy may change.
        packages = self.tool / "sysbake/system/packages.xml"
        packages.write_text("another base")
        self.assertEqual(self.check()["status"], "ok")

    def test_a_missing_or_different_marker_no_longer_refuses(self):
        marker = self.profile / "baked" / runtime.FINGERPRINT
        marker.write_text("0" * 64)
        self.assertEqual(self.check()["status"], "ok")
        marker.unlink()
        self.assertEqual(self.check()["status"], "ok")
        self.assertFalse(marker.exists(), "a launch check writes nothing")

    def test_new_profiles_still_get_the_marker(self):
        source = (ROOT / "compat_tool/liblepton/liblepton.sh").read_text()
        self.assertIn('print "$CURRENT" > "$FINGERPRINT_FILE"', source)
        self.assertNotIn('"$STORED" != "$CURRENT"', source)


if __name__ == "__main__":
    unittest.main()
