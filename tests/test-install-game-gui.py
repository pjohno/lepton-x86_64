#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Leptron: Install Game, end to end: the real GUI script, leptron, the
Android Library and lepton-add-game, with scripted zenity/kdialog stand-ins,
a disposable home, library and Steam folder. Only the dialogs and the
"is Steam running" check are simulated; Steam itself is never run."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "compat_tool/tools"
sys.path.insert(0, str(TOOLS))
import android_library as lib  # noqa: E402
import lepton_steam  # noqa: E402

# The library tests' fake APK reader, fake Android package manager and runtime.
_loader = importlib.machinery.SourceFileLoader("library_tests", str(REPO / "tests/test-android-library.py"))
library_tests = importlib.util.module_from_spec(importlib.util.spec_from_loader(_loader.name, _loader))
_loader.exec_module(library_tests)
runtime = library_tests.runtime

PACKAGE = "org.example.game"
TOOL_ID = "lepton_gui_test"

# One stand-in for zenity and kdialog. Each call is logged; RULES (a JSON
# list) answers it: the first rule whose kind matches and whose "match"
# text occurs in the arguments is used once. Unanswered questions and
# messages are accepted; any other unanswered dialog is cancelled (97).
DIALOG = r'''#!/usr/bin/env python3
import json, os, sys
ui, args = os.path.basename(sys.argv[0]), sys.argv[1:]
kinds = ({"--file-selection": "file", "--entry": "entry", "--question": "question", "--list": "list",
          "--info": "info", "--error": "error"} if ui == "zenity" else
         {"--getopenfilename": "file", "--getexistingdirectory": "folder", "--inputbox": "entry",
          "--yesno": "question", "--radiolist": "list", "--checklist": "list", "--msgbox": "info",
          "--error": "error"})
kind = next((value for key, value in kinds.items() if key in args), "unknown")
if kind == "file" and "--directory" in args:
    kind = "folder"
with open(os.environ["DIALOG_LOG"], "a") as log:
    log.write(json.dumps({"ui": ui, "kind": kind, "args": args}) + "\n")
with open(os.environ["DIALOG_RULES"]) as stream:
    rules = json.load(stream)
text = "\n".join(args)
for index, rule in enumerate(rules):
    if rule["kind"] == kind and rule.get("match", "") in text:
        del rules[index]
        with open(os.environ["DIALOG_RULES"], "w") as stream:
            json.dump(rules, stream)
        if rule.get("output") is not None:
            print(rule["output"])
        sys.exit(rule.get("rc", 0))
sys.exit(0 if kind in {"question", "info", "error"} else 97)
'''

# lepton-add-game with Steam's running state from FAKE_STEAM_RUNNING.
SHIM = r'''#!/usr/bin/env python3
import importlib.machinery, importlib.util, os, sys, zipfile
from pathlib import Path
loader = importlib.machinery.SourceFileLoader("lepton_add_game", str(Path(__file__).with_name("lepton-add-game.real")))
module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(module)
module.steam_running = lambda: os.environ.get("FAKE_STEAM_RUNNING") == "1"
try:
    module.main()
except (ValueError, OSError, UnicodeError, zipfile.BadZipFile) as exc:
    print("ERROR:", exc, file=sys.stderr)
    sys.exit(1)
'''


def question(match, rc=0):
    return {"kind": "question", "match": match, "rc": rc}


class InstallGameTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        (self.home / "Downloads").mkdir(parents=True)
        self.config_home = self.home / ".config"
        # The install: real tools, with the shim in front of lepton-add-game.
        self.install_root = self.base / "tool"
        self.tools = self.install_root / "compat_tool/tools"
        self.tools.mkdir(parents=True)
        for name in ("leptron", "android_library.py", "android_profiles.py", "lepton_host.py", "lepton_library_core.py", "lepton_reset.py", "lepton_steam.py", "lepton-manage-installs",
                     "lepton-steam-account.sh", "lepton-add-game-gui", "lepton_menu.py", "lepton_games.py", "lepton_standalone.py",
                     "lepton_retention.py", "lepton_retained_guard.py", "leptron_completion.py", "lepton-desktop-launch", "lepton_runtime.py",
                     "lepton_bundle_lib.py", "lepton_guided_install.py"):
            shutil.copy2(TOOLS / name, self.tools / name)
        shutil.copy2(TOOLS / "lepton-add-game", self.tools / "lepton-add-game.real")
        library_tests.script(self.tools / "lepton-add-game", SHIM)
        (self.tools / "lepton-gamescope-bridge").touch()
        # Self-contained, as every v0.5.0 install: Steam starts lepton-x86_64-entry.
        (self.install_root / "compat_tool/lepton-x86_64-entry").touch()
        (self.install_root / "compat_tool/toolmanifest.vdf").write_text('"commandline" "/lepton-x86_64-entry %verb% --"\n')
        (self.install_root / "BUNDLE.json").write_text(json.dumps({"tool_id": TOOL_ID, "gapps": False, "ndk": False, "widevine": False}))
        for name in ("compat_tool/lepton", "compat_tool/liblepton/liblepton.sh",
                     "compat_tool/images/rootfs/system/build.prop", "compat_tool/images/rootfs/vendor/build.prop",
                     "compat_tool/images/rootfs/system/framework/services.jar", "compat_tool/sysbake/system/packages.xml"):
            path = self.install_root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        # Steam: one account to start with, a registered Lepton tool.
        self.steam = self.base / "Steam"
        (self.steam / "compatibilitytools.d").mkdir(parents=True)
        (self.steam / "compatibilitytools.d" / f"{TOOL_ID}.vdf").write_text(
            f'"compatibilitytools" {{ "compat_tools" {{ "{TOOL_ID}" {{ "install_path" "{self.install_root}/compat_tool" }} }} }}')
        (self.steam / "config").mkdir()
        (self.steam / "config/config.vdf").write_text('"CompatToolMapping"\n{\n}\n')
        self.users = [self.add_account("123", "Player One")]
        # Dialog stand-ins and the APK reader.
        self.bin = self.base / "bin"
        self.bin.mkdir()
        library_tests.script(self.bin / "zenity", DIALOG)
        (self.bin / "kdialog").symlink_to("zenity")
        self.extractor = library_tests.script(self.base / "extractor", library_tests.EXTRACTOR)
        self.env = {
            "HOME": str(self.home), "XDG_CONFIG_HOME": str(self.config_home),
            "PATH": f"{self.bin}:{os.environ.get('PATH','/usr/bin:/bin')}",
            "XDG_DATA_HOME": str(self.home/"data"), "XDG_CACHE_HOME":str(self.home/"cache"),
            "XDG_RUNTIME_DIR":str(self.base/"runtime"), "PYTHONDONTWRITEBYTECODE":"1",
            "LEPTON_PROC_ROOT":str(self.base/"proc"), "LEPTON_PODMAN":str(self.base/"no-podman"), "LEPTON_APK_EXTRACTOR": str(self.extractor),
            "LEPTON_APKSIGNER": "none", "LEPTON_STEAM_ROOT": str(self.steam),
            "DIALOG_LOG": str(self.base / "dialogs.log"), "DIALOG_RULES": str(self.base / "rules.json"),
        }
        (self.base/'runtime').mkdir(mode=0o700)
        (self.base/'proc').mkdir()
        for key in ('PYTHONPATH','LEPTON_COMPAT_PYTHON'):
            if key in os.environ:self.env[key]=os.environ[key]
        # This process reads the same library settings as the GUI.
        environment = patch.dict(os.environ, {key: self.env[key] for key in (
            "HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "LEPTON_PROC_ROOT", "LEPTON_PODMAN", "LEPTON_APK_EXTRACTOR", "LEPTON_APKSIGNER", "LEPTON_STEAM_ROOT")})
        environment.start()
        self.addCleanup(environment.stop)
        self.library = self.home / "Android_Library"

    # ------------------------------------------------------------ fixtures
    def add_account(self, account, persona=None):
        user = self.steam / "userdata" / account
        (user / "config").mkdir(parents=True)
        if persona:
            login = self.steam / "config/loginusers.vdf"
            entries = login.read_text()[len('"users"\n{\n'):-2] if login.exists() else ""
            entries += '\t"%d"\n\t{\n\t\t"PersonaName"\t\t"%s"\n\t}\n' % (76561197960265728 + int(account), persona)
            login.write_text('"users"\n{\n' + entries + "}\n")
        return user

    def apk(self, name, version=1, label="Example Game", pkg=PACKAGE, key="a"):
        path = self.home / "Downloads" / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("AndroidManifest.xml", json.dumps(dict(
                package=pkg, key=key, version=version, split="", label=label)))
            archive.writestr("classes.dex", name)
        return path

    def apkm(self, name, version=1, label="Bundle Game"):
        path = self.home / "Downloads" / name
        with zipfile.ZipFile(path, "w") as archive:
            for entry, split in (("base.apk", ""), ("split_config.x86_64.apk", "config.x86_64")):
                inner = self.base / entry
                with zipfile.ZipFile(inner, "w") as apk:
                    apk.writestr("AndroidManifest.xml", json.dumps(dict(
                        package=PACKAGE, key="a", version=version, split=split, label=label, abis=["x86_64"])))
                archive.write(inner, entry)
                inner.unlink()
        return path

    # ------------------------------------------------------------ running
    def gui(self, rules, ui="zenity", **extra):
        rules = list(rules)
        # Accept the explicit tool choice unless this test supplies its own answer.
        if not any(rule.get("match") == "compatibility tool" for rule in rules):
            rules.append({"kind": "list", "match": "compatibility tool", "output": TOOL_ID})
        (self.base / "rules.json").write_text(json.dumps(rules))
        log = self.base / "dialogs.log"
        log.unlink(missing_ok=True)
        result = subprocess.run(["bash", str(self.tools / "lepton-add-game-gui")], text=True, capture_output=True,
                                env=dict(self.env, LEPTON_DIALOG=ui, **extra), timeout=120)
        self.dialogs = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        left = json.loads((self.base / "rules.json").read_text())
        self.assertEqual([r for r in left if r.get("match") != "compatibility tool"], [], f"unused dialog answers; dialogs were {self.kinds()}\n{result.stderr}")
        return result.returncode

    def kinds(self):
        return [dialog["kind"] for dialog in self.dialogs]

    def text(self, kind):
        """Everything shown in the dialogs of KIND."""
        return "\n".join("\n".join(dialog["args"]) for dialog in self.dialogs if dialog["kind"] == kind)

    def leptron(self, *args, check=True):
        return subprocess.run([sys.executable, str(self.tools / "leptron"), *args], text=True, capture_output=True,
                              env=dict(self.env), check=check)

    def shortcuts(self, user):
        path = user / "config/shortcuts.vdf"
        if not path.exists():
            return []
        return [entry for entry in lepton_steam.read_binary(path.read_bytes())[0].values() if isinstance(entry, dict)]

    def library_apk(self, suffix=".apk", root=None):
        return (root or self.library) / PACKAGE / (PACKAGE + suffix)

    def snapshot(self, path):
        return {str(item.relative_to(path)): item.read_bytes() if item.is_file() else None
                for item in sorted(path.rglob("*"))} if path.exists() else None

    def install_new(self, apk, ui="zenity", name="My Game", location="default"):
        """The usual first installation, accepted at every step."""
        rules = [{"kind": "file", "output": str(apk)}]
        if location:
            rules.append({"kind": "list", "match": "Android Library folder", "output": location})
        rules += [{"kind": "entry", "output": name}, question("Steam is closed")]
        self.assertEqual(self.gui(rules, ui), 0, self.text("error"))

    # ------------------------------------------------------------ tests
    def test_xapk_install_update_and_cancel_preserve_launcher_identity(self):
        download=self.apkm('game.xapk')
        original=download.read_bytes();self.install_new(download)
        self.assertEqual(download.read_bytes(),original)
        shortcut=self.shortcuts(self.users[0]);self.menu_launcher()
        import lepton_menu
        record=lepton_menu.records()[0];desktop=lepton_menu.filename(record['id']);before=desktop.read_bytes()
        update=self.apkm('update.xapk',2)
        self.assertEqual(self.gui([{'kind':'file','output':str(update)},question('Update application',1)]),0)
        self.assertIsNone(lib.load_candidate(self.library/PACKAGE,lib.load_app(self.library,PACKAGE)[1]))
        self.assertEqual(self.gui([{'kind':'file','output':str(update)},question('Update application')]),0,self.text('error'))
        self.assertEqual(self.shortcuts(self.users[0]),shortcut)
        self.assertEqual(desktop.read_bytes(),before)
        self.assertEqual(lib.load_candidate(self.library/PACKAGE,lib.load_app(self.library,PACKAGE)[1])['config']['version_code'],2)

    def second_tool(self, tool_id="lepton_second"):
        other = self.base / "tool2"
        shutil.copytree(self.install_root, other, symlinks=True)
        (other / "BUNDLE.json").write_text(json.dumps({"tool_id": tool_id, "gapps": False, "ndk": False, "widevine": False}))
        (self.steam / "compatibilitytools.d" / f"{tool_id}.vdf").write_text(
            f'"compatibilitytools" {{ "compat_tools" {{ "{tool_id}" {{ "install_path" "{other}/compat_tool" }} }} }}')
        return tool_id

    def test_with_several_tools_the_game_tool_is_chosen_before_installing(self):
        second = self.second_tool()
        download = self.apk("Example Game.apk")
        # Cancelling the tool choice installs nothing.
        self.assertEqual(self.gui([{"kind": "file", "output": str(download)},
                                   {"kind": "list", "match": "Android Library folder", "output": "default"},
                                   {"kind": "list", "match": "for this game", "rc": 1}]), 0)
        self.assertIn("No Lepton compatibility tool was chosen", self.text("info"))
        self.assertFalse(self.library_apk().exists())
        chooser = next(d for d in self.dialogs if d["kind"] == "list" and "for this game" in "\n".join(d["args"]))["args"]
        self.assertIn(TOOL_ID, chooser)
        self.assertIn(second, chooser)
        # Chosen: the game keeps it, and its Steam shortcut uses it.
        self.assertEqual(self.gui([{"kind": "file", "output": str(download)},
                                   {"kind": "list", "match": "for this game", "output": second},
                                   {"kind": "entry", "output": "My Game"}, question("Steam is closed")]), 0,
                         self.text("error"))
        self.assertEqual(lib.load_app(self.library, PACKAGE)[1]["standalone_tool"]["tool_id"], second)
        self.assertIn(f'"{second}"', (self.steam / "config/config.vdf").read_text())
        self.assertEqual(sum(d["kind"] == "list" and "compatibility tool" in "\n".join(d["args"])
                             for d in self.dialogs), 1, "asked once, not again for Steam")

    def test_first_install_creates_the_default_library_and_a_library_shortcut(self):
        download = self.apk("Example Game.apk")
        original = download.read_bytes()
        self.install_new(download)
        self.assertEqual(self.kinds(), ["file", "list", "entry", "question", "info"])
        # Default preselected: the user taps it, nothing to type.
        location = next(d for d in self.dialogs if d["kind"] == "list")["args"]
        self.assertEqual(location[location.index("default") - 1], "TRUE")
        self.assertEqual(lib.library(), self.library)
        apk = self.library_apk()
        self.assertTrue(apk.is_file())
        # The app is a normal library app: leptron lists it.
        listed = self.leptron("list", "--tsv").stdout.splitlines()
        self.assertEqual([line.split("\t")[:2] for line in listed], [[PACKAGE, "Example Game"]])
        # The shortcut targets the library APK, never the download.
        entries = self.shortcuts(self.users[0])
        self.assertEqual([(e["AppName"], e["Exe"]) for e in entries], [("My Game", f'"{apk}"')])
        self.assertIn(f'"{entries[0]["appid"]}"', (self.steam / "config/config.vdf").read_text())
        self.assertEqual(download.read_bytes(), original)
        info = self.text("info")
        self.assertIn("was added to Steam (Non-Steam games) for Player One (account ID 123)", info)
        self.assertIn(f"Created the Android Library at {self.library}", info)
        self.assertIn("downloaded file is no longer needed", info)
        # The name offered is the app's own label, not the file name.
        entry = next(d for d in self.dialogs if d["kind"] == "entry")["args"]
        self.assertEqual(entry[-1], "--entry-text=Example Game")

    def test_existing_library_apkm_with_kdialog(self):
        self.library = lib.initialize(self.home / "Games Library")
        download = self.apkm("Bundle.apkm")
        self.assertEqual(self.gui([{"kind": "file", "output": str(download)}, {"kind": "entry", "output": ""},
                                   question("Steam is closed")], "kdialog"), 0, self.text("error"))
        self.assertEqual(self.kinds(), ["file", "entry", "question", "info"])  # no location question
        self.assertTrue(all(d["ui"] == "kdialog" for d in self.dialogs))
        apk = self.library_apk(".apkm")
        self.assertEqual([(e["AppName"], e["Exe"]) for e in self.shortcuts(self.users[0])],
                         [("Bundle Game", f'"{apk}"')])
        self.assertEqual(self.leptron("list", "--tsv").stdout.split("\t")[0], PACKAGE)

    def test_custom_location_and_occupied_folders(self):
        card = self.base / "SD Card"
        (card / "Photos").mkdir(parents=True)
        (card / "notes.txt").write_text("mine")
        before = self.snapshot(card)
        download = self.apk("game.apk")
        pick = [{"kind": "file", "output": str(download)},
                {"kind": "list", "match": "Android Library folder", "output": "other"},
                {"kind": "folder", "output": str(card)}]
        # Declined twice: nothing is created or configured.
        self.assertEqual(self.gui(pick + [question("Create folder inside", 1), question("Use this folder", 1)]), 0)
        self.assertEqual(self.snapshot(card), before)
        self.assertIsNone(lib.configured())
        self.assertIn("already contains other files", self.text("question"))
        # A new folder inside it (the recommended answer).
        self.assertEqual(self.gui(pick + [question("Create folder inside"), {"kind": "entry", "output": "G"},
                                          question("Steam is closed")]), 0, self.text("error"))
        self.assertEqual(lib.library(), card / "Android_Library")
        self.assertEqual({k: v for k, v in self.snapshot(card).items() if not k.startswith("Android_Library")},
                         before)
        self.assertEqual(self.shortcuts(self.users[0])[0]["Exe"], f'"{self.library_apk(root=card / "Android_Library")}"')
        # The occupied folder itself, after the warning; its files are kept.
        lib.forget()
        shutil.rmtree(card / "Android_Library")
        (self.users[0] / "config/shortcuts.vdf").unlink()
        self.assertEqual(self.gui(pick + [question("Create folder inside", 1), question("Use this folder"),
                                          {"kind": "entry", "output": "G"}, question("Steam is closed")]), 0)
        self.assertEqual(lib.library(), card)
        self.assertIn("WARNING: use", self.text("question"))
        self.assertEqual({k: v for k, v in self.snapshot(card).items() if k in before}, before)

    def test_an_sd_card_top_folder_gets_a_library_folder_inside_it(self):
        empty, full = self.base / "media/Empty Card", self.base / "media/Full Card"
        empty.mkdir(parents=True)
        (full / "Photos").mkdir(parents=True)
        (full / "notes.txt").write_text("mine")
        table = self.base / "mountinfo"
        table.write_text("36 1 0:1 / / rw - btrfs /dev/a rw\n" + "".join(
            f"{40 + n} 36 179:{n} / {str(card).replace(' ', chr(92) + '040')} rw - ext4 /dev/mmcblk0p{n} rw\n"
            for n, card in enumerate((empty, full))))
        mounts = {"LEPTON_MOUNTINFO": str(table)}
        before = self.snapshot(self.base / "media")
        download = self.apk("game.apk")

        def pick(card):
            return [{"kind": "list", "match": "Android Library folder", "output": "other"},
                    {"kind": "folder", "output": str(card)}]

        # Declined: chosen again, and the default is used; the cards are untouched.
        rules = [{"kind": "file", "output": str(download)}, *pick(empty), question("Choose another folder", 1),
                 {"kind": "list", "match": "Android Library folder", "output": "default"},
                 {"kind": "entry", "output": "G"}, question("Steam is closed")]
        self.assertEqual(self.gui(rules, **mounts), 0, self.text("error"))
        self.assertIn("top folder of a drive", self.text("question"))
        self.assertNotIn("WARNING", self.text("question"))
        self.assertEqual(lib.library(), self.library)
        self.assertEqual(self.snapshot(self.base / "media"), before)
        # Accepted, for an empty card and for one with files: Android_Library inside it,
        # without the occupied-folder questions.
        for card in (empty, full):
            with self.subTest(card=card.name):
                lib.forget()
                (self.users[0] / "config/shortcuts.vdf").unlink()
                rules = [{"kind": "file", "output": str(download)}, *pick(card), question("Create folder inside"),
                         {"kind": "entry", "output": "G"}, question("Steam is closed")]
                self.assertEqual(self.gui(rules, **mounts), 0, self.text("error"))
                self.assertNotIn("already contains other files", self.text("question"))
                self.assertEqual(lib.library(), card / "Android_Library")
                self.assertEqual(self.shortcuts(self.users[0])[0]["Exe"],
                                 f'"{self.library_apk(root=card / "Android_Library")}"')
        self.assertEqual({k: v for k, v in self.snapshot(self.base / "media").items()
                          if "Android_Library" not in k}, before)

    def test_a_folder_that_cannot_hold_the_library_is_explained_and_chosen_again(self):
        steam_inside = self.steam / "library"  # protected: overlaps Steam's own data
        download = self.apk("game.apk")
        rules = [{"kind": "file", "output": str(download)},
                 {"kind": "list", "match": "Android Library folder", "output": "other"},
                 {"kind": "folder", "output": str(self.home / ".config/lepton-x86_64")},
                 {"kind": "list", "match": "Android Library folder", "output": "default"},
                 {"kind": "entry", "output": "G"}, question("Steam is closed")]
        self.assertEqual(self.gui(rules), 0)
        self.assertIn("cannot hold the Android Library", self.text("error"))
        self.assertIn("overlaps protected data", self.text("error"))
        self.assertEqual(lib.library(), self.library)
        self.assertFalse(steam_inside.exists())

    def test_cancelling_after_the_import_keeps_the_app_in_the_library(self):
        download = self.apk("game.apk")
        for label, rules in {
            "name": [{"kind": "entry", "rc": 1}],
            "account": [{"kind": "entry", "output": "G"}, {"kind": "list", "match": "which Steam account", "rc": 1}],
            "exit Steam": [{"kind": "entry", "output": "G"},  # two accounts by now: the first is chosen
                           {"kind": "list", "match": "which Steam account", "output": str(self.users[0])},
                           question("Steam is closed", 1)],
        }.items():
            with self.subTest(label):
                if label == "account":
                    self.users.append(self.add_account("456", "Player Two"))
                shutil.rmtree(self.library, ignore_errors=True)
                lib.settings_path().unlink(missing_ok=True)
                start = [{"kind": "file", "output": str(download)},
                         {"kind": "list", "match": "Android Library folder", "output": "default"}]
                self.assertEqual(self.gui(start + rules), 0)
                self.assertTrue(self.library_apk().is_file())
                self.assertIn("is in your Android Library, but it was not added to Steam", self.text("info"))
                self.assertIn(f"leptron add-to-steam {PACKAGE}", self.text("info"))
                self.assertTrue(all(self.shortcuts(user) == [] for user in self.users))

    def test_same_file_again_is_a_noop_even_with_another_account_available(self):
        download=self.apk('game.apk');self.install_new(download)
        second=self.add_account('456','Player Two')
        before=self.snapshot(self.library),self.snapshot(self.steam)
        self.assertEqual(self.gui([{'kind':'file','output':str(download)}]),0)
        self.assertIn('already installed',self.text('info'))
        self.assertFalse(any(d['kind'] in ('entry','list','question') for d in self.dialogs))
        self.assertEqual((self.snapshot(self.library),self.snapshot(self.steam)),before)
        # Adding another account is an explicit launcher action, not an import.
        self.leptron('add-to-steam',PACKAGE,'--userdata',str(second),'--tool-id',TOOL_ID,'--name','Theirs')
        self.assertEqual(len(self.shortcuts(second)),1)
        self.assertEqual(self.snapshot(self.library),before[0])

    def test_updates_keep_the_shortcut_appid_and_android_profiles(self):
        download = self.apk("game v1.apk")
        self.install_new(download)
        shortcut = self.shortcuts(self.users[0])[0]
        apk = self.library_apk()
        # The downloaded file is gone: the game still launches from the library.
        download.unlink()
        android = library_tests.FakeAndroid()
        receipt = self.launch(android)
        self.assertEqual(receipt["installed_version"], 1)
        # A newer file through the GUI: staged, the shortcut is kept as it is.
        newer = self.apk("game v2.apk", 2)
        self.assertEqual(self.gui([{"kind": "file", "output": str(newer)}, question("Update application")]), 0, self.text("error"))
        self.assertIn("is in your Android Library as version 1 (1). This file is version 2 (2)", self.text("question"))
        self.assertIn("is prepared", self.text("info"))
        self.assertEqual(self.shortcuts(self.users[0]), [shortcut])
        self.assertEqual(lib.load_candidate(self.library / PACKAGE, lib.load_app(self.library, PACKAGE)[1])
                         ["config"]["version_code"], 2)
        receipt = self.launch(android)
        self.assertEqual(receipt["installed_version"], 2)
        self.assertEqual(lib.load_app(self.library, PACKAGE)[1]["version_code"], 2)
        # A third version through the command line, for the GUI-installed app.
        self.leptron("update", str(self.apk("game v3.apk", 3)))
        self.assertEqual(self.launch(android)["installed_version"], 3)
        self.assertEqual(self.shortcuts(self.users[0]), [shortcut])
        self.assertEqual(apk, self.library_apk())
        self.assertEqual(sorted(p.name for p in (self.base / "profiles").iterdir()), [str(shortcut["appid"])])
        info = json.loads(self.leptron("info", PACKAGE, "--json").stdout)
        self.assertEqual([s["appid"] for s in info["steam_shortcuts"]], [shortcut["appid"]])
        # The old file is refused as a downgrade, with nothing changed.
        before = self.snapshot(self.library)
        self.assertEqual(self.gui([{"kind": "file", "output": str(self.apk("game v1.apk"))}]), 1)
        self.assertIn("older version than the one in your Android Library", self.text("error"))
        self.assertIn("downgrade refused (library has 3, incoming 1)", self.text("error"))
        self.assertEqual(self.snapshot(self.library), before)

    def menu_launcher(self):
        private=Path(self.env['XDG_DATA_HOME'])/'lepton-commands';private.mkdir(parents=True,exist_ok=True)
        shutil.copy2(TOOLS/'lepton-desktop-launch',private/'lepton-desktop-launch')
        self.leptron('add-to-menu',PACKAGE,'--tool-id',TOOL_ID)

    def test_updates_with_both_steam_menu_or_no_launchers_never_enter_launcher_flow(self):
        self.install_new(self.apk('first.apk'))
        self.menu_launcher()
        android=library_tests.FakeAndroid();self.launch(android)
        standalone=self.library/lib.PROFILES/PACKAGE/'baked';standalone.mkdir(parents=True)
        import lepton_runtime
        lepton_runtime.record_new(standalone.parent,self.install_root/'compat_tool',PACKAGE)
        (standalone/'account-state').write_text('preserve standalone sign-in and progress')
        paths=(self.steam,Path(self.env['XDG_DATA_HOME']),self.base/'profiles',standalone)
        for version,state in enumerate(('both','steam','none','menu'),2):
            with self.subTest(state=state):
                if state=='steam':self.leptron('remove-from-menu',PACKAGE,'--yes')
                if state=='none':self.leptron('remove-from-steam',PACKAGE,'--yes')
                if state=='menu':self.menu_launcher()
                before=[self.snapshot(path) for path in paths]
                newer=self.apk('unrelated-filename-'+str(version)+'.apk',version)
                self.assertEqual(self.gui([{'kind':'file','output':str(newer)},question('Update application')],
                                         ui='zenity' if version%2==0 else 'kdialog',FAKE_STEAM_RUNNING='1'),0,self.text('error'))
                self.assertEqual(self.kinds(),['file','question','info'])
                self.assertEqual([self.snapshot(path) for path in paths],before)
                self.assertEqual(len(list(lib.app_entries(self.library))),1)
                # An already-prepared update also terminates without launcher creation.
                self.assertEqual(self.gui([{'kind':'file','output':str(newer)}]),0)
                self.assertNotIn('entry',self.kinds());self.assertNotIn('list',self.kinds())
                self.assertEqual([self.snapshot(path) for path in paths],before)

    def test_update_confirmation_cancellation_is_read_only(self):
        self.install_new(self.apk('first.apk'));self.menu_launcher()
        before=self.snapshot(self.library),self.snapshot(self.steam),self.snapshot(Path(self.env['XDG_DATA_HOME']))
        self.assertEqual(self.gui([{'kind':'file','output':str(self.apk('second.apk',2))},question('Update application',1)]),0)
        self.assertEqual(self.kinds(),['file','question'])
        self.assertEqual((self.snapshot(self.library),self.snapshot(self.steam),self.snapshot(Path(self.env['XDG_DATA_HOME']))),before)

    def test_apkm_existing_application_updates_without_any_launcher(self):
        self.leptron('install',str(self.apkm('first.apkm',1)))
        self.assertEqual(self.gui([{'kind':'file','output':str(self.apkm('second.apkm',2))},question('Update application')],ui='kdialog'),0)
        self.assertEqual(self.kinds(),['file','question','info'])
        self.assertEqual(self.shortcuts(self.users[0]),[])
        self.assertEqual(lib.load_candidate(self.library/PACKAGE,lib.load_app(self.library,PACKAGE)[1])['config']['version_code'],2)

    def launch(self, android):
        """A Steam launch of the shortcut's library APK, as the launcher does it."""
        shortcut = self.shortcuts(self.users[0])[0]
        target = shortcut["Exe"].strip('"')
        directory = lib.runtime_app(self.library, target)[1]
        self.assertEqual(directory, str(self.library / PACKAGE))
        baked = self.base / "profiles" / str(shortcut["appid"]) / "baked"
        if not baked.exists():
            baked.mkdir(parents=True)
            lib.atomic_json(baked / "lepton-managed.json",
                            dict(schema_version=1, package=PACKAGE, installed=None, pending=None))
        _, config, _ = lib.load_app(self.library, PACKAGE)
        candidate = lib.load_candidate(self.library / PACKAGE, config)
        android.versions = {c["apks"]["base.apk"]: c["version_code"]
                            for c in [config] + ([candidate["config"]] if candidate else [])}
        with patch.object(runtime, "Android", lambda context: android), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            runtime.profile_install(self.library, PACKAGE, baked, "ctx", False)
        return lib.read_json(next((self.library / PACKAGE / ".profiles").glob("*.json")))

    def test_refused_files_change_nothing(self):
        self.install_new(self.apk("game.apk"))
        before = self.snapshot(self.library), self.shortcuts(self.users[0])
        damaged = self.home / "Downloads/damaged.apk"
        damaged.write_bytes(b"not an apk")
        cases = {
            "damaged": (damaged, "This file cannot be installed"),
            "same version": (self.apk("rebuilt.apk", key="b"), "same version as the one in your Android Library"),
            "format": (self.apkm("game.apkm"), "in the other format"),
        }
        for label, (path, message) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.gui([{"kind": "file", "output": str(path)}]), 1)
                self.assertIn(message, self.text("error"))
                self.assertIn("Nothing was changed", self.text("error"))
                self.assertEqual((self.snapshot(self.library), self.shortcuts(self.users[0])), before)

    def test_steam_still_running_keeps_the_app_and_changes_no_shortcut(self):
        self.assertEqual(self.gui([{"kind": "file", "output": str(self.apk("game.apk"))},
                                   {"kind": "list", "match": "Android Library folder", "output": "default"},
                                   {"kind": "entry", "output": "G"}, question("Steam is closed")],
                                  FAKE_STEAM_RUNNING="1"), 1)
        self.assertIn("Steam is still running", self.text("error"))
        self.assertIn("stays in your Android Library", self.text("error"))
        self.assertEqual(self.shortcuts(self.users[0]), [])
        self.assertTrue(self.library_apk().is_file())

    def test_unavailable_library_and_no_steam_account(self):
        lib.initialize(self.library)
        self.library.rename(self.home / "away")
        self.assertEqual(self.gui([{"kind": "file", "output": str(self.apk("game.apk"))}]), 1)
        self.assertIn("is not available", self.text("error"))
        self.assertIn("Connect its drive or SD card", self.text("error"))
        (self.home / "away").rename(self.library)
        shutil.rmtree(self.steam / "userdata")
        self.assertEqual(self.gui([{"kind": "file", "output": str(self.apk("game.apk"))},
                                   {"kind": "entry", "output": "G"}]), 1)
        self.assertIn("No Steam account was found", self.text("error"))
        self.assertTrue(self.library_apk().is_file())

    def test_kdialog_several_accounts_and_cancelling_the_file_picker(self):
        second = self.add_account("456", "Player Two")
        download = self.apk("game.apk")
        self.assertEqual(self.gui([{"kind": "file", "output": str(download)},
                                   {"kind": "list", "match": "Android Library folder", "output": "default"},
                                   {"kind": "entry", "output": "K"},
                                   {"kind": "list", "match": "which Steam account", "output": str(second)},
                                   question("Steam is closed")], "kdialog"), 0, self.text("error"))
        self.assertEqual(self.shortcuts(self.users[0]), [])
        self.assertEqual([e["AppName"] for e in self.shortcuts(second)], ["K"])
        accounts = next(d for d in self.dialogs if "which Steam account" in "\n".join(d["args"]))["args"]
        self.assertEqual(accounts[accounts.index(str(second)) + 1:accounts.index(str(second)) + 3],
                         ["Player Two (account ID 456)", "off"])
        self.assertEqual(self.gui([{"kind": "file", "rc": 1}], "kdialog"), 0)
        self.assertEqual(self.kinds(), ["file"])

    def test_the_gui_only_uses_leptron_for_the_library(self):
        source = (TOOLS / "lepton-add-game-gui").read_text()
        for word in ("android_library", "--import", "lepton-play", "shortcuts.vdf"):
            self.assertNotIn(word, source)
        self.assertNotRegex(source, r"(?m)^[^#]*\bsteam\b +-")  # never runs Steam


if __name__ == "__main__":
    unittest.main()
