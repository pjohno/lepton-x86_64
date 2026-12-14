#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""leptron profiles import (Phase 4): pinned Steam and standalone profiles of
an Android Library game are copied into the library, the original kept
unchanged, finding E's media/0 link rewritten, MediaProvider's internal.db
left out, and no profile ever chosen silently. Disposable home, fake Steam,
stand-in Podman (its user namespace runs commands directly) and fixture
tools; no Android starts."""
import importlib.util
import json
import os
from pathlib import Path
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


management = load("profile_management_tests", REPO / "tests/test-profile-management.py")
runtime_tests = load("runtime_identity_tests", REPO / "tests/test-runtime-identity.py")
import android_library as lib  # noqa: E402
import lepton_launch as dispatch  # noqa: E402
import lepton_import  # noqa: E402
import lepton_runtime as runtime  # noqa: E402

PACKAGE = management.PACKAGE
DB = "baked/data_overlay/data/com.android.providers.media.module/databases"


class ImportCase(management.ProfileCase):
    def setUp(self):
        super().setUp()
        self.tool = runtime_tests.make_tool(Path(os.environ["XDG_DATA_HOME"]), name="tool_a").parent
        self.ident = runtime.identity(self.tool / "compat_tool")
        self.apk = self.app(name="Example Game")
        self.appid = self.steam_appid(self.apk, "Example Game")
        self.shortcut(self.user, self.appid, "Example Game", self.apk)
        self.steam_profile = self.legacy_profile(self.compat / str(self.appid))
        self.target = self.root / lib.PROFILES / PACKAGE

    def legacy_profile(self, path):
        """A profile outside the library, pinned as a launch leaves it (profile.json), with media/0 linked
        to its own host path (finding E) and a media index."""
        self.profile(path, managed=True, fingerprint=self.ident["legacy_fingerprint"])
        runtime.record_new(path, self.tool / "compat_tool", PACKAGE)
        (path / "baked/data_overlay/data/locked").chmod(0o700)  # the stand-in namespace is not root
        (path / "baked/data_overlay/media").mkdir()
        os.symlink(str(path / "external"), path / "baked/data_overlay/media/0")
        (path / "baked/data_overlay/media").chmod(0o550)  # as Android leaves it
        databases = path / DB
        databases.mkdir(parents=True)
        for name in ("internal.db", "internal.db-wal", "internal.db-shm", "external.db"):
            (databases / name).write_text(name)
        return path

    def plan(self, **options):
        return lepton_import.plan(self.root, PACKAGE, discovered=runtime.discovered_profiles(), **options)

    def config(self):
        return json.loads((self.root / PACKAGE / "config.json").read_text())


class ImportTests(ImportCase):
    def test_steam_profile_is_copied_pinned_and_fixed_and_the_original_kept(self):
        before = management.tree(self.steam_profile)
        result = self.plan(source="steam")
        self.assertEqual((result["action"], result["source"], result["target"]),
                         ("import", str(self.steam_profile), str(self.target)))
        self.assertEqual(result["pin"]["image_id"], self.ident["image_id"])
        self.assertTrue(result["rewrite_link"])
        self.assertIn("internal.db is left out", lepton_import.summary(result))
        self.assertFalse(self.target.exists(), "planning changes nothing")
        lepton_import.carry_out(self.root, result, log=lambda _: None)
        self.assertEqual(management.tree(self.steam_profile), before, "the original is unchanged")
        self.assertEqual(os.readlink(self.target / "baked/data_overlay/media/0"), "/lepton/profile-external")
        self.assertEqual(sorted(os.listdir(self.target / DB)), ["external.db"])
        self.assertEqual((self.target / "external/Documents/note.txt").read_text(), "my note")
        self.assertEqual((self.target / "internal" / PACKAGE / "settings").read_text(), "settings")
        self.assertFalse((self.target / lepton_import.STAGE).exists())
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o700)
        data = runtime.read_profile(self.target)
        self.assertEqual(data["runtime"], runtime.runtime_pin(self.ident))
        self.assertEqual((data["state"], data["app"]["package"], data["history"][-1]["event"]),
                         ("ready", PACKAGE, "imported"))
        self.assertEqual(data["tool_hint"]["tool_id"], "tool_a")
        # The launch check accepts the copy with the tool it came from.
        check = runtime.launch_check(self.target, self.tool / "compat_tool", PACKAGE, log=lambda _: None)
        self.assertEqual(check["status"], "ok", check)
        # The decision is recorded, so versioned launchers use the Library profile.
        decision = self.config()["profile_sources"][os.path.realpath(self.steam_profile)]
        self.assertEqual((decision["status"], decision["into"]), ("imported", str(self.target)))
        profile, standalone, note = dispatch.choose_profile(self.steam_profile, PACKAGE, self.root)
        self.assertEqual((profile, standalone), (self.target, True))
        self.assertIn("imported into it", note)

    def test_several_candidates_are_never_chosen_between(self):
        self.legacy_profile(management.profiles.standalone_root() / PACKAGE)
        with self.assertRaisesRegex(ValueError, "has 2 profiles that could be imported"):
            self.plan()
        self.assertEqual(self.plan(source="standalone")["source"],
                         str(management.profiles.standalone_root() / PACKAGE))
        second = self.legacy_profile(self.sd_steam / "steamapps/compatdata" / str(self.appid))
        with self.assertRaisesRegex(ValueError, "Import one with --from FOLDER"):
            self.plan(source="steam")
        self.assertEqual(self.plan(source=str(second))["source"], str(second))

    def test_existing_library_data_needs_an_explicit_choice(self):
        library_profile = self.legacy_profile(self.target)
        (library_profile / "external/Documents/note.txt").write_text("library note")
        with self.assertRaisesRegex(ValueError, "never merges"):
            self.plan(source="steam")
        with self.assertRaisesRegex(dispatch.Refused, "will not choose"):
            dispatch.choose_profile(self.steam_profile, PACKAGE, self.root)
        before = management.tree(self.steam_profile)
        kept = self.plan(keep="library")
        self.assertEqual(kept["set_aside"], [str(self.steam_profile)])
        lepton_import.carry_out(self.root, kept)
        self.assertEqual(management.tree(self.steam_profile), before)
        self.assertEqual(self.config()["profile_sources"][os.path.realpath(self.steam_profile)]["status"],
                         "set-aside")
        profile, _, note = dispatch.choose_profile(self.steam_profile, PACKAGE, self.root)
        self.assertEqual(profile, self.target)
        self.assertIn("set aside", note)

    def test_replace_existing_keeps_the_library_profile_as_a_backup(self):
        library_profile = self.legacy_profile(self.target)
        (library_profile / "external/Documents/note.txt").write_text("library note")
        pinned = runtime.record_new(library_profile, self.tool / "compat_tool", package=PACKAGE)
        result = self.plan(source="steam", replace_existing=True)
        lepton_import.carry_out(self.root, result, log=lambda _: None)
        backup = Path(result["backup"])
        self.assertEqual((backup / "external/Documents/note.txt").read_text(), "library note")
        self.assertTrue((backup / "baked/data_overlay").is_dir())
        record = json.loads((backup / "backup.json").read_text())
        self.assertEqual(record["reason"], "replaced by import")
        # The replaced profile's pin is recorded, as migration backups do (leptron profiles backups shows it).
        self.assertEqual((record["profile_id"], record["runtime"]), (pinned["profile_id"], pinned["runtime"]))
        self.assertEqual((self.target / "external/Documents/note.txt").read_text(), "my note")

    def test_refusals_change_nothing(self):
        before = management.tree(self.steam_profile)
        # Android data without profile.json (made before v0.5.0): unsupported, never adopted.
        pin_file = self.steam_profile / "baked/profile.json"
        pinned = pin_file.read_bytes()
        pin_file.unlink()
        with self.assertRaisesRegex(ValueError, "before v0.5.0"):
            self.plan(source="steam")
        pin_file.write_bytes(pinned)
        # A receipt for another game.
        receipt = self.steam_profile / "baked" / management.profiles.RECEIPT
        original = receipt.read_text()
        receipt.write_text(original.replace(PACKAGE, "org.other.game"))
        with self.assertRaisesRegex(ValueError, "does not record that it belongs"):
            self.plan(source=str(self.steam_profile))
        receipt.write_text(original)
        # Not enough space.
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=1024)), \
                self.assertRaisesRegex(ValueError, "Not enough free space"):
            self.plan(source="steam")
        # A launch holds the profile.
        result = self.plan(source="steam")
        with runtime.profile_lock(self.steam_profile), self.assertRaises(runtime.Busy):
            lepton_import.carry_out(self.root, result, log=lambda _: None)
        self.assertFalse(self.target.joinpath("baked").exists())
        # The media link is a real folder.
        media = self.steam_profile / "baked/data_overlay/media"
        media.chmod(0o750)
        os.unlink(media / "0")
        (media / "0").mkdir()
        with self.assertRaisesRegex(ValueError, "real folder"):
            self.plan(source="steam")
        (media / "0").rmdir()
        os.symlink(str(self.steam_profile / "external"), media / "0")
        media.chmod(0o550)
        self.assertEqual(management.tree(self.steam_profile), before)

    def test_command_line(self):
        dry = self.leptron("profiles", "import", PACKAGE, "--from", "steam", "--dry-run")
        self.assertIn(f"Import {self.steam_profile}", dry.stdout)
        self.assertFalse(self.target.exists())
        refused = self.leptron("profiles", "import", PACKAGE, "--from", "steam", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("Confirm with --yes", refused.stderr)
        done = self.leptron("profiles", "import", PACKAGE, "--from", "steam", "--yes")
        self.assertIn("Imported into", done.stdout)
        self.assertIn("Properties > Compatibility", done.stdout)
        self.assertTrue((self.target / "baked/profile.json").is_file())
        again = self.leptron("profiles", "import", PACKAGE, "--from", "steam", "--dry-run", check=False)
        self.assertIn("never merges", again.stderr)


if __name__ == "__main__":
    unittest.main()
