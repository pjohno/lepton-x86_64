#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Leptron: Manage Games, end to end: the real GUI script and leptron, with
scripted zenity/kdialog stand-ins, in the disposable home, Steam folder and
profiles of the profile-management tests. Only dialogs are simulated."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "compat_tool/tools"


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


profile_tests = load("profile_tests", REPO / "tests/test-profile-management.py")
gui_tests = load("install_game_gui_tests", REPO / "tests/test-install-game-gui.py")
lepton_steam = profile_tests.lepton_steam
PACKAGE = profile_tests.PACKAGE


class ManageGamesCase(profile_tests.ProfileCase):
    def setUp(self):
        super().setUp()
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        for name in ("zenity", "kdialog"):
            profile_tests.library_tests.script(bin_dir / name, gui_tests.DIALOG)
        self.dialog_log = self.home / "dialogs.log"
        self.rules = self.home / "rules.json"
        os.environ.update({"PATH": f"{bin_dir}:{os.environ['PATH']}", "DIALOG_LOG": str(self.dialog_log),
                           "DIALOG_RULES": str(self.rules)})

    def gui(self, rules, ui="zenity"):
        self.rules.write_text(json.dumps(rules))
        self.dialog_log.unlink(missing_ok=True)
        result = subprocess.run([sys.executable, str(TOOLS / "lepton-manage-games")], text=True,
                                capture_output=True, env=dict(os.environ, LEPTON_DIALOG=ui), timeout=600)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.dialogs = [json.loads(line) for line in self.dialog_log.read_text().splitlines()]
        self.assertEqual(json.loads(self.rules.read_text()), [], "every scripted answer is used")
        return self.dialogs

    def texts(self, kind):
        return ["\n".join(item["args"]) for item in self.dialogs if item["kind"] == kind]


class ManageGamesTests(ManageGamesCase):
    def test_complete_removal_shows_the_plan_then_does_exactly_that(self):
        self.world()
        self.gui([{"kind": "list", "match": "What would you like", "output": "games"},
                  {"kind": "list", "match": "Games in the Android Library", "output": PACKAGE},
                  {"kind": "list", "match": f"({PACKAGE})", "output": "purge"}])
        confirmation = next(text for text in self.texts("question") if "Completely remove" in text)
        self.assertIn("Will delete", confirmation)
        self.assertIn(str(self.managed), confirmation)
        self.assertIn("Will remove the Steam shortcut \"Renamed in Steam\"", confirmation)
        self.assertIn("This cannot be undone.", confirmation)
        self.assertIn("--ok-label=Remove everything", confirmation)
        self.assertTrue(any("Done." in text and "start Steam again" in text for text in self.texts("info")))
        self.assertFalse((self.root / PACKAGE).exists())
        self.assertFalse(self.managed.exists() or self.standalone.exists())
        self.assertEqual(lepton_steam.all_shortcuts(self.steam)[0], [])
        self.assertTrue(self.google.exists() and self.legacy.exists() and self.proton.exists())

    def test_cancelling_the_confirmation_changes_nothing(self):
        self.world()
        before = profile_tests.tree(self.home / "Android Library"), profile_tests.tree(self.compat)
        self.gui([{"kind": "list", "match": "What would you like", "output": "games"},
                  {"kind": "list", "match": "Games in the Android Library", "output": PACKAGE},
                  {"kind": "list", "match": f"({PACKAGE})", "output": "reset"},
                  {"kind": "list", "match": "Which profile", "output": f"steam-{self.appid}"},
                  {"kind": "question", "match": "Will delete", "rc": 1}])
        self.assertEqual((profile_tests.tree(self.home / "Android Library"), profile_tests.tree(self.compat)),
                         before)

    def test_shared_google_play_is_marked_and_confirmed_twice(self):
        self.world()
        key = f"steam-{lepton_steam.google_play_appid()}"
        self.gui([{"kind": "list", "match": "What would you like", "output": "profiles"},
                  {"kind": "list", "match": "Android profiles:", "output": key},
                  {"kind": "list", "match": "SHARED", "output": "remove"}])
        listing = next(text for text in self.texts("list") if "Android profiles:" in text)
        self.assertIn("SHARED: Google Play and every game installed from it", listing)
        self.assertIn("orphaned", listing)  # the legacy profile whose shortcut was deleted
        self.assertTrue(any("EVERY game installed from Google Play" in text for text in self.texts("question")))
        self.assertFalse(self.google.exists())
        self.assertTrue(self.managed.exists())

    def test_ambiguous_folders_are_only_explained(self):
        self.world()
        (self.legacy / "pfx").mkdir()
        self.gui([{"kind": "list", "match": "What would you like", "output": "profiles"},
                  {"kind": "list", "match": "Android profiles:", "output": "steam-3000000001"}])
        self.assertTrue(any("does not delete it" in text for text in self.texts("info")))
        self.assertTrue((self.legacy / "baked").is_dir())

    def test_library_page_cleans_orphans_with_kdialog(self):
        self.world()
        self.gui([{"kind": "list", "match": "What would you like", "output": "library"},
                  {"kind": "list", "match": "Android Library:", "output": "clean"}], ui="kdialog")
        self.assertTrue(all(item["ui"] == "kdialog" for item in self.dialogs))
        page = next(text for text in self.texts("list") if "Android Library:" in text)
        self.assertIn(str(self.root), page)
        self.assertIn("Container Storage:", page)
        self.assertFalse(self.legacy.exists())
        self.assertTrue(self.managed.exists() and self.google.exists())

    def test_steam_must_be_closed_for_shortcut_changes(self):
        self.world()
        self.steam_running()
        shortcuts = (self.user / "shortcuts.vdf").read_bytes()
        self.gui([{"kind": "list", "match": "What would you like", "output": "games"},
                  {"kind": "list", "match": "Games in the Android Library", "output": PACKAGE},
                  {"kind": "list", "match": f"({PACKAGE})", "output": "remove-shortcut"},
                  {"kind": "question", "match": "Steam must be closed", "rc": 1}])
        self.assertEqual((self.user / "shortcuts.vdf").read_bytes(), shortcuts)

    def test_library_reset_keeps_container_storage_unless_asked(self):
        self.world()
        (self.root / "Container Storage/mine.txt").write_text("mine")
        self.gui([{"kind": "list", "match": "What would you like", "output": "library"},
                  {"kind": "list", "match": "Android Library:", "output": "reset"},
                  {"kind": "question", "match": "Also delete Container Storage", "rc": 1}])
        self.assertEqual((self.root / "Container Storage/mine.txt").read_text(), "mine")
        self.assertFalse((self.root / PACKAGE).exists())
        self.assertTrue((self.root / ".lepton-library.json").is_file())


if __name__ == "__main__":
    unittest.main()
