# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Exercise independent Library lifecycle commands without a Lepton Runtime."""
import json
import os

from library_cases import catalogue_entry
from support import HomeTestCase


class Application(HomeTestCase):
    def test_library_history_remembers_disconnected_and_replaced_identities(self):
        root = self.work / "Library"
        original = self.work / "Original"
        before = self.leptron_json("library", "create", root, "--json")["library"]["id"]
        self.leptron("library", "disconnect", check=0)
        root.rename(original)
        after = self.leptron_json("library", "create", root, "--json")["library"]["id"]
        history = json.loads((self.home / ".config/leptron/config.json").read_text())["known_libraries"]
        self.assertEqual(history, {before: str(root), after: str(root)})
        self.leptron("library", "use", original, check=0)
        history = json.loads((self.home / ".config/leptron/config.json").read_text())["known_libraries"]
        self.assertEqual(history, {before: str(original), after: str(root)})

    def test_share_is_explicit_and_storage_deduplicates_hardlinks(self):
        root = self.work / "Library"
        share = self.work / "Share"
        share.mkdir()
        self.leptron("library", "create", root, check=0)
        directory, config = catalogue_entry(root)
        package = config["package"]
        self.assertEqual(self.leptron_json("config", "show", package, "--json")["shared_folders"], {})
        self.assertEqual(self.leptron_json("config", "share", "--defaults", "--json")["defaults"][0], "Documents")
        configured = self.leptron_json("config", "share", package, "Example", share, "--json")
        self.assertTrue(configured["shared_folders"]["custom"][0]["read_only"])
        persisted = json.loads((directory / "config.json").read_text())
        self.assertEqual(persisted["future"], config["future"])
        explicit = self.leptron_json("config", "share", package, "Example", share, "--writable", "--json")
        self.assertFalse(explicit["shared_folders"]["custom"][0]["read_only"])
        self.assertEqual(self.leptron_json("profile", "list", "--kept", "--json")["profiles"], [])
        apk = directory / (package + ".apk")
        os.link(apk, directory / "obb" / "other")
        report = self.leptron_json("storage", "--json")
        apk_bytes = next(item["bytes"] for item in report["items"] if item["kind"] == "apk")
        obb_bytes = next(item["bytes"] for item in report["items"] if item["kind"] == "obb")
        self.assertEqual(apk_bytes, apk.stat().st_blocks * 512)
        self.assertEqual(obb_bytes, (directory / "obb").stat().st_blocks * 512)
        self.assertGreater(self.leptron_json("storage", "free", "--json")["filesystem"]["free"], 0)
