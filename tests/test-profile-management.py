#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Android profile fixtures (ProfileCase) and the profile module checks that
do not go through a command line. The leptron profiles, library and
uninstall command tests left with the CLI in Phase 3g; Leptron tests its own.

Everything runs in a disposable home: a fake Steam folder (two Steam
libraries, two accounts), fake profiles, a stand-in Podman, a fake /proc
and mount table. No real profile, container, Steam file or drive is
touched. Uses the library tests' fake APK reader.
"""
import contextlib
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "compat_tool/tools"
sys.path.insert(0, str(TOOLS))
import android_library as lib  # noqa: E402
import android_profiles as profiles  # noqa: E402
import lepton_host as host  # noqa: E402
import lepton_reset  # noqa: E402
import lepton_steam  # noqa: E402


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


library_tests = load("library_tests", REPO / "tests/test-android-library.py")
steam_shortcuts = load("steam_shortcuts", REPO / "tests/fixtures/steam_shortcuts.py")
PACKAGE = library_tests.package
FINGERPRINT = "ab" * 32

# Podman, as far as profile management sees it. PODMAN_FAKE_CONTAINERS holds the
# JSON `podman ps` prints; `unshare` runs its command directly (the test
# owns every file); every call is logged.
PODMAN = r'''#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
with open(os.environ["PODMAN_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")
state = os.environ["PODMAN_FAKE_CONTAINERS"]
containers = json.load(open(state)) if os.path.exists(state) else []
if os.environ.get("PODMAN_FAKE_BROKEN"):
    sys.exit(125)
if args[:1] == ["ps"]:
    print(json.dumps(containers))
elif args[:1] == ["unshare"]:
    if args[1:3] == ["cat", "/proc/self/mountinfo"]:
        extra = os.environ.get("PODMAN_FAKE_NS_MOUNTINFO")
        print(open(extra).read() if extra and os.path.exists(extra) else "", end="")
        sys.exit(0)
    sys.exit(subprocess.call(args[1:]))
elif args[:2] == ["container", "inspect"]:
    for item in containers:
        if item["Names"][0] == args[-1]:
            print(("true" if item["State"] == "running" else "false") + " " +
                  item["Labels"].get("STEAM_COMPAT_DATA_PATH", ""))
            sys.exit(0)
    sys.exit(125)
elif args[:1] == ["rm"]:
    json.dump([item for item in containers if item["Names"][0] != args[-1]], open(state, "w"))
else:
    sys.exit(125)
'''
MOUNTINFO = "1 0 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw\n"


def tree(path):
    """Everything under PATH: (relative path, kind, contents or link)."""
    result = []
    for root, dirs, files in os.walk(path):
        for name in sorted(dirs + files):
            item = Path(root) / name
            relative = str(item.relative_to(path))
            if item.is_symlink():
                result.append((relative, "link", os.readlink(item)))
            elif item.is_dir():
                result.append((relative, "dir", None))
            else:
                result.append((relative, "file", item.read_bytes()))
    return sorted(result)


class ProfileCase(library_tests.LibraryCase):
    def setUp(self):
        super().setUp()
        home = self.home
        self.steam = home / "Steam"
        self.compat = self.steam / "steamapps/compatdata"
        self.compat.mkdir(parents=True)
        self.sd_steam = home / "SDCard/SteamLibrary"
        (self.sd_steam / "steamapps/compatdata").mkdir(parents=True)
        (self.steam / "steamapps/libraryfolders.vdf").write_text(
            '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n\t"1"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n'
            % (self.steam, self.sd_steam))
        self.user = self.steam / "userdata/123/config"
        self.user.mkdir(parents=True)
        self.other_user = self.steam / "userdata/456/config"
        self.other_user.mkdir(parents=True)
        (home / "run").mkdir(mode=0o700, exist_ok=True)
        (home / "proc").mkdir(exist_ok=True)
        self.mountinfo = home / "mountinfo"
        self.mountinfo.write_text(MOUNTINFO)
        self.podman_log = home / "podman.log"
        self.containers = home / "containers.json"
        os.environ.update({
            "LEPTON_STEAM_ROOT": str(self.steam), "XDG_DATA_HOME": str(home / "data"),
            "XDG_CACHE_HOME": str(home / "cache"), "XDG_RUNTIME_DIR": str(home / "run"),
            "LEPTON_PROC_ROOT": str(home / "proc"), "LEPTON_MOUNTINFO": str(self.mountinfo),
            "LEPTON_PODMAN": str(library_tests.script(home / "podman", PODMAN)),
            "PODMAN_LOG": str(self.podman_log), "PODMAN_FAKE_CONTAINERS": str(self.containers)})
        for key in ("PODMAN_FAKE_BROKEN", "PODMAN_FAKE_NS_MOUNTINFO"):
            os.environ.pop(key, None)
        self.library_id = lib.marker_id(self.root)

    # Fixtures --------------------------------------------------------------

    def app(self, pkg=PACKAGE, name=None):
        apk = self.apk(f"{pkg}.apk", pkg=pkg, label=name)
        _, _, path, _ = self.install(apk)
        return path

    receipt_library = True  # profiles made before receipts recorded their library: False

    def profile(self, path, package=PACKAGE, managed=False, fingerprint=FINGERPRINT):
        """A profile as a Lepton launch leaves it."""
        baked = path / "baked"
        (baked / "data_overlay/system").mkdir(parents=True)
        (baked / "data_overlay/system/packages.xml").write_text(package)
        (baked / "data_overlay/data").mkdir()
        (baked / "data_overlay/data/locked").mkdir(mode=0o000)  # Android leaves mode-000 folders
        if fingerprint is not None:
            (baked / profiles.FINGERPRINT).write_text(fingerprint + "\n")
        (path / "internal" / package).mkdir(parents=True)
        (path / "internal" / package / "settings").write_text("settings")
        (path / "external/Android/data" / package).mkdir(parents=True)
        (path / "external/Android/data" / package / "save.dat").write_text("save")
        (path / "external/Documents").mkdir()
        (path / "external/Documents/note.txt").write_text("my note")
        if managed:
            receipt = {"schema_version": 1, "package": package, "installed": {"revision": "r"}, "pending": None}
            if self.receipt_library:
                receipt["library"] = {"id": self.library_id, "path": str(self.root)}
            lib.atomic_json(baked / profiles.RECEIPT, receipt)
            index = self.root / package / ".profiles"
            if not index.parent.is_dir():
                return path  # its app is not (or no longer) in the library: no receipt there
            index.mkdir(exist_ok=True)
            lib.atomic_json(index / (lib.profile_key(baked.resolve()) + ".json"), dict(
                schema_version=1, profile=str(path.resolve()), kind="steam", state="applied",
                installed_revision="r", installed_version=1))
        else:
            (baked / "app_hash").write_text("hash")
        return path

    def shortcut(self, user, appid, name, target, slot=None):
        vdf = user / "shortcuts.vdf"
        entries, data, insertion = (lepton_steam.read_binary(vdf.read_bytes()) if vdf.exists() else ({}, b"", 0))
        vdf.write_bytes(steam_shortcuts.append_shortcut(data, insertion, entries, appid, name, Path(target), ""))
        return appid

    def steam_appid(self, apk, name):
        return lepton_steam.shortcut_appid(apk, name)

    def podman_calls(self):
        return [json.loads(line) for line in self.podman_log.read_text().splitlines()] \
            if self.podman_log.exists() else []

    def steam_running(self, running=True):
        proc = self.home / "proc/4242"
        if running:
            proc.mkdir(exist_ok=True)
            (proc / "comm").write_text("steam\n")
        else:
            (proc / "comm").unlink()
            proc.rmdir()

    def world(self):
        """A typical Deck: a managed game launched from Steam (renamed
        shortcut) and standalone, a legacy APK game whose shortcut was
        deleted, the shared Google Play profile, a Steam game, a Proton
        prefix and an unrelated folder."""
        apk = self.app(name="Example Game")
        self.appid = self.steam_appid(apk, "Example Game")
        self.shortcut(self.user, self.appid, "Renamed in Steam", apk)
        self.managed = self.profile(self.compat / str(self.appid), managed=True)
        self.standalone = self.profile(profiles.standalone_root() / PACKAGE, managed=True)
        self.legacy = self.profile(self.compat / "3000000001", package="org.example.legacy")
        self.google = self.profile(self.compat / str(lepton_steam.google_play_appid()), package="com.android.vending")
        (self.google / "baked/app_hash").unlink()
        self.store = self.profile(self.compat / "1234560", package="com.valve.game")
        self.proton = self.compat / "3000000002"
        (self.proton / "pfx/drive_c").mkdir(parents=True)
        (self.proton / "version").write_text("proton")
        self.unrelated = self.compat / "3000000003"
        (self.unrelated / "something").mkdir(parents=True)
        return apk


class ProfileOperationTests(ProfileCase):
    def test_launch_option_reset_refusals_change_nothing(self):
        self.world()
        before = tree(self.managed)
        with patch.dict(os.environ, {"LEPTON_RESET_APP_DATA": "true"}):
            lib.atomic_json(self.containers, [{"Names": ["lepton-x"], "State": "running",
                                               "Labels": {"STEAM_COMPAT_DATA_PATH": str(self.managed)}}])
            with self.assertRaisesRegex(profiles.Refused, "lepton-x is running"):
                profiles.launch_reset(self.managed)
            self.containers.unlink()
            os.environ["PODMAN_FAKE_BROKEN"] = "1"
            with self.assertRaisesRegex(profiles.Refused, "Podman did not answer"):
                profiles.launch_reset(self.managed)
            del os.environ["PODMAN_FAKE_BROKEN"]
            (self.managed / "pfx").mkdir()
            with self.assertRaisesRegex(profiles.Refused, "Proton"):
                profiles.launch_reset(self.managed)
            (self.managed / "pfx").rmdir()
            with self.assertRaisesRegex(profiles.Refused, "real, absolute folder"):
                profiles.launch_reset(Path(str(self.managed) + "/../" + self.managed.name))
            for root in ("/", str(Path.home())):
                with self.assertRaises(profiles.Refused):
                    profiles.launch_reset(root)
            # A folder with nothing of Lepton's in it: nothing to do.
            self.assertEqual(profiles.launch_reset(self.unrelated), [])
            self.assertTrue((self.unrelated / "something").is_dir())
        self.assertEqual(tree(self.managed), before)

    def test_folders_of_subordinate_ids_are_moved_in_podmans_namespace(self):
        """A folder moved to another parent needs write permission on itself;
        Android's belong to subordinate IDs, so the rename runs in Podman's
        namespace (test-persistence-subuid.sh does this with the real one)."""
        self.world()
        real_rename, refused = os.rename, []

        def rename(source, target):
            if not refused:
                refused.append(source)
                raise PermissionError(13, "Permission denied")
            real_rename(source, target)

        with patch.object(profiles.os, "rename", rename):
            self.leptron_reset_in_process(f"steam-{self.appid}")
        self.assertEqual(os.listdir(self.managed / "baked"), [profiles.FINGERPRINT])
        moves = [call for call in self.podman_calls() if call[:3] == ["unshare", "python3", "-I"]]
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0][-2], str(refused[0]))

    def leptron_reset_in_process(self, key):
        profiles.execute(lambda world: profiles.profile_plan(world, profiles.discover(world)[0], key, "reset"))

    def test_a_starting_game_blocks_removal(self):
        self.world()
        import fcntl
        with open(self.home / "run/lepton.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with patch.object(host.time, "monotonic", side_effect=[0, 100]), \
                    self.assertRaisesRegex(profiles.Refused, "is starting"):
                profiles.execute(lambda world: profiles.clean_plan(world, *profiles.discover(world)))
        self.assertTrue(self.legacy.exists())


class SteamFileTests(ProfileCase):
    def test_shortcut_removal_keeps_other_entries_and_renumbers(self):
        apk = self.app()
        for index in range(4):
            self.shortcut(self.user, 3000000100 + index, f"Game {index}", apk if index == 1 else f"/x/{index}")
        vdf = self.user / "shortcuts.vdf"
        self.assertEqual(lepton_steam.remove_shortcuts(vdf, {3000000101}, {3000000101: "/elsewhere"}), [])
        self.assertEqual(lepton_steam.remove_shortcuts(vdf, {3000000101, 3000000103}), [3000000101, 3000000103])
        entries, _, _ = lepton_steam.read_binary(vdf.read_bytes())
        self.assertEqual(sorted(entries), ["0", "1"])
        self.assertEqual([entries[key]["AppName"] for key in ("0", "1")], ["Game 0", "Game 2"])
        self.steam_running()
        with self.assertRaisesRegex(ValueError, "Exit Steam"):
            lepton_steam.remove_shortcuts(vdf, {3000000100})

    def test_artwork_of_store_games_is_never_returned(self):
        grid = self.steam / "userdata/123/config/grid"
        grid.mkdir()
        (grid / "1234560p.png").write_text("x")
        self.assertEqual(lepton_steam.artwork_files(self.steam, "123", 1234560), [])


class NoAutomaticCleanupTests(unittest.TestCase):
    def test_tool_installation_and_upgrades_never_clean_profiles(self):
        for name in ("lepton-install-bundle", "lepton-manage-installs", "lepton-release-manager",
                     "android-library-runtime"):
            text = (TOOLS / name).read_text()
            for command in ("profiles clean", "profiles remove", "profiles reset", "library reset",
                            "library remove", "--purge"):
                self.assertNotIn(command, text, name)


if __name__ == "__main__":
    unittest.main()
