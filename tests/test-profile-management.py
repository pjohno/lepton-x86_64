#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Android profile discovery, reset, removal, purge and library cleanup.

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
add_game = load("lepton_add_game", TOOLS / "lepton-add-game")
leptron = load("leptron_cli", TOOLS / "leptron")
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
        vdf.write_bytes(add_game.append_shortcut(data, insertion, entries, appid, name, Path(target), ""))
        return appid

    def steam_appid(self, apk, name):
        return lepton_steam.shortcut_appid(apk, name)

    def leptron(self, *args, check=True):
        result = subprocess.run([sys.executable, str(TOOLS / "leptron"), *args], text=True, capture_output=True,
                                stdin=subprocess.DEVNULL)
        if check and result.returncode:
            self.fail(f"leptron {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}")
        return result

    def listing(self):
        data = json.loads(self.leptron("profiles", "list", "--json").stdout)
        return {profile["id"]: profile for profile in data["profiles"]}, data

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


class DiscoveryTests(ProfileCase):
    def test_profiles_are_identified_and_classified(self):
        apk = self.world()
        found, data = self.listing()
        self.assertEqual(set(found), {f"steam-{self.appid}", f"standalone-{PACKAGE}", "steam-3000000001",
                                      f"steam-{lepton_steam.google_play_appid()}", "steam-1234560"})
        managed = found[f"steam-{self.appid}"]
        self.assertEqual((managed["type"], managed["status"], managed["package"], managed["name"]),
                         ("library", "ok", PACKAGE, "Renamed in Steam"))
        self.assertEqual(managed["library"]["id"], self.library_id)
        self.assertTrue(managed["library"]["available"])
        self.assertTrue(managed["apk_exists"])
        self.assertEqual(managed["shortcuts"][0]["exe"], str(apk))
        self.assertEqual(managed["fingerprint"], FINGERPRINT)
        self.assertGreater(managed["size"], 0)
        self.assertEqual(managed["in_use"], "no")
        standalone = found[f"standalone-{PACKAGE}"]
        self.assertEqual((standalone["type"], standalone["launch"], standalone["status"]), ("library", "standalone", "ok"))
        legacy = found["steam-3000000001"]
        self.assertEqual((legacy["type"], legacy["package"], legacy["status"], legacy["shortcut_exists"]),
                         ("legacy", "org.example.legacy", "orphaned", False))
        google = found[f"steam-{lepton_steam.google_play_appid()}"]
        # Its shortcut is gone, but the shared profile is never an orphan.
        self.assertEqual((google["type"], google["shared"], google["status"]), ("google-play", True, "ok"))
        store = found["steam-1234560"]
        self.assertEqual((store["type"], store["status"]), ("steam-game", "ok"))
        self.assertEqual(data["steam"]["libraries"][1], {"path": str(self.sd_steam), "available": True})
        text = self.leptron("profiles", "info", "steam-3000000001").stdout
        self.assertIn("ORPHANED: its Steam shortcut was deleted", text)
        self.assertIn("none (deleted in Steam)", text)

    def test_profiles_in_every_steam_library(self):
        self.profile(self.sd_steam / "steamapps/compatdata/3000000009", package="org.example.sd")
        self.profile(self.compat / "3000000009", package="org.example.internal")
        found, _ = self.listing()
        ids = [key for key in found if key.startswith("steam-3000000009-")]
        self.assertEqual(len(ids), 2)  # the same AppID in two libraries keeps two IDs
        self.assertEqual({found[key]["steam_library"] for key in ids}, {str(self.steam), str(self.sd_steam)})

    def test_damaged_metadata_and_look_alikes_are_ambiguous_or_unsafe(self):
        self.app()
        no_evidence = self.compat / "3000000004"
        (no_evidence / "baked").mkdir(parents=True)
        (no_evidence / "baked/something").write_text("?")
        damaged = self.profile(self.compat / "3000000005", managed=True)
        (damaged / "baked" / profiles.RECEIPT).write_text("{not json")
        mixed = self.profile(self.compat / "3000000006")
        (mixed / "pfx").mkdir()
        outside = self.home / "outside"
        outside.mkdir()
        (outside / "precious").write_text("precious")
        linked = self.profile(self.compat / "3000000007")
        profiles.remove_tree(linked / "external")
        (linked / "external").symlink_to(outside)
        reset_before = self.compat / "3000000008"  # what the old LEPTON_RESET_APP_DATA left
        (reset_before / "internal/org.x.y").mkdir(parents=True)
        bad_fingerprint = self.profile(self.compat / "3000000009", fingerprint="not a fingerprint")
        found, _ = self.listing()
        for key, status, problem in (("3000000004", "ambiguous", "not the layout"),
                                     ("3000000005", "ambiguous", "receipt"),
                                     ("3000000006", "unsafe", "Proton"),
                                     ("3000000007", "unsafe", "symbolic link"),
                                     ("3000000008", "ambiguous", "no baked"),
                                     ("3000000009", "ambiguous", "damaged Lepton runtime fingerprint")):
            profile = found[f"steam-{key}"]
            self.assertEqual(profile["status"], status, key)
            self.assertIn(problem, " ".join(profile["problems"]), key)
            self.assertEqual(bool(profile["blockers"]), status == "unsafe", key)
            self.assertIsNone(profile["orphaned"], key)  # never an orphan without positive evidence
        before = tree(self.compat), tree(outside)
        self.leptron("profiles", "clean", "--yes")
        self.assertEqual((tree(self.compat), tree(outside)), before)  # never deleted automatically
        # Unsafe folders are refused even with --force; nothing is changed.
        for key in ("steam-3000000006", "steam-3000000007"):
            result = self.leptron("profiles", "remove", key, "--force", "--yes", check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not safe to delete", result.stderr)
        self.assertEqual((tree(self.compat), tree(outside)), before)
        # Ambiguous ones are removed only with --force, and only Lepton's own folders.
        self.assertIn("never deleted automatically",
                      self.leptron("profiles", "remove", "steam-3000000004", "--yes", check=False).stderr)
        self.assertNotEqual(self.leptron("profiles", "reset", "steam-3000000004", "--yes", check=False).returncode, 0)
        self.assertEqual((tree(self.compat), tree(outside)), before)
        (no_evidence / "keep.txt").write_text("keep")
        self.leptron("profiles", "remove", "steam-3000000004", "steam-3000000008", "--force", "--yes")
        self.assertEqual(os.listdir(no_evidence), ["keep.txt"])
        self.assertFalse(reset_before.exists())
        self.assertTrue((mixed / "pfx").is_dir() and (outside / "precious").is_file())

    def test_unreadable_shortcuts_make_no_orphans(self):
        self.profile(self.compat / "3000000001", package="org.example.legacy")
        (self.other_user / "shortcuts.vdf").write_bytes(b"garbage")
        found, data = self.listing()
        self.assertEqual(found["steam-3000000001"]["status"], "ok")
        self.assertIn("could not be read", " ".join(data["warnings"]))


class LegacyProfileTests(ProfileCase):
    """Profiles left by earlier releases, before runtime fingerprints: Valve's
    Lepton 3 (baked overlays, media0, no internal/) and this port before
    2026-11-09 (also app_install_complete and internal/PACKAGE)."""

    def lepton3(self, path, package="org.example.old"):
        baked = path / "baked"
        (baked / "data_overlay/system").mkdir(parents=True)
        (baked / "data_overlay/system/packages.xml").write_text(package)
        (baked / "data_overlay/data/locked").mkdir(parents=True, mode=0o000)
        (baked / "app_overlay").mkdir()
        (baked / "app_overlay/base.apk").write_text("apk")
        (baked / "data_workdir/work").mkdir(parents=True)
        (baked / "app_hash").write_text("hash")
        (baked / "app_mount_dir").write_text(f"/data/app/~~abc==/{package}-xyz==")
        (path / "media0/Android/data" / package).mkdir(parents=True)
        (path / "media0/Pictures").mkdir()
        (path / "media0/Pictures/photo.png").write_text("mine")
        return path

    def early_port(self, path, package="org.example.port"):
        baked = path / "baked"
        (baked / "data_overlay/system").mkdir(parents=True)
        (baked / "app_overlay").mkdir()
        (baked / "app_install_complete").write_text("")
        (path / "internal" / package).mkdir(parents=True)
        (path / "external/Android/data" / package).mkdir(parents=True)
        (path / "external/Documents").mkdir()
        (path / "external/Documents/note.txt").write_text("my note")
        return path

    def test_earlier_releases_are_recognised(self):
        self.app()
        old = self.lepton3(self.compat / "3000000030")
        port = self.early_port(self.compat / "3000000031")
        workdir_only = self.compat / "3000000032"  # a crash left only a work folder
        (workdir_only / "baked/data_workdir/work").mkdir(parents=True)
        wrong_kind = self.lepton3(self.compat / "3000000033")
        profiles.remove_tree(wrong_kind / "baked/app_hash")
        (wrong_kind / "baked/app_hash").mkdir()  # not what Lepton writes: no evidence
        linked_overlay = self.compat / "3000000034"
        (linked_overlay / "baked/app_overlay").mkdir(parents=True)
        (linked_overlay / "baked/data_overlay").symlink_to(self.home)
        found, _ = self.listing()
        for key, package in (("3000000030", "org.example.old"), ("3000000031", "org.example.port")):
            profile = found[f"steam-{key}"]
            self.assertEqual((profile["status"], profile["type"], profile["package"]), ("orphaned", "legacy", package))
            self.assertIn("earlier Lepton release", profile["evidence"])
            self.assertEqual(profile["problems"], [])
        for key in ("3000000032", "3000000033", "3000000034"):
            self.assertEqual(found[f"steam-{key}"]["status"], "ambiguous", key)
        # Recognised orphans are cleaned (remove: the whole profile); the
        # rest is kept, untouched.
        kept = {key: tree(self.compat / key) for key in ("3000000032", "3000000033")}
        self.leptron("profiles", "clean", "--yes")
        self.assertFalse(old.exists() or port.exists())
        for key, before in kept.items():
            self.assertEqual(tree(self.compat / key), before)
        self.assertTrue((linked_overlay / "baked/data_overlay").is_symlink())
        self.assertTrue(self.home.is_dir())

    def test_reset_of_an_earlier_release_keeps_its_shared_files(self):
        self.app()
        old = self.lepton3(self.compat / "3000000030")
        self.leptron("profiles", "reset", "steam-3000000030", "--yes")
        self.assertEqual(os.listdir(old / "baked"), [])
        self.assertEqual((old / "media0/Pictures/photo.png").read_text(), "mine")
        self.assertFalse((old / "media0/Android").exists())

    def test_several_profiles_are_removed_as_one_plan(self):
        self.world()
        old = self.lepton3(self.compat / "3000000030")
        unknown = self.compat / "3000000035"
        (unknown / "internal/org.x.y").mkdir(parents=True)
        keys = ["steam-3000000030", "steam-3000000001", "steam-3000000035"]
        plan = json.loads(self.leptron("profiles", "remove", *keys, "--dry-run", "--json", check=False).stdout)
        self.assertTrue(any("never deleted automatically" in item for item in plan["refusals"]))
        plan = json.loads(self.leptron("profiles", "remove", *keys, "--force", "--dry-run", "--json").stdout)
        self.assertEqual(plan["refusals"], [])
        self.assertEqual(plan["target"], ",".join(keys))
        self.leptron("profiles", "remove", *keys, "--force", "--yes", "--expect", plan["digest"])
        self.assertFalse(old.exists() or self.legacy.exists() or unknown.exists())
        for kept in (self.managed, self.standalone, self.google, self.store, self.proton, self.unrelated):
            self.assertTrue(kept.is_dir(), kept)
        # One unsafe profile among them refuses the whole plan.
        mixed = self.lepton3(self.compat / "3000000036")
        (mixed / "pfx").mkdir()
        result = self.leptron("profiles", "remove", "steam-3000000036", f"steam-{self.appid}", "--force", "--yes",
                              check=False)
        self.assertIn("not safe to delete", result.stderr)
        self.assertTrue((mixed / "baked/data_overlay").is_dir() and self.managed.is_dir())

    def test_a_leftover_mount_of_a_stopped_container_is_recovered(self):
        self.world()
        key = f"steam-{self.appid}"
        ns = self.home / "ns-mountinfo"
        ns.write_text(f"9 1 0:5 / {self.managed}/baked/merged rw - overlay overlay rw\n")
        os.environ["PODMAN_FAKE_NS_MOUNTINFO"] = str(ns)
        # No stopped container to explain it: refused, with advice.
        result = self.leptron("profiles", "remove", key, "--yes", check=False)
        self.assertIn("restart the Steam Deck", result.stderr)
        # Its stopped container is removed first; still mounted: nothing deleted.
        lib.atomic_json(self.containers, [{"Names": ["lepton-old"], "State": "exited",
                                           "Labels": {"STEAM_COMPAT_DATA_PATH": str(self.managed)}}])
        before = tree(self.managed)
        result = self.leptron("profiles", "remove", key, "--yes", check=False)
        self.assertIn("is mounted inside", result.stderr)
        self.assertEqual(tree(self.managed), before)
        # Removing the container released the mount: removed.
        lib.atomic_json(self.containers, [{"Names": ["lepton-old"], "State": "exited",
                                           "Labels": {"STEAM_COMPAT_DATA_PATH": str(self.managed)}}])
        podman = self.home / "podman"
        podman.write_text(podman.read_text().replace(
            "elif args[:1] == [\"rm\"]:", "elif args[:1] == [\"rm\"]:\n    open(os.environ[\"PODMAN_FAKE_NS_MOUNTINFO\"], \"w\").close()"))
        self.leptron("profiles", "remove", key, "--yes")
        self.assertFalse(self.managed.exists())
        del os.environ["PODMAN_FAKE_NS_MOUNTINFO"]

    def test_processes_using_a_profile_are_named(self):
        self.world()
        process = self.home / "proc/778"
        process.mkdir()
        (process / "environ").write_bytes(b"STEAM_COMPAT_DATA_PATH=" + bytes(self.managed) + b"\0")
        (process / "comm").write_text("reaper\n")
        found, _ = self.listing()
        self.assertIn("process 778 (reaper) uses it", found[f"steam-{self.appid}"]["in_use_reasons"])


class ProfileOperationTests(ProfileCase):
    def test_reset_starts_the_game_afresh_and_keeps_the_rest(self):
        apk = self.world()
        shortcuts = (self.user / "shortcuts.vdf").read_bytes()
        receipts = self.root / PACKAGE / ".profiles"
        self.assertEqual(len(list(receipts.iterdir())), 2)
        base = self.managed / "lepton-base" / ("a" * 64) / "sysbake"
        base.mkdir(parents=True)
        (base / "packages.xml").write_text("base")
        result = self.leptron("profiles", "reset", f"steam-{self.appid}", "--yes")
        # The profile's preserved base stays: the next launch pins it again.
        self.assertEqual((base / "packages.xml").read_text(), "base")
        self.assertIn("freed", result.stdout)
        self.assertEqual(os.listdir(self.managed / "baked"), [profiles.FINGERPRINT])
        self.assertFalse((self.managed / "internal").exists())
        self.assertFalse((self.managed / "external/Android").exists())
        self.assertEqual((self.managed / "external/Documents/note.txt").read_text(), "my note")
        self.assertTrue(apk.is_file())
        self.assertEqual((self.user / "shortcuts.vdf").read_bytes(), shortcuts)
        self.assertEqual(len(list(receipts.iterdir())), 1)  # the standalone profile's receipt stays
        self.assertTrue((self.standalone / "baked" / profiles.RECEIPT).is_file())
        found, _ = self.listing()
        self.assertEqual(found[f"steam-{self.appid}"]["status"], "ok")  # still recognised

    def test_launch_option_reset_is_leptrons_reset(self):
        """LEPTON_RESET_APP_DATA (android_profiles.launch_reset) deletes what
        leptron profiles reset deletes, except the APK cache the launch uses."""
        apk = self.world()
        twin = self.profile(self.compat / "3000000020", managed=True)
        for profile in (self.managed, twin):
            (profile / "lepton-apkm").mkdir()
            (profile / "lepton-apkm/base.apk").write_text("unpacked")
            (profile / "media0/Android/data").mkdir(parents=True)
            (profile / "media0/Pictures").mkdir()
            (profile / "media0/Pictures/old.png").write_text("old shared file")
        library = tree(self.root / PACKAGE), apk.read_bytes(), (self.user / "shortcuts.vdf").read_bytes()
        with self.assertRaisesRegex(profiles.Refused, "only when LEPTON_RESET_APP_DATA=true"):
            profiles.launch_reset(twin)
        self.leptron("profiles", "reset", f"steam-{self.appid}", "--yes")
        with patch.dict(os.environ, {"LEPTON_RESET_APP_DATA": "true"}):
            messages = profiles.launch_reset(twin)
        self.assertIn(f"Removed the receipt {self.root / PACKAGE / '.profiles'}", "\n".join(messages))
        self.assertEqual(tree(twin), sorted(tree(self.managed) + [("lepton-apkm", "dir", None),
                                                                ("lepton-apkm/base.apk", "file", b"unpacked")]))
        self.assertEqual(os.listdir(twin / "baked"), [profiles.FINGERPRINT])
        self.assertEqual((twin / "media0/Pictures/old.png").read_text(), "old shared file")
        self.assertFalse((twin / "media0/Android").exists())
        # Only the standalone profile's receipt is left; the library files,
        # the shortcut and the other profiles are untouched.
        receipts = [lib.read_json(path)["profile"] for path in (self.root / PACKAGE / ".profiles").iterdir()]
        self.assertEqual(receipts, [str(self.standalone.resolve())])
        def without_receipts(items):
            return [item for item in items if not item[0].startswith(".profiles/")]
        self.assertEqual(without_receipts(tree(self.root / PACKAGE)), without_receipts(library[0]))
        self.assertEqual(apk.read_bytes(), library[1])
        self.assertEqual((self.user / "shortcuts.vdf").read_bytes(), library[2])
        self.assertTrue((self.standalone / "baked/data_overlay").is_dir())
        self.assertTrue((self.legacy / "baked/data_overlay").is_dir())
        # Again with nothing left to delete: still a fresh profile.
        with patch.dict(os.environ, {"LEPTON_RESET_APP_DATA": "true"}):
            profiles.launch_reset(twin)
        self.assertEqual(os.listdir(twin / "baked"), [profiles.FINGERPRINT])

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

    def test_google_games_are_listed_reset_and_removed_with_their_record(self):
        """Add Google Game (GApps) keeps a game in its shortcut's compatdata with
        a record file. It is its own type; reset keeps the record (Google
        Sign-in lists the game by it), remove deletes it with the profile, and
        a deleted shortcut makes it an orphan like any other."""
        self.world()
        apk = self.home / "Downloads/Game.apk"
        apk.parent.mkdir(parents=True, exist_ok=True)
        apk.write_bytes(b"apk")
        appid = self.shortcut(self.user, self.steam_appid(apk, "Sign-in Game"), "Sign-in Game", apk)
        game = self.profile(self.compat / str(appid), package="com.example.signin")
        (game / profiles.GOOGLE_GAME).write_text(f"{apk}\nSign-in Game\n")
        found, _ = self.listing()
        profile = found[f"steam-{appid}"]
        self.assertEqual((profile["type"], profile["status"], profile["name"], profile["package"]),
                         ("google-game", "ok", "Sign-in Game", "com.example.signin"))
        self.assertEqual(profile["other_files"], [])
        self.leptron("profiles", "reset", f"steam-{appid}", "--yes")
        self.assertTrue((game / profiles.GOOGLE_GAME).is_file())
        self.assertEqual(os.listdir(game / "baked"), [profiles.FINGERPRINT])
        self.leptron("profiles", "remove", f"steam-{appid}", "--yes")
        self.assertFalse(game.exists())
        # Its shortcut deleted: an orphan, which clean removes; Google Play stays.
        game = self.profile(self.compat / str(appid), package="com.example.signin")
        (game / profiles.GOOGLE_GAME).write_text(f"{apk}\nSign-in Game\n")
        lepton_steam.remove_shortcuts(self.user / "shortcuts.vdf", {appid})
        self.assertEqual(self.listing()[0][f"steam-{appid}"]["status"], "orphaned")
        self.leptron("profiles", "clean", "--yes")
        self.assertFalse(game.exists())
        self.assertTrue(self.google.is_dir() and apk.is_file())

    def test_remove_keeps_unrelated_files_and_folders(self):
        self.world()
        (self.managed / "notes.txt").write_text("mine")
        (self.managed / "lepton-base" / ("a" * 64) / "sysbake").mkdir(parents=True)  # its own base goes with it
        self.leptron("profiles", "remove", f"steam-{self.appid}", "--yes")
        self.assertEqual(os.listdir(self.managed), ["notes.txt"])
        shaders = profiles.standalone_shaders() / PACKAGE
        shaders.mkdir(parents=True)
        self.leptron("profiles", "remove", f"standalone-{PACKAGE}", "--yes")
        self.assertFalse(self.standalone.exists())
        self.assertFalse(shaders.exists())
        self.assertEqual(list((self.root / PACKAGE / ".profiles").iterdir()), [])
        self.assertTrue(self.proton.joinpath("pfx/drive_c").is_dir())
        self.assertTrue(self.unrelated.joinpath("something").is_dir())

    def test_shared_google_play_needs_explicit_confirmation(self):
        self.world()
        key = f"steam-{lepton_steam.google_play_appid()}"
        result = self.leptron("profiles", "remove", key, "--yes", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("every game installed from Google Play", result.stderr)
        self.assertTrue((self.google / "baked").is_dir())
        self.leptron("profiles", "reset", key, "--shared", "--yes")
        self.assertEqual(os.listdir(self.google / "baked"), [profiles.FINGERPRINT])

    def test_running_and_mounted_profiles_are_refused(self):
        self.world()
        key = f"steam-{self.appid}"
        before = tree(self.managed)
        lib.atomic_json(self.containers, [{"Names": [f"lepton-steamlaunch-{self.appid}"], "State": "running",
                                           "Labels": {"STEAM_COMPAT_DATA_PATH": str(self.managed)}}])
        result = self.leptron("profiles", "remove", key, "--yes", check=False)
        self.assertIn("is running", result.stderr)
        self.assertEqual(self.listing()[0][key]["status"], "in-use")
        self.containers.unlink()
        ns = self.home / "ns-mountinfo"
        ns.write_text(f"9 1 0:5 / {self.managed}/baked/merged rw - overlay overlay rw\n")
        os.environ["PODMAN_FAKE_NS_MOUNTINFO"] = str(ns)
        self.assertIn("is mounted", self.leptron("profiles", "remove", key, "--yes", check=False).stderr)
        del os.environ["PODMAN_FAKE_NS_MOUNTINFO"]
        process = self.home / "proc/777"
        process.mkdir()
        (process / "environ").write_bytes(b"A=1\0STEAM_COMPAT_DATA_PATH=" + bytes(self.managed) + b"\0")
        self.assertIn("process 777", self.leptron("profiles", "remove", key, "--yes", check=False).stderr)
        (process / "environ").unlink()
        process.rmdir()
        os.environ["PODMAN_FAKE_BROKEN"] = "1"
        self.assertIn("Cannot tell whether", self.leptron("profiles", "remove", key, "--yes", check=False).stderr)
        del os.environ["PODMAN_FAKE_BROKEN"]
        self.assertEqual(tree(self.managed), before)
        # A stopped container of this profile is removed with it, by name only.
        lib.atomic_json(self.containers, [
            {"Names": [f"lepton-steamlaunch-{self.appid}"], "State": "exited",
             "Labels": {"STEAM_COMPAT_DATA_PATH": str(self.managed)}},
            {"Names": ["lepton-steamlaunch-9"], "State": "exited", "Labels": {"STEAM_COMPAT_DATA_PATH": "/x"}}])
        self.leptron("profiles", "remove", key, "--yes")
        removals = [call for call in self.podman_calls() if call[:1] == ["rm"]]
        self.assertEqual(removals, [["rm", f"lepton-steamlaunch-{self.appid}"]])
        self.assertFalse(any(call[:2] == ["system", "reset"] for call in self.podman_calls()))
        self.assertFalse(self.managed.exists())

    def test_a_linked_shader_cache_is_never_followed(self):
        """leptron run's shader cache (~/.cache/lepton-shadercache/PACKAGE) is
        deleted with its profile, but a link there is never resolved: its
        target is not Lepton's."""
        self.world()
        outside = self.home / "Projects"
        outside.mkdir()
        (outside / "thesis.tex").write_text("precious")
        shaders = profiles.standalone_shaders()
        shaders.mkdir(parents=True)
        (shaders / PACKAGE).symlink_to(outside)
        plan = json.loads(self.leptron("profiles", "remove", f"standalone-{PACKAGE}", "--dry-run", "--json").stdout)
        self.assertNotIn(str(outside), json.dumps(plan["actions"]))
        self.leptron("profiles", "remove", f"standalone-{PACKAGE}", "--yes")
        self.assertEqual((outside / "thesis.tex").read_text(), "precious")
        self.assertTrue((shaders / PACKAGE).is_symlink())
        self.assertFalse(self.standalone.exists())
        # A real shader cache folder is deleted with the profile.
        self.profile(self.standalone, managed=True)
        (shaders / PACKAGE).unlink()
        (shaders / PACKAGE / "cache").mkdir(parents=True)
        self.leptron("profiles", "remove", f"standalone-{PACKAGE}", "--yes")
        self.assertFalse((shaders / PACKAGE).exists())
        self.assertTrue(outside.is_dir())

    def test_symlinks_inside_a_profile_are_not_followed(self):
        self.world()
        outside = self.home / "outside"
        outside.mkdir()
        (outside / "precious").write_text("precious")
        (self.managed / "baked/link").symlink_to(outside)
        (self.managed / "internal" / PACKAGE / "link").symlink_to(outside)
        self.leptron("profiles", "remove", f"steam-{self.appid}", "--yes")
        self.assertEqual((outside / "precious").read_text(), "precious")
        self.assertFalse(self.managed.exists())

    def test_clean_removes_only_positive_orphans(self):
        self.world()
        result = self.leptron("profiles", "clean", "--dry-run")
        self.assertIn(str(self.legacy), result.stdout)
        self.assertNotIn(str(self.google), result.stdout)
        self.leptron("profiles", "clean", "--yes")
        self.assertFalse(self.legacy.exists())
        for kept in (self.managed, self.standalone, self.google, self.store, self.proton, self.unrelated):
            self.assertTrue(kept.is_dir(), kept)
        self.assertIn("Nothing to do", self.leptron("profiles", "clean", "--yes").stdout)

    def test_uninstalled_app_leaves_orphaned_standalone_profile(self):
        self.world()
        self.leptron("uninstall", PACKAGE, "--remove-shortcuts", "--yes")
        found, _ = self.listing()
        self.assertIsNone(found[f"standalone-{PACKAGE}"]["orphaned"])
        self.assertTrue(found[f"standalone-{PACKAGE}"]["retained"])
        self.assertIsNone(found[f"steam-{self.appid}"]["orphaned"])
        self.leptron("profiles", "clean", "--yes")
        self.assertTrue(self.standalone.exists())
        self.assertTrue(self.managed.exists())

    def test_unavailable_library_or_drive_is_no_evidence(self):
        self.world()
        sd_profile = self.profile(self.sd_steam / "steamapps/compatdata/3000000010", package="org.example.sd")
        self.leptron("uninstall", PACKAGE, "--remove-shortcuts", "--yes")
        away = self.home / "away"
        self.root.rename(away)
        self.root.mkdir()  # an empty mount point where the library was
        (self.sd_steam.parent).rename(self.home / "SDCard-away")
        found, data = self.listing()
        self.assertNotIn("steam-3000000010", found)
        self.assertIn("not available", " ".join(data["warnings"]))
        for key in (f"steam-{self.appid}", f"standalone-{PACKAGE}"):
            self.assertEqual(found[key]["status"], "library-unavailable", key)
        before = tree(self.home / "SDCard-away"), tree(self.managed), tree(self.standalone)
        self.leptron("profiles", "clean", "--yes")
        self.assertEqual((tree(self.home / "SDCard-away"), tree(self.managed), tree(self.standalone)), before)
        for command in (("library", "reset"), ("library", "remove")):
            result = self.leptron(*command, "--yes", check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("empty mount point", result.stderr)
        self.assertEqual(os.listdir(self.root), [])
        self.assertTrue((self.home / "SDCard-away/SteamLibrary/steamapps/compatdata" / sd_profile.name).is_dir())

    def test_interrupted_removal_is_found_and_finished(self):
        self.world()
        calls = []

        def interrupt(trash):
            calls.append(trash)
            raise KeyboardInterrupt

        env = patch.dict(os.environ, {})
        with env, patch.object(lepton_reset, "empty_trash", interrupt), self.assertRaises(KeyboardInterrupt):
            profiles.execute(lambda world: profiles.profile_plan(
                world, profiles.discover(world)[0], f"steam-{self.appid}", "remove"))
        self.assertTrue((self.managed / profiles.TRASH).is_dir())
        self.assertFalse((self.managed / "baked").exists())
        found, _ = self.listing()
        self.assertEqual(found[f"steam-{self.appid}"]["status"], "interrupted")
        self.leptron("profiles", "clean", "--yes")
        self.assertFalse(self.managed.exists())
        self.assertIn("Nothing to do", self.leptron("profiles", "clean", "--yes").stdout)

    def test_confirmed_plan_must_not_change(self):
        self.world()
        plan = json.loads(self.leptron("profiles", "clean", "--dry-run", "--json").stdout)
        self.profile(self.compat / "3000000011", package="org.example.another")  # appears meanwhile
        result = self.leptron("profiles", "clean", "--yes", "--expect", plan["digest"], check=False)
        self.assertIn("has changed since it was shown", result.stderr)
        self.assertTrue(self.legacy.exists())
        plan = json.loads(self.leptron("profiles", "clean", "--dry-run", "--json").stdout)
        done = json.loads(self.leptron("profiles", "clean", "--yes", "--json", "--expect", plan["digest"]).stdout)
        self.assertTrue(done["done"])
        self.assertFalse(self.legacy.exists())

    def test_a_starting_game_blocks_removal(self):
        self.world()
        import fcntl
        with open(self.home / "run/lepton.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with patch.object(host.time, "monotonic", side_effect=[0, 100]), \
                    self.assertRaisesRegex(profiles.Refused, "is starting"):
                profiles.execute(lambda world: profiles.clean_plan(world, *profiles.discover(world)))
        self.assertTrue(self.legacy.exists())


class UninstallTests(ProfileCase):
    def test_default_uninstall_is_unchanged(self):
        self.world()
        (self.user / "shortcuts.vdf").unlink()
        self.leptron("uninstall", PACKAGE, "--yes")
        self.assertFalse((self.root / PACKAGE).exists())
        self.assertTrue((self.managed / "baked").is_dir())
        self.assertTrue((self.standalone / "baked").is_dir())

    def test_purge_reclaims_everything_of_one_app(self):
        apk = self.world()
        (self.root / lib.STORAGE).mkdir()  # an earlier version's Container Storage: kept
        other = self.app("org.example.other", "Other")
        other_appid = self.shortcut(self.user, self.steam_appid(other, "Other"), "Other", other)
        self.shortcut(self.other_user, self.steam_appid(apk, PACKAGE), PACKAGE, apk)  # another account
        grid = self.steam / "userdata/123/config/grid"
        grid.mkdir()
        mine = [grid / f"{self.appid}p.png", grid / f"{self.appid}_hero.jpg", grid / f"{self.appid}.json"]
        theirs = [grid / f"{other_appid}p.png", grid / "1234560_hero.jpg"]
        for image in mine + theirs:
            image.write_text("image")
        legacy_same = self.profile(self.compat / "3000000012", package=PACKAGE)  # before the library: kept
        self.shortcut(self.user, 3000000012, "Old APK shortcut", self.home / "old.apk")
        (self.root / PACKAGE / lib.PREVIOUS).mkdir()
        (self.root / PACKAGE / lib.PREVIOUS / f"{PACKAGE}.apk").write_text("old")
        (self.root / PACKAGE / "obb" / f"main.1.{PACKAGE}.obb").write_text("obb")
        self.steam_running()
        self.assertIn("Exit Steam", self.leptron("uninstall", PACKAGE, "--purge", "--yes", check=False).stderr)
        self.steam_running(False)
        dry = self.leptron("uninstall", PACKAGE, "--purge", "--dry-run").stdout
        self.assertIn("Renamed in Steam", dry)
        self.leptron("uninstall", PACKAGE, "--purge", "--yes")
        self.assertFalse((self.root / PACKAGE).exists())
        self.assertFalse(self.managed.exists())
        self.assertFalse(self.standalone.exists())
        for image in mine:
            self.assertFalse(image.exists(), image)
        for image in theirs:
            self.assertTrue(image.exists(), image)
        remaining = {item["appid"]: item["name"] for item in lepton_steam.all_shortcuts(self.steam)[0]}
        self.assertEqual(remaining, {other_appid: "Other", 3000000012: "Old APK shortcut"})
        self.assertTrue((self.user / "shortcuts.vdf.leptron-backup").is_file())
        for kept in (legacy_same, self.google, self.store, self.proton, self.root / "org.example.other"):
            self.assertTrue(kept.is_dir(), kept)
        self.assertTrue((self.root / lib.STORAGE).is_dir())

    def test_remove_from_steam_keeps_the_app_and_its_profiles(self):
        apk = self.world()
        grid = self.steam / "userdata/123/config/grid"
        grid.mkdir()
        (grid / f"{self.appid}p.png").write_text("image")
        self.leptron("remove-from-steam", PACKAGE, "--yes")
        self.assertEqual(lepton_steam.all_shortcuts(self.steam)[0], [])
        self.assertTrue((grid / f"{self.appid}p.png").exists())  # only with --remove-artwork
        self.assertTrue(apk.is_file() and (self.managed / "baked").is_dir())
        found, _ = self.listing()
        self.assertEqual(found[f"steam-{self.appid}"]["app_data_state"], "retained")
        self.assertIsNone(found[f"steam-{self.appid}"]["orphaned"])
        status = json.loads(self.leptron("status", "--json").stdout)
        self.assertGreater(status["apps_size"], 0)
        self.assertEqual(status["storage_size"], profiles.disk_usage(self.root / lib.STORAGE)[0])

    def test_damaged_app_can_be_purged(self):
        self.world()
        (self.root / PACKAGE / "config.json").write_text("{damaged")
        (self.root / PACKAGE / "unknown.bin").write_text("not ours")
        self.leptron("uninstall", PACKAGE, "--purge", "--yes")
        self.assertEqual(os.listdir(self.root / PACKAGE), ["unknown.bin"])
        self.assertFalse(self.managed.exists())


class LibraryTests(ProfileCase):
    def test_reset_leaves_an_empty_usable_library(self):
        self.world()
        (self.root / lib.STORAGE).mkdir()  # an earlier version's Container Storage
        (self.root / lib.STORAGE / "my document").write_text("mine")
        (self.root / (".removed-" + "0" * 32)).mkdir()
        self.leptron("library", "reset", "--yes")
        self.assertEqual(sorted(os.listdir(self.root)), [lib.MARKER, lib.STORAGE])
        self.assertEqual((self.root / lib.STORAGE / "my document").read_text(), "mine")
        self.assertFalse(self.managed.exists())
        self.assertFalse(self.standalone.exists())
        self.assertEqual(lepton_steam.all_shortcuts(self.steam)[0], [])
        self.assertTrue(self.google.is_dir() and self.legacy.is_dir() and self.proton.is_dir())
        self.assertEqual(lib.library(), self.root)
        self.app()  # usable again

    def uninstalled_before(self, mode):
        """uninstall keeps profiles; a later library reset or remove must still
        take them, or they would be left behind for good: once the library is
        forgotten they count as "library not connected" and clean keeps them."""
        apk = self.world()
        self.leptron("uninstall", PACKAGE, "--remove-shortcuts", "--yes")
        self.assertTrue(self.managed.is_dir() and self.standalone.is_dir())
        plan = json.loads(self.leptron("library", mode, "--dry-run", "--json").stdout)
        deleted = {action["path"] for action in plan["actions"] if action["type"] == "delete"}
        self.assertTrue(any(path.startswith(str(self.managed) + "/") for path in deleted), deleted)
        self.leptron("library", mode, "--yes")
        self.assertFalse(self.managed.exists() or self.standalone.exists())
        for kept in (self.legacy, self.google, self.store, self.proton, self.unrelated):
            self.assertTrue(kept.is_dir(), kept)
        self.assertFalse(apk.exists())

    def test_reset_includes_profiles_of_apps_uninstalled_before(self):
        self.uninstalled_before("reset")

    def test_remove_includes_profiles_of_apps_uninstalled_before(self):
        self.uninstalled_before("remove")

    def test_reset_can_keep_shortcuts_for_reinstalling(self):
        apk = self.world()
        shortcuts = (self.user / "shortcuts.vdf").read_bytes()
        self.leptron("library", "reset", "--keep-shortcuts", "--yes")
        self.assertEqual((self.user / "shortcuts.vdf").read_bytes(), shortcuts)
        self.assertFalse(apk.exists() or self.managed.exists())
        self.assertEqual(self.app(name="Example Game"), apk)  # same place: the shortcut works again

    def test_sd_card_root_library_is_removed_without_touching_the_card(self):
        """An Android Library made at the top of an SD card by an earlier
        version: removing it deletes only what is the library's."""
        card = self.home / "mmcblk0p1"
        card.mkdir()
        self.mountinfo.write_text(MOUNTINFO + f"40 1 179:1 / {card} rw,relatime - ext4 /dev/mmcblk0p1 rw\n")
        (card / "steamapps/common/Game").mkdir(parents=True)
        (card / "steamapps/common/Game/data.pak").write_text("steam game")
        (card / "Music").mkdir()
        (card / "Music/song.mp3").write_text("song")
        (card / "lost+found").mkdir()
        (card / "org.example.notes").mkdir()  # named like a package, not an app
        (card / "org.example.notes/todo.txt").write_text("todo")
        # Made before the top-folder rule: the marker is written as an old version did.
        lib.forget()
        old_id = "f" * 32
        lib.atomic_json(card / lib.MARKER, {"schema_version": 1, "id": old_id})
        (card / lib.STORAGE).mkdir()
        (card / lib.STORAGE / "shared.txt").write_text("shared")
        lib.atomic_json(lib.settings_path(), {"schema_version": 1, "id": old_id, "path": str(card)})
        self.root, self.library_id = card, old_id
        self.receipt_library = False  # made by the earlier version too
        apk = self.world()
        before = {name: tree(card / name) for name in ("steamapps", "Music", "lost+found", "org.example.notes")}
        self.leptron("forget")  # what a user may well have done first
        dry = self.leptron("library", "remove", "--path", str(card), "--dry-run").stdout
        self.assertIn(str(self.managed), dry)
        self.assertIn(str(self.standalone), dry)
        self.assertIn("the top folder of a drive is never removed", dry)
        self.assertIn("not part of the Android Library", dry)
        self.leptron("library", "remove", "--path", str(card), "--yes")
        self.assertEqual(sorted(os.listdir(card)),
                         sorted(["steamapps", "Music", "lost+found", "org.example.notes", lib.STORAGE]))
        self.assertEqual({name: tree(card / name) for name in before}, before)
        self.assertEqual((card / lib.STORAGE / "shared.txt").read_text(), "shared")
        self.assertIsNone(lib.configured())
        self.assertFalse(apk.exists())
        self.assertFalse(self.managed.exists())
        self.assertTrue(self.legacy.exists() and self.proton.exists())
        # A new library can now be made in a folder of its own on the card.
        self.assertEqual(lib.initialize(card / "Android_Library"), card / "Android_Library")
        # Container Storage goes only when asked; the card's top folder stays.
        lib.forget()
        lib.atomic_json(card / lib.MARKER, {"schema_version": 1, "id": old_id})
        self.leptron("library", "remove", "--path", str(card), "--delete-container-storage", "--yes")
        self.assertNotIn(lib.STORAGE, os.listdir(card))
        self.assertTrue(card.is_dir())

    def test_library_remove_forgets_and_removes_its_folder(self):
        self.world()
        result = self.leptron("library", "remove", "--delete-container-storage", "--yes")
        self.assertFalse(self.root.exists(), (result.stdout, os.listdir(self.root) if self.root.exists() else None))
        self.assertIsNone(lib.configured())
        self.assertNotIn(self.library_id, lib.known_libraries())
        self.assertIn("No connected Android Library", self.leptron("library", "reset", "--path", str(self.root),
                                                                    "--yes", check=False).stderr)

    def test_dry_runs_change_nothing(self):
        self.world()
        (self.root / lib.STORAGE).mkdir()  # an earlier version's Container Storage
        (self.root / lib.STORAGE / "doc").write_text("doc")
        commands = [("profiles", "reset", f"steam-{self.appid}"), ("profiles", "remove", f"steam-{self.appid}"),
                    ("profiles", "clean"), ("uninstall", PACKAGE, "--purge"),
                    ("library", "reset", "--delete-container-storage"),
                    ("library", "remove", "--delete-container-storage")]
        before = tree(self.home)
        for command in commands:
            for extra in ((), ("--json",)):
                self.leptron(*command, "--dry-run", *extra, check=False)
        self.leptron("profiles", "list")
        after = tree(self.home)
        changed = [item for item in set(before) ^ set(after) if not item[0].startswith(("podman.log", "cache/"))]
        self.assertEqual(changed, [])

    def test_known_libraries_name_a_forgotten_library(self):
        self.world()
        self.leptron("forget")
        found, _ = self.listing()
        library = found[f"steam-{self.appid}"]["library"]
        self.assertEqual((library["id"], library["path"], library["configured"], library["available"]),
                         (self.library_id, str(self.root), False, True))
        self.leptron("library", "reset", "--path", str(self.root), "--yes")
        self.assertFalse(self.managed.exists())


class LibraryProfileTests(ProfileCase):
    """leptron run's profiles in the library (ROOT/compatdata/PACKAGE, since
    v0.4.0-beta.1), beside those in the old default location."""

    def in_library(self, root=None, package=PACKAGE, library_id=None):
        root = root or self.root
        receipt_library = self.receipt_library
        if library_id is not None:
            self.receipt_library = False
        profile = self.profile(root / lib.PROFILES / package, package=package, managed=True)
        self.receipt_library = receipt_library
        if library_id is not None:
            receipt = lib.read_json(profile / "baked" / profiles.RECEIPT)
            receipt["library"] = {"id": library_id, "path": str(root)}
            lib.atomic_json(profile / "baked" / profiles.RECEIPT, receipt)
        return profile

    def second_library(self):
        """Another library, used before (known), on an SD card."""
        lib.forget()
        (self.home / "SD Card").mkdir()
        card = lib.initialize(self.home / "SD Card/Android_Library")
        card_id = lib.marker_id(card)
        lib.forget()
        lib.initialize(self.root)
        return card, card_id

    def test_library_profiles_are_found_with_unambiguous_ids(self):
        self.world()  # also a leptron run profile in the old location
        mine = self.in_library()
        card, card_id = self.second_library()
        theirs = self.in_library(card, library_id=card_id)
        found, _ = self.listing()
        standalone = {key: item for key, item in found.items() if item["location"] == "standalone"}
        self.assertEqual({item["path"] for item in standalone.values()},
                         {str(mine), str(theirs), str(self.standalone.resolve())})
        self.assertEqual(len(standalone), 3)  # same package three times: three distinct IDs
        self.assertTrue(all(key.startswith(f"standalone-{PACKAGE}-") for key in standalone))
        by_path = {item["path"]: item for item in standalone.values()}
        self.assertEqual(by_path[str(mine)]["library"]["id"], self.library_id)
        self.assertEqual(by_path[str(theirs)]["library"]["id"], card_id)
        self.assertEqual({item["type"] for item in standalone.values()}, {"library"})
        self.assertEqual(by_path[str(mine)]["launch"], "standalone")
        # The size reported for the library's profiles counts them once.
        status = json.loads(self.leptron("status", "--json").stdout)
        self.assertEqual(status["profiles_size"], profiles.disk_usage(self.root / lib.PROFILES)[0])
        self.assertEqual(status["apps_size"], sum(profiles.disk_usage(d)[0] for d in lib.app_entries(self.root)))
        # Removing one of them touches nothing else; the shared shader cache stays.
        shaders = profiles.standalone_shaders() / PACKAGE
        (shaders / "cache").mkdir(parents=True)
        key = next(k for k, item in standalone.items() if item["path"] == str(theirs))
        self.leptron("profiles", "remove", key, "--yes")
        self.assertFalse(theirs.exists())
        self.assertTrue(mine.is_dir() and self.standalone.is_dir() and shaders.is_dir())
        self.assertTrue((card / lib.PROFILES).is_dir())  # the folder itself is never removed this way

    def test_profiles_outlive_their_app_and_are_cleaned_as_orphans(self):
        self.world()
        mine = self.in_library()
        (mine / "notes.txt").write_text("mine")
        self.leptron("uninstall", PACKAGE, "--remove-shortcuts", "--yes")  # keeps profiles
        self.assertTrue(mine.is_dir())
        found, _ = self.listing()
        profile = next(item for item in found.values() if item["path"] == str(mine))
        self.assertIsNone(profile["orphaned"])
        self.assertTrue(profile["retained"])
        self.leptron("profiles", "clean", "--yes")
        self.assertTrue((mine/"baked").is_dir())
        self.assertTrue((mine/"notes.txt").is_file())  # only Lepton's folders went
        self.assertTrue((self.root / lib.PROFILES).is_dir())

    def test_purge_reset_and_remove_take_library_profiles_but_not_others(self):
        self.world()
        mine = self.in_library()
        compat = self.root / lib.PROFILES
        unknown = compat / "org.example.unknown"
        (unknown / "internal/org.example.unknown").mkdir(parents=True)  # ambiguous: no baked/
        (compat / "readme.txt").write_text("not Lepton's")
        outside = self.home / "outside"
        outside.mkdir()
        (outside / "precious").write_text("precious")
        (compat / "com.example.link").symlink_to(outside)
        self.leptron("uninstall", PACKAGE, "--purge", "--yes")
        self.assertFalse(mine.exists())
        self.assertTrue(unknown.is_dir() and (compat / "readme.txt").is_file())
        mine = self.in_library(package="org.example.second")
        plan = json.loads(self.leptron("library", "remove", "--dry-run", "--json").stdout)
        deleted = [action["path"] for action in plan["actions"] if action["type"] == "delete"]
        self.assertNotIn(str(compat), deleted)  # never the whole folder
        self.assertTrue(all(not path.startswith(str(unknown)) for path in deleted))
        self.leptron("library", "remove", "--yes")
        self.assertFalse(mine.exists())
        self.assertEqual(sorted(os.listdir(compat)), ["com.example.link", "org.example.unknown", "readme.txt"])
        self.assertEqual((outside / "precious").read_text(), "precious")
        # An empty compatdata is removed with the library.
        lib.initialize(self.root, allow_existing_files=True)
        for name in ("com.example.link", "readme.txt"):
            (compat / name).unlink()
        profiles.remove_tree(unknown)
        self.in_library(package="org.example.third", library_id=lib.marker_id(self.root))  # the new library
        self.leptron("library", "remove", "--yes")
        self.assertFalse(compat.exists())

    def test_a_disconnected_card_hides_its_profiles_and_changes_nothing(self):
        self.world()
        card, card_id = self.second_library()
        theirs = self.in_library(card, library_id=card_id)
        before = tree(card)
        card.parent.rename(self.home / "card-away")
        found, _ = self.listing()
        self.assertFalse(any(item["path"].startswith(str(card)) for item in found.values()))
        self.leptron("profiles", "clean", "--yes")
        self.assertEqual(tree(self.home / "card-away/Android_Library"), before)
        (self.home / "card-away").rename(card.parent)
        self.assertTrue(any(item["path"] == str(theirs) for item in self.listing()[0].values()))

    def test_a_linked_compatdata_folder_is_not_followed(self):
        self.world()
        outside = self.home / "outside"
        self.profile(outside / PACKAGE)  # no library receipt names it
        (self.root / lib.PROFILES).symlink_to(outside)
        found, _ = self.listing()
        self.assertFalse(any(item["path"].startswith(str(outside)) for item in found.values()))
        self.leptron("profiles", "clean", "--yes")
        self.leptron("library", "reset", "--yes")
        self.assertTrue((outside / PACKAGE / "baked").is_dir())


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
        for name in ("lepton-install-bundle", "lepton-manage-installs", "lepton-release-manager", "lepton-play",
                     "android-library-runtime", "lepton-add-game", "lepton-add-game-gui"):
            text = (TOOLS / name).read_text()
            for command in ("profiles clean", "profiles remove", "profiles reset", "library reset",
                            "library remove", "--purge"):
                self.assertNotIn(command, text, name)


if __name__ == "__main__":
    unittest.main()
