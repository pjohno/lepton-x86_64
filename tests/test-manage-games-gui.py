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
    def test_standalone_assignment_control_and_no_default(self):
        game_tests=load('manage_runtime_fixture',REPO/'tests/test-game-management.py')
        self.app();game_tests.GameTests.tool(self)
        self.leptron('add-to-menu',PACKAGE,'--tool-id','game_runtime')
        import lepton_menu
        record=lepton_menu.lookup(self.library_id,PACKAGE)
        desktop=lepton_menu.filename(record['id']);before=desktop.read_bytes()
        self.gui([{'kind':'list','match':'What would you like','output':'games'},
                  {'kind':'list','match':'Games in the Android Library','output':PACKAGE},
                  {'kind':'list','match':'('+PACKAGE+')','output':'standalone-tool'},
                  {'kind':'list','match':'compatibility tool','output':'game_runtime'}])
        self.assertEqual(profile_tests.lib.load_app(self.root,PACKAGE)[1]['standalone_tool']['tool_id'],'game_runtime')
        self.assertEqual(desktop.read_bytes(),before)
        # There is no default tool to set: no such page or command.
        self.gui([])  # the main menu, closed
        menu=[item for item in self.dialogs if 'What would you like' in '\n'.join(item['args'])][-1]
        self.assertNotIn('default','\n'.join(menu['args']).lower())
        self.assertNotEqual(self.leptron('tools','standalone-default',check=False).returncode,0)

    def test_steam_assignment_control_keeps_profile_and_shortcut(self):
        game_tests=load('manage_steam_runtime_fixture',REPO/'tests/test-game-management.py')
        self.world();runtime=game_tests.GameTests.tool(self)
        (runtime/'compat_tool/lepton-x86_64-entry').write_text('self-contained fixture')
        config=self.steam/'config/config.vdf';config.parent.mkdir(exist_ok=True)
        config.write_text('"CompatToolMapping" { "'+str(self.appid)+'" { "name" "lepton_old" } }')
        before=profile_tests.tree(self.managed)
        shortcut=lepton_steam.all_shortcuts(self.steam)[0]
        self.gui([{'kind':'list','match':'What would you like','output':'games'},
                  {'kind':'list','match':'Games in the Android Library','output':PACKAGE},
                  {'kind':'list','match':'('+PACKAGE+')','output':'steam-tool'},
                  {'kind':'list','match':'Select Steam shortcut','output':'0'},
                  {'kind':'list','match':'compatibility tool','output':'game_runtime'}])
        self.assertEqual(lepton_steam.compatibility_assignments(self.steam)[0][0]['tool'],'game_runtime')
        self.assertEqual(profile_tests.tree(self.managed),before)
        self.assertEqual(lepton_steam.all_shortcuts(self.steam)[0],shortcut)

    def test_complete_removal_shows_the_plan_then_does_exactly_that(self):
        self.world()
        self.gui([{"kind": "list", "match": "What would you like", "output": "games"},
                  {"kind": "list", "match": "Games in the Android Library", "output": PACKAGE},
                  {"kind": "list", "match": f"({PACKAGE})", "output": "uninstall"},
                  {"kind":"list","match":"Choose what happens","output":"delete"}])
        confirmation = next(text for text in self.texts("question") if "Completely remove" in text)
        self.assertIn("Will delete", confirmation)
        self.assertIn(str(self.managed), confirmation)
        self.assertIn("Will remove the Steam shortcut \"Renamed in Steam\"", confirmation)
        self.assertIn("This cannot be undone.", confirmation)
        self.assertIn("--ok-label=Uninstall and delete app data", confirmation)
        self.assertTrue(any("Done." in text and "start Steam again" in text for text in self.texts("info")))
        self.assertFalse((self.root / PACKAGE).exists())
        self.assertFalse(self.managed.exists() or self.standalone.exists())
        self.assertEqual(lepton_steam.all_shortcuts(self.steam)[0], [])
        self.assertTrue(self.google.exists() and self.legacy.exists() and self.proton.exists())

    def test_dynamic_main_game_options_and_keep_data_uninstall(self):
        self.world()
        self.gui([{'kind':'list','match':'What would you like','output':'games'},
                  {'kind':'list','match':'Games in the Android Library','output':PACKAGE},
                  {'kind':'list','match':'('+PACKAGE+')','output':'uninstall'},
                  {'kind':'list','match':'Choose what happens','output':'keep'}])
        menu=next(t for t in self.texts('list') if 'View game details' in t)
        for label in ('Remove from Steam','Add to application menu','Reset game data','Advanced profile management'):self.assertIn(label,menu)
        self.assertIn('Add to Steam',menu)  # a second Steam account has no shortcut yet
        self.assertNotIn('Remove an installed profile',menu)
        self.assertTrue(self.managed.exists());self.assertTrue(self.standalone.exists())
        self.assertFalse((self.root/PACKAGE).exists())
        self.leptron('profiles','clean','--yes');self.assertTrue(self.managed.exists());self.assertTrue(self.standalone.exists())

    def test_retained_data_page_can_explicitly_delete_uninstalled_app_data(self):
        import lepton_retention
        self.world();self.leptron('uninstall',PACKAGE,'--remove-shortcuts','--yes')
        record=next(r for r in lepton_retention.read_all() if r['launch']=='standalone')
        self.gui([{'kind':'list','match':'What would you like','output':'retained'},
                  {'kind':'list','match':'Retained app data','output':record['id']},
                  {'kind':'list','match':'required runtime fingerprint','output':'remove'}])
        self.assertFalse(self.standalone.exists());self.assertTrue(self.managed.exists())

    def test_cancelling_the_confirmation_changes_nothing(self):
        self.world()
        before = profile_tests.tree(self.home / "Android Library"), profile_tests.tree(self.compat)
        self.gui([{"kind": "list", "match": "What would you like", "output": "games"},
                  {"kind": "list", "match": "Games in the Android Library", "output": PACKAGE},
                  {"kind": "list", "match": f"({PACKAGE})", "output": "reset"},
                  {"kind": "list", "match": "Which app data", "output": f"steam-{self.appid}"},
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

    def xdg_open(self):
        log = self.home / "xdg-open.log"
        profile_tests.library_tests.script(self.home / "bin/xdg-open",
                                           f"#!/bin/sh\nprintf '%s\\n' \"$1\" >> '{log}'\n")
        return log

    def test_unsafe_folders_are_explained_and_opened_never_deleted(self):
        self.world()
        (self.legacy / "pfx").mkdir()
        log = self.xdg_open()
        before = profile_tests.tree(self.legacy)
        self.gui([{"kind": "list", "match": "What would you like", "output": "profiles"},
                  {"kind": "list", "match": "Android profiles:", "output": "steam-3000000001"},
                  {"kind": "list", "match": "NOT SAFE TO DELETE", "output": "open"}])
        menu = next(text for text in self.texts("list") if "NOT SAFE TO DELETE" in text)
        self.assertIn("Proton files", menu)
        self.assertNotIn("remove", menu.split("\n"))
        self.assertNotIn("force", menu.split("\n"))
        self.assertIn("are not safe to delete", next(text for text in self.texts("list") if "Android profiles:" in text))
        self.assertEqual(log.read_text().split(), [str(self.legacy)])
        self.assertEqual(profile_tests.tree(self.legacy), before)

    def ambiguous(self):
        folder = self.compat / "3000000040"
        (folder / "baked").mkdir(parents=True)
        (folder / "baked/leftover").write_text("?")
        (folder / "internal/org.x.y").mkdir(parents=True)
        (folder / "notes.txt").write_text("mine")
        return folder

    def test_an_ambiguous_folder_is_deleted_only_after_the_warning(self):
        self.world()
        folder = self.ambiguous()
        before = profile_tests.tree(folder)
        self.gui([{"kind": "list", "match": "What would you like", "output": "profiles"},
                  {"kind": "list", "match": "Android profiles:", "output": "steam-3000000040"},
                  {"kind": "list", "match": "cannot be sure", "output": "force"},
                  {"kind": "question", "match": "cannot be sure these folders", "rc": 1}])
        self.assertEqual(profile_tests.tree(folder), before)  # declined: nothing changed
        self.assertIn("not the layout of an earlier Lepton release",
                      next(text for text in self.texts("list") if "cannot be sure" in text))
        self.gui([{"kind": "list", "match": "What would you like", "output": "profiles"},
                  {"kind": "list", "match": "Android profiles:", "output": "steam-3000000040"},
                  {"kind": "list", "match": "cannot be sure", "output": "force"},
                  {"kind": "question", "match": "cannot be sure these folders", "rc": 0}])
        confirmation = next(text for text in self.texts("question") if "Will delete" in text)
        self.assertIn(str(folder / "baked"), confirmation)
        self.assertIn("--ok-label=Delete anyway", confirmation)
        self.assertEqual(os.listdir(folder), ["notes.txt"])  # only Lepton's folders went
        self.assertTrue(self.legacy.exists() and self.managed.exists())

    def several(self, ui):
        self.world()
        folder = self.ambiguous()
        (self.store / "pfx").mkdir()  # unsafe: never offered
        separator = "|" if ui == "zenity" else "\n"
        self.gui([{"kind": "list", "match": "What would you like", "output": "profiles"},
                  {"kind": "list", "match": "Android profiles:", "output": "select"},
                  {"kind": "list", "match": "Tick the profiles",
                   "output": separator.join(["steam-3000000001", "steam-3000000040"])},
                  {"kind": "question", "match": "cannot be sure these folders", "rc": 0}], ui=ui)
        offered = next(text for text in self.texts("list") if "Tick the profiles" in text)
        self.assertNotIn("steam-1234560", offered)
        self.assertNotIn(f"steam-{lepton_steam.google_play_appid()}", offered)
        confirmation = next(text for text in self.texts("question") if "Will delete" in text)
        self.assertIn("Delete 2 profile(s)", confirmation)
        self.assertFalse(self.legacy.exists())
        self.assertEqual(os.listdir(folder), ["notes.txt"])
        self.assertTrue(self.managed.exists() and self.google.exists() and self.store.exists())
        self.assertTrue((self.proton / "pfx/drive_c").is_dir())

    def test_several_profiles_are_picked_and_deleted_together(self):
        self.several("zenity")

    def test_several_profiles_with_kdialog(self):
        self.several("kdialog")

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
        (self.root / "Container Storage").mkdir()  # an earlier version's Container Storage
        (self.root / "Container Storage/mine.txt").write_text("mine")
        self.gui([{"kind": "list", "match": "What would you like", "output": "library"},
                  {"kind": "list", "match": "Android Library:", "output": "reset"},
                  {"kind": "question", "match": "Also delete Container Storage", "rc": 1}])
        self.assertEqual((self.root / "Container Storage/mine.txt").read_text(), "mine")
        self.assertFalse((self.root / PACKAGE).exists())
        self.assertTrue((self.root / ".lepton-library.json").is_file())


if __name__ == "__main__":
    unittest.main()
