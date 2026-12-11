#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""leptron storage: profiles, backups, stored bases and leftovers are reported,
and only unused bases and leftovers of interrupted operations are reclaimed,
never while a profile is in use. Host simulation on the migrate fixture."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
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


migrate_tests = load("migrate_tests", REPO / "tests/test-migrate.py")
management = migrate_tests.management
import lepton_import  # noqa: E402
import lepton_migrate as migrate  # noqa: E402
import lepton_runtime as runtime  # noqa: E402
import lepton_storage as storage  # noqa: E402

PACKAGE = migrate_tests.PACKAGE


class StorageTests(migrate_tests.MigrateCase):
    def migrated(self):
        return migrate.carry_out(self.root, self.plan(), log=lambda _: None, boot=self.boot())

    def test_needed_bases_backups_and_superseded_profiles_are_reported_not_reclaimed(self):
        backup = self.migrated()
        # The Steam profile is copied into the library ("imported"): reported as superseded.
        lepton_import.record(self.root, PACKAGE, self.config(), {os.path.realpath(self.steam_profile): dict(
            status="imported", time="t", into=str(self.target))})
        result = storage.report(self.root)
        [base] = result["bases"]
        self.assertEqual(base["base_id"], self.ident["base_id"])
        self.assertFalse(base["reclaimable"])
        self.assertTrue(any(item.startswith("profile ") for item in base["needed_by"]))
        self.assertIn(f"backup {PACKAGE}/{backup.name}", base["needed_by"])
        self.assertEqual([item["path"] for item in result["backups"]], [str(backup)])
        steam = next(item for item in result["profiles"] if item["path"] == str(self.steam_profile))
        self.assertEqual(steam["superseded"]["status"], "imported")
        self.assertIn("leptron profiles remove", steam["superseded"]["remove"])
        library = next(item for item in result["profiles"] if item["path"] == str(self.target))
        self.assertIsNone(library["superseded"])
        self.assertEqual(storage.reclaimable(result), [])
        text = storage.text(result)
        self.assertIn("imported into the library", text)
        self.assertIn("leptron profiles discard-backup", text)
        self.assertEqual(storage.reclaim(self.root), [])
        self.assertTrue(Path(base["path"]).is_dir())

    def test_unused_base_and_leftovers_are_reclaimed_and_nothing_else(self):
        self.migrated()
        unused = runtime.store_base(self.new / "compat_tool", self.root)  # tool_b's base: no profile uses it
        replaced = self.root / "compatdata" / f".{PACKAGE}.replaced-0123abcd"
        replaced.mkdir()
        (replaced / "baked").mkdir()
        partial = self.root / ".lepton/backups" / PACKAGE / ".20261211T000000Z-0123abcd.partial"
        partial.mkdir(parents=True)
        incomplete = self.root / ".lepton/backups" / PACKAGE / "20261211T000001Z-0123abce"
        (incomplete / "baked").mkdir(parents=True)  # an import interrupted before backup.json
        copy = self.root / ".lepton/bases/.import-xyz"
        copy.mkdir()
        old = time.time() - 2 * storage.BASE_COPY_AGE
        os.utime(copy, (old, old))
        fresh_copy = self.root / ".lepton/bases/.import-new"
        fresh_copy.mkdir()
        before_profile = management.tree(self.target)
        result = storage.report(self.root)
        kinds = {Path(path).name: kind for kind, path, _ in storage.reclaimable(result)}
        self.assertEqual(kinds, {unused.name: "unused base", replaced.name: "replaced profile",
                                 partial.name: "partial backup", incomplete.name: "incomplete backup",
                                 copy.name: "incomplete base copy"})
        # While the profile is locked (a launch or another operation), its leftovers are kept.
        with runtime.profile_lock(self.target):
            locked = storage.report(self.root)
            self.assertEqual({Path(path).name for _, path, _ in storage.reclaimable(locked)},
                             {unused.name, copy.name})
        done = storage.reclaim(self.root)
        self.assertEqual(len(done), 5)
        for path in (unused, replaced, partial, incomplete, copy):
            self.assertFalse(path.exists(), path)
        self.assertTrue(fresh_copy.is_dir(), "a base copy that may still be running is kept")
        self.assertTrue(runtime.stored_base(self.ident["base_id"], self.root), "the needed base is kept")
        self.assertEqual(management.tree(self.target), before_profile)
        self.assertEqual(len(migrate.backups(self.root)), 1)

    def test_a_profile_with_unreadable_metadata_keeps_every_base(self):
        runtime.store_base(self.new / "compat_tool", self.root)
        (self.steam_profile / "baked/profile.json").write_text("{damaged")
        result = storage.report(self.root)
        unused = next(item for item in result["bases"] if item["base_id"] != self.ident["base_id"])
        self.assertFalse(unused["reclaimable"])
        self.assertIn("unreadable metadata", unused["kept_because"])

    def test_command_line(self):
        runtime.store_base(self.new / "compat_tool", self.root)
        show = self.leptron("storage")
        self.assertIn("Stored Android bases:", show.stdout)
        self.assertIn("not needed (reclaimable)", show.stdout)
        data = json.loads(self.leptron("storage", "--json", "--no-sizes").stdout)
        self.assertEqual(len(data["bases"]), 1)
        dry = self.leptron("storage", "reclaim", "--dry-run")
        self.assertIn("unused base", dry.stdout)
        self.assertEqual(len(storage.report(self.root)["bases"]), 1)
        refused = self.leptron("storage", "reclaim", check=False)  # no terminal, no --yes
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("--yes", refused.stderr)
        done = self.leptron("storage", "reclaim", "--yes")
        self.assertIn("Reclaimed 1 of 1", done.stdout)
        self.assertIn("Nothing to reclaim", self.leptron("storage", "reclaim", "--yes").stdout)
        # A configured but disconnected library: reclaim refuses rather than miss its profiles.
        os.rename(self.root, self.root.with_name("unplugged"))
        refused = self.leptron("storage", "reclaim", "--yes", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("connect it first", refused.stderr)


if __name__ == "__main__":
    unittest.main()
