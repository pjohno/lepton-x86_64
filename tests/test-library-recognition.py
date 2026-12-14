#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Library launches are recognised from the launch's own target (R3).

lepton_library_core.recognise decides from ROOT/PACKAGE/PACKAGE.apk(m) and
ROOT's marker alone; no settings are read, so the runtime needs no Leptron.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "compat_tool/tools"))
import lepton_library_core as core  # noqa: E402

PACKAGE = "org.example.game"


class Recognition(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        self.root = self.work / "Card/Android_Library"
        self.app = self.root / PACKAGE
        self.app.mkdir(parents=True)
        self.apk = self.app / (PACKAGE + ".apk")
        self.apk.write_bytes(b"PK")
        (self.app / "config.json").write_text("{}")
        self.marker = self.root / core.MARKER
        self.marker.write_text(json.dumps(dict(schema_version=1, id="lib-1")))
        # Leptron's settings are never consulted: point them somewhere useless.
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.work / "no-such-config")})
        env.start()
        self.addCleanup(env.stop)

    def test_the_apps_own_apk_is_a_library_launch(self):
        self.assertEqual(core.recognise(str(self.apk)), (self.root, PACKAGE))
        apkm = self.app / (PACKAGE + ".apkm")
        apkm.write_bytes(b"PK")
        self.assertEqual(core.recognise(str(apkm)), (self.root, PACKAGE))

    def test_other_files_in_a_library_are_not(self):
        other = self.root / "Container Storage/game.apk"
        other.parent.mkdir()
        other.write_bytes(b"PK")
        self.assertIsNone(core.recognise(str(other)))
        renamed = self.app / "game.apk"
        renamed.write_bytes(b"PK")
        self.assertIsNone(core.recognise(str(renamed)))

    def test_ordinary_launches(self):
        self.assertIsNone(core.recognise(""))
        elsewhere = self.work / "Downloads/game.apk"
        elsewhere.parent.mkdir()
        elsewhere.write_bytes(b"PK")
        self.assertIsNone(core.recognise(str(elsewhere)))
        self.assertIsNone(core.recognise("relative/missing.apk"))  # Steam games: relative to their folder
        self.assertIsNone(core.recognise(str(self.work / "Google Play.lepton-launch")))

    def test_a_missing_apk_asks_for_its_drive(self):
        with self.assertRaisesRegex(core.Missing, "missing.*reconnect"):
            core.recognise(str(self.work / "Gone/org.example.game/org.example.game.apk"))

    def test_a_linked_folder_above_the_library_is_followed(self):
        link = self.work / "linked"
        link.symlink_to(self.work / "Card")
        self.assertEqual(core.recognise(str(link / "Android_Library" / PACKAGE / self.apk.name)),
                         (self.root, PACKAGE))

    def test_a_linked_apk_in_the_library_is_still_its_app(self):
        # runtime_app refuses it later; recognition must not take it for an
        # ordinary APK.
        real = self.work / "real.apk"
        real.write_bytes(b"PK")
        self.apk.unlink()
        self.apk.symlink_to(real)
        self.assertEqual(core.recognise(str(self.apk)), (self.root, PACKAGE))

    def test_invalid_markers_are_refused_and_kept(self):
        for content in ("{", "[]", json.dumps(dict(schema_version=1, id="")), json.dumps(dict(id="x"))):
            with self.subTest(marker=content):
                self.marker.write_text(content)
                with self.assertRaisesRegex(core.InvalidMarker, "Invalid Android Library marker"):
                    core.recognise(str(self.apk))
                self.assertEqual(self.marker.read_text(), content)
        self.marker.unlink()
        self.marker.mkdir()
        with self.assertRaises(core.InvalidMarker):
            core.recognise(str(self.apk))

    def test_a_linked_marker_is_refused(self):
        elsewhere = self.work / "marker.json"
        elsewhere.write_text(json.dumps(dict(schema_version=1, id="lib-1")))
        self.marker.unlink()
        self.marker.symlink_to(elsewhere)
        with self.assertRaises(core.InvalidMarker):
            core.recognise(str(self.apk))

    def test_another_users_library_is_refused(self):
        real_lstat = os.lstat

        def lstat(path, *args, **kwargs):
            result = real_lstat(path, *args, **kwargs)
            if Path(path) == self.root:
                values = list(result)
                values[4] = os.getuid() + 1  # st_uid
                return os.stat_result(values)
            return result
        with mock.patch.object(core.os, "lstat", lstat), \
                self.assertRaisesRegex(core.InvalidMarker, "another user"):
            core.check_marker(self.root)

    def test_library_apps_without_their_marker_are_refused(self):
        self.marker.unlink()
        with self.assertRaisesRegex(core.InvalidMarker, "no library marker"):
            core.recognise(str(self.apk))

    def test_container_storage_is_not_required(self):
        self.assertFalse((self.root / "Container Storage").exists())
        self.assertEqual(core.check_marker(self.root), "lib-1")


if __name__ == "__main__":
    unittest.main()
