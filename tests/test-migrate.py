#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""leptron migrate, backups, restore and recovery (Phase 5), on the
profile-management fixture with two fixture tools. Android's validation boot
is replaced by a stand-in (it runs lepton-play in apply mode for real); what
the stand-in sees of the profile is checked. No Android starts.

These are host simulations. A real transition between two Android images
is a separate runtime test."""
import contextlib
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
sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))  # android_library: the test Library writer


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
        self.v050_launcher(self.tool / "compat_tool")
        self.new = self.make("tool_b", NEW_PROPS, base="base-2")
        # The library's profile, pinned to tool_a, as a launch leaves it.
        self.legacy_profile(self.target, library=True)
        media = self.target / "baked/data_overlay/media"
        media.chmod(0o750)
        (media / "0").unlink()
        os.symlink("/lepton/profile-external", media / "0")
        media.chmod(0o550)
        self.before = management.tree(self.target)
        self.boots = []

    def make(self, name, props, image="image-2", base="base-1", launcher=True):
        compat = runtime_tests.make_tool(Path(os.environ["XDG_DATA_HOME"]), image=image, base=base, name=name)
        (compat / "images/rootfs/system/build.prop").write_text(props)
        if launcher:
            self.v050_launcher(compat)
        return compat.parent

    @staticmethod
    def v050_launcher(compat):
        """Mark a fixture tool's launcher as one that honours runtime pins (v0.5.0)."""
        (compat / "tools").mkdir(exist_ok=True)
        (compat / "tools/lepton_runtime.py").write_text("# fixture: a launcher with runtime pins\n")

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

    def test_backup_hard_links_the_installed_code(self):
        # #79: the installed app takes no space twice; the rest is a real copy.
        code = self.target / "baked/data_overlay/app/~~abc==/org.example.game-def=="
        code.mkdir(parents=True)
        (code / "base.apk").write_bytes(b"apk" * 4096)
        (self.target / "lepton-apkm/0123").mkdir(parents=True)
        (self.target / "lepton-apkm/0123/base.apk").write_bytes(b"apk" * 4096)
        before = management.tree(self.target)
        result = self.plan()
        self.assertGreater(result["linked_size"], 0)
        self.assertLess(result["linked_size"], result["size"])
        self.assertIn("is shared with the profile, not copied", migrate.summary(result))
        backup = migrate.carry_out(self.root, result, log=lambda _: None, boot=self.boot())
        self.assertEqual([p for p in management.tree(backup) if p[0] != "backup.json"], before)
        linked = backup / "baked/data_overlay/app/~~abc==/org.example.game-def==/base.apk"
        self.assertEqual(os.stat(linked).st_ino, os.stat(code / "base.apk").st_ino)
        self.assertEqual(os.stat(backup / "lepton-apkm/0123/base.apk").st_ino,
                         os.stat(self.target / "lepton-apkm/0123/base.apk").st_ino)
        record = json.loads((backup / "backup.json").read_text())
        self.assertEqual(record["linked"], ["baked/data_overlay/app", "lepton-apkm"])
        # Deleting the backup frees only what it holds alone.
        [item] = migrate.backups(self.root, sizes=True)
        self.assertLess(item["own_bytes"], migrate.host.disk_usage(backup)[0] - 2 * 4096)
        # Android replaces the code on an update; the backup keeps the old version.
        for path in (code / "base.apk", code):
            path.unlink() if path.is_file() else path.rmdir()
        self.assertEqual(linked.read_bytes(), b"apk" * 4096)
        self.assertEqual(os.stat(linked).st_nlink, 1)
        [item] = migrate.backups(self.root, sizes=True)
        self.assertGreaterEqual(item["own_bytes"], 3 * 4096, "the backup now holds the old code alone")
        # Restoring it brings the old code back.
        migrate.restore(self.root, item["id"], log=lambda _: None)
        self.assertEqual((code / "base.apk").read_bytes(), b"apk" * 4096)

    def test_a_profile_without_installed_code_still_gets_a_full_copy(self):
        result = self.plan()
        self.assertEqual(result["linked_size"], 0)
        self.assertIn("backup: a full copy", migrate.summary(result))
        backup = migrate.carry_out(self.root, result, log=lambda _: None, boot=self.boot())
        self.assertEqual(json.loads((backup / "backup.json").read_text())["linked"], [])

    def test_downloads_are_hard_linked_only_when_chosen(self):
        files = self.target / "external/Android/data" / PACKAGE / "files"
        files.mkdir(parents=True, exist_ok=True)
        (files / "assets.pak").write_bytes(b"pak" * 8192)
        plain = migrate.plan(self.root, PACKAGE, str(self.new))
        self.assertGreater(plain["downloads_size"], 0)
        self.assertFalse(plain["link_downloads"])
        self.assertNotIn("Android/data", migrate.summary(plain))
        chosen = migrate.plan(self.root, PACKAGE, str(self.new), link_downloads=True)
        self.assertGreaterEqual(chosen["linked_size"], plain["linked_size"] + chosen["downloads_size"])
        self.assertNotEqual(migrate.plan_digest(plain), migrate.plan_digest(chosen), "the choice is confirmed")
        self.assertIn("the backup cannot bring back saves kept there", migrate.summary(chosen))
        backup = migrate.carry_out(self.root, chosen, log=lambda _: None, boot=self.boot())
        copied = backup / "external/Android/data" / PACKAGE / "files/assets.pak"
        self.assertEqual(os.stat(copied).st_ino, os.stat(files / "assets.pak").st_ino)
        self.assertIn(f"external/Android/data/{PACKAGE}", json.loads((backup / "backup.json").read_text())["linked"])

    def test_downloads_are_copied_by_default(self):
        files = self.target / "external/Android/data" / PACKAGE / "files"
        files.mkdir(parents=True, exist_ok=True)
        (files / "save.dat").write_bytes(b"save")
        backup = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        copied = backup / "external/Android/data" / PACKAGE / "files/save.dat"
        self.assertNotEqual(os.stat(copied).st_ino, os.stat(files / "save.dat").st_ino)
        (files / "save.dat").write_bytes(b"changed")
        self.assertEqual(copied.read_bytes(), b"save")

    def later(self, days):
        import datetime
        return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=days)

    def test_migration_backup_is_deleted_after_five_sessions_and_fourteen_days(self):
        backup = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        record = lambda: json.loads((backup / "backup.json").read_text())  # noqa: E731
        for count in range(1, 6):
            self.assertEqual(migrate.session_ended(self.root, self.target, log=lambda _: None,
                                                   moment=self.later(3)), [])
            self.assertEqual(record()["sessions"], count)
        # Five sessions, but only 3 days: kept. A session after 14 days deletes it.
        self.assertTrue(backup.is_dir())
        messages = []
        self.assertEqual(migrate.session_ended(self.root, self.target, log=messages.append,
                                               moment=self.later(14)), [str(backup)])
        self.assertFalse(os.path.lexists(backup))
        self.assertIn("6 normal sessions and 14 days", messages[0])
        self.assertEqual(migrate.backups(self.root), [])

    def test_fourteen_days_alone_do_not_delete_a_migration_backup(self):
        backup = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        for _ in range(4):
            migrate.session_ended(self.root, self.target, log=lambda _: None, moment=self.later(30))
        self.assertTrue(backup.is_dir())
        self.assertEqual(json.loads((backup / "backup.json").read_text())["sessions"], 4)

    def test_only_migration_backups_are_deleted_automatically(self):
        manual = migrate.lepton_import.backup_folder(self.root, PACKAGE)
        migrate.make_backup(self.target, manual, {"reason": "manual backup"})
        for _ in range(6):
            self.assertEqual(migrate.session_ended(self.root, self.target, log=lambda _: None,
                                                   moment=self.later(30)), [])
        self.assertTrue(manual.is_dir())
        self.assertNotIn("sessions", json.loads((manual / "backup.json").read_text()))

    def test_a_backup_in_use_is_kept_for_a_later_session(self):
        backup = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        record = backup / "backup.json"
        record.write_text(json.dumps(dict(json.loads(record.read_text()), sessions=9)))
        messages = []
        with runtime.profile_lock(backup):
            self.assertEqual(migrate.session_ended(self.root, self.target, log=messages.append,
                                                   moment=self.later(30)), [])
        self.assertTrue(backup.is_dir())
        self.assertIn("Kept migration backup", messages[0])
        self.assertEqual(migrate.session_ended(self.root, self.target, log=lambda _: None,
                                               moment=self.later(30)), [str(backup)])

    def test_an_interrupted_deletion_is_hidden_and_finished_later(self):
        backup = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        with mock.patch.object(migrate.lepton_import, "remove_in_namespace", side_effect=ValueError("killed")):
            with self.assertRaises(ValueError):
                migrate.delete_backup(backup)
        leftover = backup.with_name(f".{backup.name}.deleting")
        self.assertTrue(leftover.is_dir())
        self.assertEqual(migrate.backups(self.root), [], "a half-deleted backup is never listed")
        migrate.session_ended(self.root, self.target, log=lambda _: None)
        self.assertFalse(os.path.lexists(leftover))

    def test_a_restore_starts_the_count_again(self):
        backup = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        for _ in range(3):
            migrate.session_ended(self.root, self.target, log=lambda _: None)
        manual = migrate.lepton_import.backup_folder(self.root, PACKAGE)
        migrate.make_backup(self.target, manual, {"reason": "manual backup",
                                                  "runtime": runtime.read_profile(self.target)["runtime"]})
        migrate.restore(self.root, f"{PACKAGE}/{manual.name}", log=lambda _: None)
        self.assertEqual(json.loads((backup / "backup.json").read_text())["sessions"], 0)

    def allow_round_trip(self):
        # Match tool_a's patch level so returning to it is a supported move.
        (self.new / "compat_tool/images/rootfs/system/build.prop").write_text(
            NEW_PROPS.replace("2024-09-05", "2024-08-05"))

    def test_only_successful_migrations_rotate_the_previous_backup(self):
        self.allow_round_trip()
        def move(tool, ok=True):
            return migrate.carry_out(self.root, self.plan(tool), log=lambda _: None,
                                     boot=lambda *args: (ok, "fixture"), accept_unverified=True)

        first = move("tool_b")
        plan = self.plan("tool_a")
        self.assertIn(first.name, migrate.summary(plan))
        self.assertNotEqual(migrate.plan_digest(plan), migrate.plan_digest(dict(plan, previous_backups=[])))
        with self.assertRaisesRegex(migrate.Refused, "put back as it was"):
            move("tool_a", False)
        self.assertTrue(first.is_dir())
        second = move("tool_a")
        self.assertFalse(first.exists())
        third = move("tool_b")
        self.assertFalse(second.exists())
        self.assertEqual([row["path"] for row in migrate.backups(self.root)], [str(third)])

    def test_existing_manual_import_and_restore_backups_are_not_rotated(self):
        self.allow_round_trip()
        first = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        record = json.loads((first / "backup.json").read_text())
        record.pop("retention")
        runtime.atomic_json(first / "backup.json", record)
        for reason in ("manual backup", "replaced by import", "replaced by restore"):
            other = first.parent / reason
            other.mkdir()
            runtime.atomic_json(other / "backup.json", dict(record, reason=reason))
        previous = migrate.backups(self.root)
        migrate.carry_out(self.root, self.plan("tool_a"), log=lambda _: None,
                          boot=lambda *args: (True, "fixture"), accept_unverified=True)
        self.assertEqual(len(migrate.backups(self.root)), 5)
        self.assertTrue(all(Path(item["path"]).is_dir() for item in previous))

    def test_changed_backup_is_kept_after_confirmation(self):
        self.allow_round_trip()
        first = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        plan = self.plan("tool_a")
        self.assertEqual(len(plan["previous_backups"]), 1)
        record = first / "backup.json"
        runtime.atomic_json(record, dict(json.loads(record.read_text()), reason="manual backup"))
        self.assertNotEqual(migrate.plan_digest(plan), migrate.plan_digest(self.plan("tool_a")))
        second = migrate.carry_out(self.root, plan, log=lambda _: None,
                                   boot=lambda *args: (True, "fixture"), accept_unverified=True)
        self.assertTrue(first.is_dir())
        self.assertTrue(second.is_dir())

    def test_busy_backup_is_kept_and_retired_on_next_success(self):
        self.allow_round_trip()
        first = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        with runtime.profile_lock(first):
            second = migrate.carry_out(self.root, self.plan("tool_a"), log=lambda _: None,
                                       boot=lambda *args: (True, "fixture"), accept_unverified=True)
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())
        last = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        self.assertEqual([row["path"] for row in migrate.backups(self.root)], [str(last)])

    def test_the_original_tool_can_go_after_a_migration(self):
        migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        self.assertEqual(runtime.read_profile(self.target)["base"]["store"], "library")
        gone = runtime.dependents([self.tool], [dict(path=str(self.target), package=PACKAGE,
                                                     library_root=str(self.root))])
        self.assertEqual([item["status"] for item in gone], ["kept"], gone)
        runtime.remove_tree(self.tool)
        check = runtime.launch_check(self.target, self.new / "compat_tool", PACKAGE, library_root=self.root,
                                     managed=True, log=lambda _: None)
        self.assertEqual(check["status"], "ok", check)

    def test_a_development_profile_records_the_library_base_it_migrates_on(self):
        data = runtime.read_profile(self.target)
        data.pop("base")
        runtime.atomic_json(self.target / "baked" / runtime.PROFILE_JSON, data)
        runtime.remove_tree(runtime.library_base_store(self.root) / self.ident["base_id"])
        self.before = management.tree(self.target)
        result = self.plan()
        self.assertIn("stored first", migrate.summary(result))
        migrate.carry_out(self.root, result, log=lambda _: None, boot=self.boot())
        self.assertEqual(runtime.read_profile(self.target)["base"]["store"], "library")
        self.assertEqual(runtime.check_base(runtime.library_base_store(self.root), self.ident["base_id"])["status"],
                         "ok")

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
            self.assertIn("lepton-runtime migrate recover", check["message"])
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

    def test_profile_without_profile_json_is_unsupported_and_unchanged(self):
        """Android data made before v0.5.0 (no profile.json) is never adopted or migrated."""
        (self.target / "baked/profile.json").unlink()
        before = management.tree(self.target)
        with self.assertRaisesRegex(migrate.Refused, "before v0.5.0"):
            self.plan()
        self.assertEqual(management.tree(self.target), before)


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
        # TV and standard either way; a pin without the field is a standard image.
        for old, new in ((None, "tv"), ("phone", "tv"), ("tv", "phone")):
            reasons = migrate.eligibility(dict(source, form_factor=old), dict(destination, form_factor=new))
            self.assertEqual(len(reasons), 1, reasons)
            self.assertIn("Lepton TV", reasons[0])
        for old, new in ((None, "phone"), ("tv", "tv")):
            self.assertEqual(migrate.eligibility(dict(source, form_factor=old), dict(destination, form_factor=new)), [])
        self.assertEqual(migrate.eligibility(source, destination), [])
        # ARM64 translators: native to Leptronator is the v0.4.x upgrade; losing one or an
        # unknown one is refused; NDK and Leptronator either way are unverified.
        self.assertEqual((source["translator"], destination["translator"]), ("none", "none"))
        self.assertEqual(migrate.eligibility(dict(source, translator="none"),
                                             dict(destination, translator="leptronator")), [])
        for old, new, reason in (("leptronator", "none", "no ARM64 translator"), (None, "none", "unknown")):
            reasons = migrate.eligibility(dict(source, translator=old), dict(destination, translator=new))
            self.assertEqual(len(reasons), 1, reasons)
            self.assertIn(reason, reasons[0])
        for old, new in (("ndk", "leptronator"), ("leptronator", "ndk")):
            result = migrate.assess(dict(source, translator=old), dict(destination, translator=new), registry=[])
            self.assertEqual((result["classification"], result["incompatible"]), ("unverified", []))
            self.assertIn(f"translator changes ({old} → {new})", result["unverified"][0])
        # Lepton build stamps: an older build of the same Android is unverified, not refused.
        stamp = "Linux-PC/aosp_lepton_x86_64/lepton_x86_64:14/AP2A/eng.lepton.%s:user/test-keys"
        older, newer = stamp % "20261203.195102", stamp % "20261210.225933"
        self.assertEqual(migrate.assess(dict(source, android_fingerprint=older),
                                        dict(destination, android_fingerprint=newer), registry=[])["classification"],
                         "verified")
        result = migrate.assess(dict(source, android_fingerprint=newer), dict(destination, android_fingerprint=older),
                                registry=[])
        self.assertEqual(result["classification"], "unverified")
        self.assertIn("older build", result["unverified"][0])
        self.assertIsNone(migrate.build_stamp("Linux-PC/aosp/lepton:14/AP2A/eng.lepton.2:user/test-keys"))
        self.refused("missing_tool", "No installed Lepton tool")

    def test_a_destination_launcher_without_runtime_pins_is_refused(self):
        tool = self.make("v043", NEW_PROPS, image="image-8", launcher=False)
        self.assertFalse((tool / "compat_tool/tools/lepton_runtime.py").exists())  # as v0.4.x tools
        self.refused("v043", "predates runtime pins")

    def test_running_profile_space_and_missing_base_are_refused(self):
        with mock.patch.object(runtime, "containers_using", return_value=["lepton-steamlaunch-1"]):
            self.refused("tool_b", "stop the game first")
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=1024)):
            self.refused("tool_b", "not enough free space")
        os.rename(self.tool, self.home / "moved-away")  # no longer installed
        self.assertTrue(self.plan()["base_stored"])
        stored = runtime.library_base_store(self.root) / self.ident["base_id"]
        os.rename(stored, stored.with_name(".lost"))  # and the Library's copy gone
        self.refused("tool_b", "neither stored nor in an installed tool")
        self.refused("tool_b", f"leptron profile remove {PACKAGE} canonical")

    def test_interrupted_state_and_missing_library_profile(self):
        data = runtime.read_profile(self.target)
        runtime.write_profile(self.target, dict(data, state="restoring"))
        self.refused("tool_b", "leptron profile restore")
        runtime.write_profile(self.target, dict(data, state="ready"))
        os.rename(self.target, self.target.with_name("elsewhere"))
        self.refused("tool_b", "must be copied in first")

class TransitionClassTests(MigrateCase):
    """Verified / unverified / known-incompatible transitions (user decisions 2026-12-11)."""

    def pins(self):
        source = runtime.read_profile(self.target)["runtime"]
        destination = runtime.runtime_pin(runtime.identity(self.new / "compat_tool"))
        return source, destination

    def test_build_variant_is_unverified_both_ways_with_a_security_note_towards_debuggable(self):
        source, destination = self.pins()
        user = "Linux-PC/aosp/lepton:14/AP2A/eng.lepton.%s:user/test-keys"
        userdebug = user.replace(":user/", ":userdebug/")
        result = migrate.assess(dict(source, android_fingerprint=user % 1, build_type=None),
                                dict(destination, android_fingerprint=userdebug % 2, build_type=None), registry=[])
        self.assertEqual(result["classification"], "unverified")
        self.assertIn("user → userdebug", result["unverified"][0])
        self.assertIn("Security", result["unverified"][0])
        result = migrate.assess(dict(source, android_fingerprint=userdebug % 1, build_type="userdebug"),
                                dict(destination, android_fingerprint=user % 2, build_type="user"), registry=[])
        self.assertEqual(result["classification"], "unverified")
        self.assertNotIn("Security", result["unverified"][0])

    def test_platform_certificate_decides_signing_when_both_pins_have_it(self):
        source, destination = self.pins()
        a, b = "a" * 64, "b" * 64
        reasons = migrate.eligibility(dict(source, platform_certificate=a), dict(destination, platform_certificate=b))
        self.assertEqual(len(reasons), 1, reasons)
        self.assertIn("different platform keys", reasons[0])
        # Same certificate: build tags are not consulted.
        self.assertEqual(migrate.eligibility(dict(source, platform_certificate=a, build_tags="release-keys"),
                                             dict(destination, platform_certificate=a, build_tags="test-keys")), [])
        # Older pins without a certificate: the tags decide, as before.
        reasons = migrate.eligibility(dict(source, platform_certificate=None, build_tags="release-keys"),
                                      dict(destination, platform_certificate=a, build_tags="test-keys"))
        self.assertIn("signed differently", reasons[0])

    def test_keymint_change_is_unverified(self):
        source, destination = self.pins()
        old = ["android.hardware.security.keymint@3/IKeyMintDevice/default"]
        new = ["android.hardware.security.keymint@4/IKeyMintDevice/default"]
        result = migrate.assess(dict(source, keymint=old), dict(destination, keymint=new), registry=[])
        self.assertEqual(result["classification"], "unverified")
        self.assertIn("Keystore", result["unverified"][0])
        self.assertEqual(migrate.assess(dict(source, keymint=old), dict(destination, keymint=None),
                                        registry=[])["classification"], "verified")

    def test_registry_promotes_or_refuses_a_pair_but_never_relaxes_a_refusal(self):
        source, destination = self.pins()
        ndk = (dict(source, translator="ndk"), dict(destination, translator="leptronator"))
        pair = dict(source=source["image_id"], destination=destination["image_id"])
        config = self.home / "config"
        registry = config / "lepton/image-transitions.json"
        registry.parent.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config)}):
            registry.write_text(json.dumps(dict(schema=1, transitions=[
                {"from": pair["source"], "to": pair["destination"], "status": "verified", "evidence": "deck run 3"},
                {"from": "x", "to": pair["destination"], "status": "verified"},          # malformed: ignored
            ])))
            result = migrate.assess(*ndk)
            self.assertEqual((result["classification"], result["unverified"]), ("verified", []))
            self.assertIn("deck run 3", result["basis"])
            # A verified record does not lift a known incompatibility.
            self.assertEqual(migrate.assess(ndk[0], dict(ndk[1], sdk=33))["classification"], "incompatible")
            registry.write_text(json.dumps(dict(schema=1, transitions=[
                {"from": pair["source"], "to": pair["destination"], "status": "verified"},
                {"from": pair["source"], "to": pair["destination"], "status": "incompatible",
                 "evidence": "saves lost"}])))
            result = migrate.assess(source, destination)
            self.assertEqual(result["classification"], "incompatible")
            self.assertIn("saves lost", result["incompatible"][0])
            registry.write_text("{not json")
            self.assertEqual(migrate.assess(source, destination)["classification"], "verified")

    def unverified_plan(self):
        self.make("tool_ndk", NEW_PROPS.replace(":user/", ":userdebug/").replace("type=user", "type=userdebug"),
                  image="image-7")
        result = self.plan("tool_ndk")
        self.assertEqual(result["classification"], "unverified")
        return result

    def test_unverified_migration_needs_explicit_acceptance(self):
        result = self.unverified_plan()
        self.assertIn("WARNING: the build variant changes", migrate.summary(result))
        with self.assertRaisesRegex(migrate.Refused, "--accept-unverified"):
            migrate.carry_out(self.root, result, log=lambda _: None, boot=self.boot())
        self.assertEqual(management.tree(self.target), self.before)
        self.assertEqual(self.boots, [])
        migrate.carry_out(self.root, result, log=lambda _: None, boot=self.boot(), accept_unverified=True)
        data = runtime.read_profile(self.target)
        self.assertEqual((data["state"], data["history"][-1]["classification"],
                          data["history"][-1]["accepted_unverified"]), ("ready", "unverified", True))

class LockAcrossReplacementTests(MigrateCase):
    """The profile lock follows the profile path when a folder is renamed into its place."""

    WAITER = ("import os, sys, json; sys.path.insert(0, sys.argv[1]); import lepton_runtime as r\n"
              "print('waiting', flush=True)\n"
              "with r.profile_lock(sys.argv[2], wait=20) as lock:\n"
              "    print(json.dumps(os.fstat(lock.fd).st_ino), flush=True)\n")

    def waiter(self):
        process = subprocess.Popen([sys.executable, "-c", self.WAITER, str(TOOLS), str(self.target)],
                                   stdout=subprocess.PIPE, text=True)
        self.assertEqual(process.stdout.readline().strip(), "waiting")
        return process

    def test_a_waiting_launch_locks_the_folder_restore_put_in_place(self):
        backup = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        backup_inode = os.stat(backup).st_ino
        with runtime.profile_lock(self.target) as lock:
            waiting = self.waiter()
            import time
            time.sleep(0.5)  # the waiter now blocks on the current folder
            migrate.swap_in(self.target, backup, keep_current=self.root / "kept", lock=lock)
            # While the restore holds its lock, the new folder is locked too.
            with self.assertRaises(runtime.Busy):
                with runtime.profile_lock(self.target):
                    pass
        out, _ = waiting.communicate(timeout=30)
        self.assertEqual(waiting.returncode, 0)
        self.assertEqual(int(out.strip()), backup_inode, "the waiter must hold the folder now at the profile path")
        self.assertEqual(os.stat(self.target).st_ino, backup_inode)

    def test_restore_and_recover_take_the_lock(self):
        backup = migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())
        with runtime.profile_lock(self.target):
            with self.assertRaises(runtime.Busy):
                migrate.restore(self.root, f"{PACKAGE}/{backup.name}", log=lambda _: None)
        self.assertTrue(backup.is_dir())

    def test_failed_boot_rolls_back_under_the_lock_or_leaves_it_for_recover(self):
        result = self.plan()
        holder = {}

        def boot_then_keep_holding(result, token, log):
            # The validation boot's launcher has not let the profile go yet.
            holder["lock"] = contextlib.ExitStack()
            holder["lock"].enter_context(runtime.profile_lock(self.target))
            return False, "stand-in failure"
        with mock.patch.object(migrate, "ROLLBACK_WAIT", 0.3), self.assertRaises(runtime.Busy):
            migrate.carry_out(self.root, result, log=lambda _: None, boot=boot_then_keep_holding)
        self.assertEqual(runtime.read_profile(self.target)["state"], "migrating")
        holder["lock"].close()
        self.assertIn("undone", migrate.recover(self.root, PACKAGE, log=lambda _: None))
        self.assertEqual(management.tree(self.target), self.before)


class ValidationBootTests(unittest.TestCase):
    """The validation boot runs the destination tool's own launch, so a
    migration works with a tool that has no Leptron files (runtime-only)."""

    def setUp(self):
        import tempfile
        self.temp = Path(tempfile.mkdtemp(prefix="lepton-boot-"))
        self.addCleanup(subprocess.call, ["rm", "-rf", str(self.temp)])
        self.tool = self.temp / "tool"
        (self.tool / "compat_tool/tools").mkdir(parents=True)
        self.record = self.temp / "record.txt"
        self.result = dict(destination_tool=str(self.tool), profile=str(self.temp / "Library/compatdata" / PACKAGE),
                           package=PACKAGE, apk=str(self.temp / "Library" / PACKAGE / f"{PACKAGE}.apk"))

    def recorder(self, path):
        # A shell script: lepton-play is run with bash, lepton-runtime directly.
        path.write_text("#!/bin/bash\n"
                        f"{{ printf '%s\\n' \"$@\"; echo ==; env | grep ^LEPTON_ | sort; }} > {self.record}\n")
        path.chmod(0o755)

    def seen(self):
        argv, _, env = self.record.read_text().partition("==\n")
        return argv.splitlines(), dict(line.split("=", 1) for line in env.splitlines())

    def test_boot_uses_the_destination_tools_interface(self):
        self.recorder(self.tool / "lepton-runtime")
        with mock.patch.dict(os.environ, {"LEPTON_LIBRARY_APPLY_ONLY": "false"}):
            ok, _ = migrate.boot(self.result, "token-1", lambda _: None)
        self.assertTrue(ok)
        argv, env = self.seen()
        self.assertEqual(argv, ["launch", "--apply-only", "--profile", self.result["profile"],
                                            "--package", PACKAGE, "--", self.result["apk"]])
        self.assertEqual(env.get(migrate.TOKEN_VARIABLE), "token-1")

    def test_a_runtime_only_tool_needs_no_lepton_play(self):
        self.recorder(self.tool / "lepton-runtime")
        self.assertFalse((self.tool / "compat_tool/tools/lepton-play").exists())
        ok, detail = migrate.boot(self.result, "token-2", lambda _: None)
        self.assertTrue(ok, detail)

    def test_validation_boot_routes_launcher_output_to_stderr(self):
        self.recorder(self.tool / "lepton-runtime")
        with mock.patch.object(migrate.subprocess, "call", return_value=0) as call:
            ok, _ = migrate.boot(self.result, "token-logs", lambda _: None)
        self.assertTrue(ok)
        self.assertEqual(call.call_args.kwargs["stdout"], 2)

    def test_a_tool_without_the_interface_still_boots_with_lepton_play(self):
        # Tools from before interface 1.0 have only lepton-play.
        self.recorder(self.tool / "compat_tool/tools/lepton-play")
        ok, _ = migrate.boot(self.result, "token-3", lambda _: None)
        self.assertTrue(ok)
        argv, env = self.seen()
        self.assertIn("--data-root", argv)
        self.assertEqual(env.get("LEPTON_LIBRARY_APPLY_ONLY"), "true")
        self.assertEqual(env.get(migrate.TOKEN_VARIABLE), "token-3")


if __name__ == "__main__":
    unittest.main()
