# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
import json
import os
from pathlib import Path
from unittest import mock

from leptron import library, library_format
from library_cases import CASE, assertions, make_library
from support import HomeTestCase, inventory


class Library(HomeTestCase):
    def test_format_cases(self):
        assertions(self, library_format, make_library(self.home / "Library"))

    def test_use_and_disconnect_preserve_existing_library(self):
        root = make_library(self.home / "Android_Library")
        retained = self.home / ".local/share/lepton-retained-data"
        retained.mkdir(parents=True)
        (retained / "old.json").write_text('{"preserve":true}')
        retained_before = inventory(retained)
        before = inventory(root)
        status = self.leptron_json("library", "--json")
        self.assertEqual(status["state"], "unconfigured")
        self.assertEqual(status["candidates"][0]["state"], "ready")
        self.assertEqual(status["retained_data_registry"],
                         {"state": "present", "path": str(retained), "record_files": 1})
        self.assertFalse((self.home / ".config").exists())
        result = self.leptron_json("library", "use", root, "--json")
        self.assertEqual(result["library"]["id"], CASE["marker"]["id"])
        settings = self.home / ".config/leptron/config.json"
        self.assertEqual(json.loads(settings.read_text())["library_selection"],
                         {"path": str(root), "id": CASE["marker"]["id"]})
        for _ in range(2):
            self.assertEqual(self.leptron_json("--json", "library")["state"], "ready")
        self.assertEqual(self.leptron_json("library", "disconnect", "--json")["state"], "unconfigured")
        self.assertEqual(inventory(root), before)
        self.assertEqual(inventory(retained), retained_before)
        self.assertNotIn("library_selection", json.loads(settings.read_text()))

    def test_removable_library_missing_replaced_reinserted(self):
        mount = self.work / "drive"
        mount.mkdir()
        root = make_library(mount / "Library")
        self.leptron("library", "use", root, check=0)
        backup = self.work / "unplugged"
        os.rename(mount, backup)
        mount.mkdir()
        default = make_library(self.home / "Android_Library", CASE["other_identity"])
        before = inventory(self.work)
        self.assertEqual(self.leptron_json("library", "--json")["state"], "disconnected")
        details = self.leptron_json("library", "create", "--json", check=3)
        self.assertEqual(details["reason"], "library-selected")
        self.assertEqual(inventory(self.work), before)
        make_library(root, CASE["other_identity"])
        details = self.leptron_json("library", "--json")
        self.assertEqual(details["state"], "replaced")
        self.assertEqual(details["library"]["id"], CASE["marker"]["id"])
        self.assertEqual(details["library"]["found_id"], CASE["other_identity"])
        self.assertEqual(details["duplicate_ids"], [CASE["other_identity"]])
        mount.rename(self.work / "wrong-drive")
        backup.rename(mount)
        self.assertEqual(self.leptron_json("library", "--json")["state"], "ready")
        self.assertTrue(default.is_dir())

    def test_legacy_hint_and_duplicate_ids_are_read_only(self):
        default = make_library(self.home / "Android_Library")
        old = make_library(self.work / "Legacy")
        config = self.home / ".config/lepton-x86_64/android-library.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"schema_version": 1, "path": str(old), "id": CASE["marker"]["id"]}))
        before = inventory(self.work)
        report = self.leptron_json("library", "--json")
        self.assertEqual(report["state"], "unconfigured")
        self.assertEqual(report["duplicate_ids"], [CASE["marker"]["id"]])
        self.assertEqual({entry["path"] for entry in report["candidates"]}, {str(default), str(old)})
        self.assertEqual(inventory(self.work), before)

    def test_create_accepts_empty_location_and_refuses_when_selected(self):
        location = self.home / "New"
        report = self.leptron_json("library", "create", location, "--json")
        marker = json.loads((location / ".lepton-library.json").read_text())
        self.assertEqual(marker, {"schema_version": 1, "id": report["library"]["id"]})
        self.assertEqual(sorted(inventory(location)), [".lepton-library.json"])
        self.leptron("library", "create", self.home / "Other", check=3)
        self.assertFalse((self.home / "Other").exists())

    def test_invalid_marker_occupied_and_links_refused(self):
        directory = make_library(self.home / "Bad")
        marker = directory / ".lepton-library.json"
        marker.write_text('{"schema_version":2,"id":"obsolete"}')
        alias = self.home / "Alias"
        alias.symlink_to(directory)
        before = inventory(directory)
        self.leptron("library", "use", directory, check=3)
        self.leptron("library", "use", alias, check=3)
        self.leptron("library", "create", directory, check=3)
        self.assertEqual(inventory(directory), before)
        self.leptron("library", "create", self.work / "missing/Library", check=3)
        self.assertFalse((self.work / "missing").exists())

    def test_unmounted_and_unsupported_removable_paths_cannot_be_created(self):
        removable = self.work / "media"
        path = removable / "card/Library"
        with mock.patch.object(library, "REMOVABLE_ROOTS", (removable,)):
            with mock.patch.object(library, "mount_for", return_value=(Path("/"), "ext4")):
                with self.assertRaisesRegex(library.LibraryError, "Mount the storage"):
                    library.check_filesystem(path, creating=True)
            with mock.patch.object(library, "mount_for", return_value=(path.parent, "exfat")):
                with self.assertRaisesRegex(library.LibraryError, "Linux filesystem"):
                    library.check_filesystem(path, creating=True)
            with mock.patch.object(library, "mount_for", return_value=(path.parent, "ext4")):
                library.check_filesystem(path, creating=True)

    def test_exposed_marker_at_unmounted_path_is_disconnected(self):
        root = make_library(self.work / "media" / "card" / "Library")
        with mock.patch.object(library, "REMOVABLE_ROOTS", (self.work / "media",)):
            with mock.patch.object(library, "mount_for", return_value=(Path("/"), "ext4")):
                self.assertEqual(library.probe(root, "selected", CASE["marker"]["id"])["state"], "disconnected")
