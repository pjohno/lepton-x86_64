#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""leptron migrate, backups, restore and recovery (Phase 5), on the
profile-management fixture with two fixture tools. Android's validation boot
is replaced by a stand-in (it runs lepton-play in apply mode for real); what
the stand-in sees of the profile is checked. No Android starts.

These are host simulations. A real transition between two Android images
is a separate runtime test."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "compat_tool/tools"
sys.path.insert(0, str(TOOLS))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


imports = load("profile_import_tests", REPO / "tests/test-profile-import.py")
management = imports.management
runtime_tests = imports.runtime_tests
import android_library as lib  # noqa: E402
import lepton_migrate as migrate  # noqa: E402
import lepton_runtime as runtime  # noqa: E402

PACKAGE = management.PACKAGE
NEW_PROPS = ("ro.build.version.sdk=34\nro.build.version.security_patch=2024-09-05\nro.build.type=user\n"
             "ro.dalvik.vm.native.bridge=0\n"
             "ro.system.build.fingerprint=Linux-PC/aosp/lepton:14/AP2A/eng.lepton.2:user/test-keys\n")


class MigrateCase(imports.ImportCase):
    def setUp(self):
        super().setUp()
        self.new = self.make("tool_b", NEW_PROPS, base="base-2")
        # The library's profile, pinned to tool_a, as a launch leaves it.
        self.legacy_profile(self.target)
        media = self.target / "baked/data_overlay/media"
        media.chmod(0o750)
        (media / "0").unlink()
        os.symlink("/lepton/profile-external", media / "0")
        media.chmod(0o550)
        runtime.launch_check(self.target, self.tool / "compat_tool", PACKAGE, log=lambda _: None)  # adopts
        self.before = management.tree(self.target)
        self.boots = []

    def make(self, name, props, image="image-2", base="base-1"):
        compat = runtime_tests.make_tool(Path(os.environ["XDG_DATA_HOME"]), image=image, base=base, name=name)
        (compat / "images/rootfs/system/build.prop").write_text(props)
        return compat.parent

    def boot(self, ok=True):
        def stand_in(result, token, log):
            # Only this boot may use the migrating profile. (The launcher passes
            # the library, where the profile's base is stored.)
            others = runtime.launch_check(self.target, self.new / "compat_tool", PACKAGE, library_root=self.root,
                                          log=lambda _: None)
            with mock.patch.dict(os.environ, {migrate.TOKEN_VARIABLE: token}):
                own = runtime.launch_check(self.target, self.new / "compat_tool", PACKAGE, library_root=self.root,
                                           log=lambda _: None)
            self.boots.append((others, own, result["apk"]))
            return ok, "stand-in"
        return stand_in

    def plan(self, key="tool_b"):
        return migrate.plan(self.root, PACKAGE, key)


class MigrateTests(MigrateCase):
    def test_migration_moves_the_pin_keeps_the_base_and_a_backup(self):
        result = self.plan()
        self.assertIn("keeping its Android base", migrate.summary(result))
        backup = migrate.carry_out(self.root, result, log=lambda _: None, boot=self.boot())
        [(others, own, apk)] = self.boots
        self.assertEqual((others["status"], others["reason"]), ("refused", "state"))
        self.assertEqual(own["status"], "ok", own)
        self.assertTrue(Path(apk).is_file())
        new_ident = runtime.identity(self.new / "compat_tool")
        data = runtime.read_profile(self.target)
        self.assertEqual((data["state"], data["operation"], data["history"][-1]["event"]), ("ready", None, "migrated"))
        self.assertEqual(data["runtime"]["image_id"], new_ident["image_id"])
        self.assertEqual(data["runtime"]["base_id"], self.ident["base_id"], "the profile keeps its own base")
        self.assertEqual((self.target / "baked/lepton-runtime-fingerprint").read_text().strip(),
                         data["runtime"]["legacy_fingerprint"])
        # The new tool runs it on the stored base; the old one no longer does.
        check = runtime.launch_check(self.target, self.new / "compat_tool", PACKAGE, library_root=self.root,
                                     log=lambda _: None)
        self.assertEqual(check["status"], "ok", check)
        self.assertTrue(check["base"].startswith(str(self.root / ".lepton/bases" / self.ident["base_id"])))
        self.assertEqual(runtime.launch_check(self.target, self.tool / "compat_tool", PACKAGE,
                                              log=lambda _: None)["reason"], "image")
        # The backup is the profile as it was.
        self.assertEqual([p for p in management.tree(backup) if p[0] != "backup.json"], self.before)
        record = json.loads((backup / "backup.json").read_text())
        self.assertEqual((record["reason"], record["runtime"]["image_id"]), ("before migration",
                                                                             self.ident["image_id"]))
        self.assertEqual([item["id"] for item in migrate.backups(self.root)], [f"{PACKAGE}/{backup.name}"])

    def test_failed_boot_puts_the_profile_back(self):
        with self.assertRaisesRegex(migrate.Refused, "put back as it was"):
            migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot(ok=False))
        self.assertEqual(management.tree(self.target), self.before)
        self.assertEqual(migrate.backups(self.root), [])
        self.assertEqual(sorted(p.name for p in self.target.parent.iterdir()), [PACKAGE])

    def test_interrupted_boot_puts_the_profile_back(self):
        def interrupted(result, token, log):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=interrupted)
        self.assertEqual(management.tree(self.target), self.before)

    def test_killed_migration_is_refused_by_launches_and_recovered(self):
        code = ("import os,sys; sys.path.insert(0, sys.argv[1]); import lepton_migrate as m; "
                "from pathlib import Path; root=Path(sys.argv[2]); "
                "r=m.plan(root, sys.argv[3], 'tool_b'); "
                "m.carry_out(root, r, log=lambda _: None, boot=lambda *a: os._exit(9))")
        killed = subprocess.run([sys.executable, "-c", code, str(TOOLS), str(self.root), PACKAGE])
        self.assertEqual(killed.returncode, 9)
        data = runtime.read_profile(self.target)
        self.assertEqual(data["state"], "migrating")
        for tool in (self.tool, self.new):
            check = runtime.launch_check(self.target, tool / "compat_tool", PACKAGE, log=lambda _: None)
            self.assertEqual(check["reason"], "state")
            self.assertIn("leptron profiles recover", check["message"])
        message = migrate.recover(self.root, PACKAGE, log=lambda _: None)
        self.assertIn("undone", message)
        self.assertEqual(management.tree(self.target), self.before)
        self.assertEqual(migrate.recover(self.root, PACKAGE), f"{PACKAGE}: nothing to recover.")

    def test_restore_brings_a_backup_back_and_keeps_the_current_profile(self):
        backup = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        (self.target / "external/Documents/note.txt").write_text("played on the new image")
        current = migrate.restore(self.root, f"{PACKAGE}/{backup.name}", log=lambda _: None)
        data = runtime.read_profile(self.target)
        self.assertEqual((data["runtime"]["image_id"], data["state"], data["history"][-1]["event"]),
                         (self.ident["image_id"], "ready", "restored"))
        self.assertEqual((self.target / "external/Documents/note.txt").read_text(), "my note")
        self.assertFalse((self.target / "backup.json").exists())
        self.assertEqual((current / "external/Documents/note.txt").read_text(), "played on the new image")
        self.assertEqual(json.loads((current / "backup.json").read_text())["reason"], "replaced by restore")
        self.assertEqual([item["path"] for item in migrate.backups(self.root)], [str(current)])
        migrate.discard(self.root, f"{PACKAGE}/{current.name}")
        self.assertEqual(migrate.backups(self.root), [])

    def test_legacy_profile_is_adopted_and_its_backup_stays_legacy(self):
        (self.target / "baked/profile.json").unlink()
        self.before = management.tree(self.target)
        backup = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        self.assertFalse((backup / "baked/profile.json").exists())
        data = runtime.read_profile(self.target)
        self.assertEqual([event["event"] for event in data["history"]][-2:], ["migrating", "migrated"])


class EligibilityTests(MigrateCase):
    def refused(self, key, reason):
        before = management.tree(self.target)
        with self.assertRaisesRegex(migrate.Refused, reason):
            self.plan(key)
        self.assertEqual(management.tree(self.target), before)

    def test_rules(self):
        self.refused("tool_a", "already uses this Android image")
        self.make("same_fp", runtime_tests.PROPS, image="image-3")
        self.refused("same_fp", "same Android build fingerprint")
        self.make("older", NEW_PROPS.replace("sdk=34", "sdk=33"), image="image-4")
        self.refused("older", "older Android")
        self.make("patch", NEW_PROPS.replace("2024-09-05", "2024-01-05"), image="image-5")
        self.refused("patch", "older security patch")
        self.make("signed", NEW_PROPS.replace("test-keys", "release-keys"), image="image-6")
        self.refused("signed", "signed differently")
        # GApps either way is refused by its rule (checked on the manifests).
        source = runtime.read_profile(self.target)["runtime"]
        destination = runtime.runtime_pin(runtime.identity(self.new / "compat_tool"))
        for old, new in ((False, True), (True, False)):
            reasons = migrate.eligibility(dict(source, gapps=old), dict(destination, gapps=new))
            self.assertEqual(len(reasons), 1, reasons)
            self.assertIn("Google services", reasons[0])
        self.assertEqual(migrate.eligibility(source, destination), [])
        # ARM64 translators: native to Leptronator is the v0.4.x upgrade; the others are refused.
        self.assertEqual((source["translator"], destination["translator"]), ("none", "none"))
        self.assertEqual(migrate.eligibility(dict(source, translator="none"),
                                             dict(destination, translator="leptronator")), [])
        for old, new, reason in (("leptronator", "none", "no ARM64 translator"), ("ndk", "leptronator", "not yet proven"),
                                 (None, "none", "unknown")):
            reasons = migrate.eligibility(dict(source, translator=old), dict(destination, translator=new))
            self.assertEqual(len(reasons), 1, reasons)
            self.assertIn(reason, reasons[0])
        # Lepton build stamps: never back to an older build; other forms are not compared.
        stamp = "Linux-PC/aosp_lepton_x86_64/lepton_x86_64:14/AP2A/eng.lepton.%s:user/test-keys"
        older, newer = stamp % "20261203.195102", stamp % "20261210.225933"
        self.assertEqual(migrate.eligibility(dict(source, android_fingerprint=older),
                                             dict(destination, android_fingerprint=newer)), [])
        reasons = migrate.eligibility(dict(source, android_fingerprint=newer),
                                      dict(destination, android_fingerprint=older))
        self.assertEqual(len(reasons), 1, reasons)
        self.assertIn("older build", reasons[0])
        self.assertIsNone(migrate.build_stamp("Linux-PC/aosp/lepton:14/AP2A/eng.lepton.2:user/test-keys"))
        self.refused("missing_tool", "No installed Lepton tool")

    def test_running_profile_space_and_missing_base_are_refused(self):
        with mock.patch.object(runtime, "containers_using", return_value=["lepton-steamlaunch-1"]):
            self.refused("tool_b", "stop the game first")
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=1024)):
            self.refused("tool_b", "not enough free space")
        os.rename(self.tool, self.home / "moved-away")  # no longer installed
        self.refused("tool_b", "neither stored nor in an installed tool")

    def test_interrupted_state_and_missing_library_profile(self):
        data = runtime.read_profile(self.target)
        runtime.write_profile(self.target, dict(data, state="restoring"))
        self.refused("tool_b", "leptron profiles recover")
        runtime.write_profile(self.target, dict(data, state="ready"))
        os.rename(self.target, self.target.with_name("elsewhere"))
        self.refused("tool_b", "must be imported first")

    def test_command_line(self):
        listing = self.leptron("migrate", PACKAGE, "--list")
        self.assertIn("tool_b: eligible", listing.stdout)
        self.assertIn("tool_a: the profile already uses this Android image", listing.stdout)
        dry = self.leptron("migrate", PACKAGE, "--runtime", "tool_b", "--dry-run")
        self.assertIn("Migrate org.example.game", dry.stdout)
        self.assertEqual(management.tree(self.target), self.before)
        refused = self.leptron("migrate", PACKAGE, "--runtime", "tool_a", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("nothing to migrate", refused.stderr)
        self.assertIn("No backups.", self.leptron("profiles", "backups").stdout)
        self.assertIn("nothing to recover", self.leptron("profiles", "recover", PACKAGE).stdout)
        # A profile in use is refused with a message, not a traceback.
        data = runtime.read_profile(self.target)
        runtime.write_profile(self.target, dict(data, state="migrating",
                                                operation=dict(kind="migrate", token="t", pid=2 ** 22 + 1)))
        with runtime.profile_lock(self.target):
            busy = self.leptron("profiles", "recover", PACKAGE, check=False)
        self.assertEqual(busy.returncode, 1, busy.stdout + busy.stderr)
        self.assertIn("leptron:", busy.stderr)
        self.assertIn("in use", busy.stderr)
        self.assertNotIn("Traceback", busy.stderr)


if __name__ == "__main__":
    unittest.main()
