#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The Leptron dispatcher (lepton_dispatch.py) and pin-aware runtime choice
(lepton_runtime.profile_runtime, lepton_standalone.select), on disposable
fixture tools, profiles and a fixture Android Library. No Steam, Podman or
Android: the tools' entry points only record what they were given."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "compat_tool/tools"
sys.path.insert(0, str(TOOLS))
import lepton_dispatch as dispatch  # noqa: E402
import lepton_runtime as runtime  # noqa: E402

spec = importlib.util.spec_from_file_location("runtime_tests", ROOT / "tests/test-runtime-identity.py")
runtime_tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime_tests)

RECORDING_ENTRY = """#!/usr/bin/env bash
printf '%s\\n' "$(basename -- "$(dirname -- "$(dirname -- "$0")")")" "$STEAM_COMPAT_DATA_PATH" \\
    "${LEPTON_STANDALONE_PROFILE:-}" "$*" > "$RECORD"
"""


class DispatchCase(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.env = {"XDG_CACHE_HOME": str(self.work / "cache"), "XDG_DATA_HOME": str(self.work / "data"),
                    "XDG_CONFIG_HOME": str(self.work / "config"), "HOME": str(self.work / "home"),
                    "RECORD": str(self.work / "record")}
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("STEAM_COMPAT_DATA_PATH", None)
        (self.work / "home").mkdir()
        self.config = self.work / "config/lepton-x86_64"
        self.config.mkdir(parents=True)

    def tool(self, name, image="image-1", base="base-1"):
        compat = runtime_tests.make_tool(self.work / "data", image=image, base=base, name=name)
        entry = compat / "lepton-x86_64-entry"
        entry.write_text(RECORDING_ENTRY)
        entry.chmod(0o755)
        return compat.parent

    def library(self, package="org.example.game"):
        root = self.work / "Android_Library"
        (root / package).mkdir(parents=True)
        (root / package / "game.apk").write_text("apk")
        (root / ".lepton-library.json").write_text(json.dumps(dict(schema_version=1, id="lib-1")))
        (self.config / "android-library.json").write_text(json.dumps(dict(schema_version=1, path=str(root),
                                                                           id="lib-1")))
        return root

    def pinned_profile(self, profile, tool):
        (profile / "baked/data_overlay").mkdir(parents=True)
        (profile / "baked/data_overlay/save").write_text("progress")
        runtime.record_new(profile, tool / "compat_tool", package="org.example.game")
        return profile

    def default(self, tool_id):
        # The management default (the newest base tool): a Steam launch of a
        # game without a tool falls back to it. There is no other default.
        (self.config / "default.env").write_text(f"LEPTON_X86_TOOL_ID={tool_id}\n")


class ProfileRuntimeTests(DispatchCase):
    def test_new_profile_has_no_runtime(self):
        self.tool("tool_a")
        self.assertEqual(runtime.profile_runtime(self.work / "none")["status"], "new")

    def test_pinned_profile_uses_a_tool_with_its_image_preferring_the_given_one(self):
        a, b = self.tool("tool_a"), self.tool("tool_b")
        other = self.tool("tool_c", image="image-2")
        profile = self.pinned_profile(self.work / "p", other)
        result = runtime.profile_runtime(profile)
        self.assertEqual((result["status"], result["tool"]), ("found", str(other)))
        profile = self.pinned_profile(self.work / "q", a)
        self.assertEqual(runtime.profile_runtime(profile)["tool"], str(a))  # deterministic: by path
        self.assertEqual(runtime.profile_runtime(profile, [str(b)])["tool"], str(b))
        self.assertEqual(sorted(runtime.profile_runtime(profile)["matches"]), [str(a), str(b)])

    def test_same_base_wins_over_preference(self):
        a = self.tool("tool_a")
        b = self.tool("tool_b", base="base-2")
        profile = self.pinned_profile(self.work / "p", a)
        self.assertEqual(runtime.profile_runtime(profile, [str(b)])["tool"], str(a))

    def test_missing_runtime_is_explained_and_nothing_changes(self):
        a = self.tool("tool_a")
        profile = self.pinned_profile(self.work / "p", a)
        before = (profile / "baked/profile.json").read_bytes()
        shutil.rmtree(a)
        self.tool("tool_b", image="image-2")
        result = runtime.profile_runtime(profile)
        self.assertEqual(result["status"], "missing")
        self.assertIn("Lepton tool_a", result["message"])
        self.assertIn("data is kept", result["message"])
        self.assertEqual((profile / "baked/profile.json").read_bytes(), before)

    def test_legacy_profile_is_matched_by_its_fingerprint(self):
        a = self.tool("tool_a")
        self.tool("tool_b", image="image-2")
        profile = self.work / "legacy"
        (profile / "baked/data_overlay").mkdir(parents=True)
        (profile / "baked/lepton-runtime-fingerprint").write_text(
            runtime.identity(a / "compat_tool")["legacy_fingerprint"] + "\n")
        result = runtime.profile_runtime(profile)
        self.assertEqual((result["status"], result["tool"]), ("found", str(a)))
        self.assertFalse((profile / "baked/profile.json").exists(), "resolving must not adopt")

    def test_damaged_metadata_is_refused(self):
        self.tool("tool_a")
        profile = self.work / "p"
        (profile / "baked").mkdir(parents=True)
        (profile / "baked/profile.json").write_text("{")
        self.assertEqual(runtime.profile_runtime(profile)["status"], "damaged")


class ChooseProfileTests(DispatchCase):
    def setUp(self):
        super().setUp()
        self.root = self.library()
        self.steam = self.work / "steam/compatdata/3000000100"
        self.steam.mkdir(parents=True)
        self.shared = self.root / "compatdata/org.example.game"

    def test_new_game_uses_the_library_profile(self):
        self.assertEqual(dispatch.choose_profile(self.steam, "org.example.game", self.root),
                         (self.shared, True, None))

    def test_library_profile_with_data_wins(self):
        (self.shared / "baked").mkdir(parents=True)
        self.assertEqual(dispatch.choose_profile(self.steam, "org.example.game", self.root)[:2], (self.shared, True))

    def test_existing_steam_data_is_kept_with_a_notice(self):
        (self.steam / "baked").mkdir()
        profile, standalone, note = dispatch.choose_profile(self.steam, "org.example.game", self.root)
        self.assertEqual((profile, standalone), (self.steam, False))
        self.assertIn("leptron profiles import org.example.game", note)

    def test_two_profiles_with_data_are_never_chosen_between(self):
        (self.steam / "baked").mkdir()
        (self.shared / "baked").mkdir(parents=True)
        with self.assertRaisesRegex(dispatch.Refused, "will not choose"):
            dispatch.choose_profile(self.steam, "org.example.game", self.root)

    def test_non_library_games_keep_their_steam_profile(self):
        self.assertEqual(dispatch.choose_profile(self.steam, None, self.root), (self.steam, False, None))
        self.assertIsNone(dispatch.library_package(str(self.work / "elsewhere/x/game.apk"), self.root))
        self.assertEqual(dispatch.library_package(str(self.root / "org.example.game/game.apk"), self.root),
                         "org.example.game")

    def test_disconnected_library_is_not_used(self):
        (self.root / ".lepton-library.json").write_text(json.dumps(dict(schema_version=1, id="other")))
        self.assertIsNone(dispatch.library_root())


class ResolveTests(DispatchCase):
    def test_unassigned_library_game_uses_the_management_default(self):
        root = self.library()
        self.tool("tool_a")
        b = self.tool("tool_b")
        self.default("tool_b")
        decision = dispatch.resolve(["waitforexitandrun", str(root / "org.example.game/game.apk")], {})
        self.assertEqual(decision["tool"], str(b))
        self.assertEqual(decision["profile"], str(root / "compatdata/org.example.game"))
        self.assertEqual(decision["source"], "default")

    def test_assigned_tool_comes_before_the_default(self):
        root = self.library()
        a = self.tool("tool_a")
        self.tool("tool_b")
        self.default("tool_b")
        (root / "org.example.game/config.json").write_text(json.dumps(dict(standalone_tool=dict(tool_id="tool_a"))))
        decision = dispatch.resolve(["waitforexitandrun", str(root / "org.example.game/game.apk")], {})
        self.assertEqual(decision["tool"], str(a))

    def test_existing_profile_follows_its_pin_not_the_default(self):
        root = self.library()
        a = self.tool("tool_a")
        self.tool("tool_b", image="image-2")
        self.default("tool_b")
        self.pinned_profile(root / "compatdata/org.example.game", a)
        decision = dispatch.resolve(["waitforexitandrun", str(root / "org.example.game/game.apk")], {})
        self.assertEqual((decision["tool"], decision["source"]), (str(a), "profile"))

    def test_disconnected_library_is_refused_before_any_tool_runs(self):
        root = self.library()
        self.tool("tool_a")
        self.default("tool_a")
        (root / ".lepton-library.json").unlink()
        with self.assertRaisesRegex(dispatch.Refused, "not available"):
            dispatch.resolve(["waitforexitandrun", str(root / "org.example.game/game.apk")], {})
        decision = dispatch.resolve(["waitforexitandrun", str(self.work / "x/y/other.apk")], {})
        self.assertEqual(decision["package"], None)

    def test_no_tool_at_all_is_refused(self):
        root = self.library()
        with self.assertRaisesRegex(dispatch.Refused, "No Lepton tool"):
            dispatch.resolve(["waitforexitandrun", str(root / "org.example.game/game.apk")], {})


class InstalledDispatcherTests(DispatchCase):
    def run_entry(self, folder, *args, steam_profile=None):
        env = dict(os.environ)
        env.pop("STEAM_COMPAT_DATA_PATH", None)
        env.pop("LEPTON_STANDALONE_PROFILE", None)
        for name in ("DISPLAY", "WAYLAND_DISPLAY"):  # never open a real error dialog
            env.pop(name, None)
        if steam_profile:
            env["STEAM_COMPAT_DATA_PATH"] = str(steam_profile)
        result = subprocess.run([str(folder / "lepton-x86_64-entry"), *args], env=env, text=True,
                                capture_output=True, timeout=60)
        record = Path(self.env["RECORD"])
        lines = record.read_text().splitlines() if record.exists() else None
        if record.exists():
            record.unlink()
        return result, lines

    def test_install_launch_refresh_and_remove(self):
        tools_dir = self.work / "steam/compatibilitytools.d"
        tools_dir.mkdir(parents=True)
        folder = dispatch.install(tools_dir)
        self.assertEqual(dispatch.installed(tools_dir), (folder, dispatch.VERSION))
        self.assertIn('"lepton_leptron"', (folder / "compatibilitytool.vdf").read_text())
        self.assertIn('/lepton-x86_64-entry %verb%', (folder / "toolmanifest.vdf").read_text())
        root = self.library()
        a = self.tool("tool_a")
        b = self.tool("tool_b", image="image-2")
        self.default("tool_b")
        steam = self.work / "steam/compatdata/3000000100"
        steam.mkdir(parents=True)
        game = str(root / "org.example.game/game.apk")
        # A new game: the library profile, the default tool, verb and target passed on unchanged.
        result, lines = self.run_entry(folder, "waitforexitandrun", game, steam_profile=steam)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(lines, ["tool_b", str(root / "compatdata/org.example.game"), "1",
                                 f"waitforexitandrun {game}"])
        for folder_made in (root / "compatdata", root / "compatdata/org.example.game"):
            self.assertEqual(folder_made.stat().st_mode & 0o777, 0o700, folder_made)
        # Its data is pinned to tool_a's image: the default no longer decides.
        shutil.rmtree(root / "compatdata/org.example.game")
        self.pinned_profile(root / "compatdata/org.example.game", a)
        result, lines = self.run_entry(folder, "waitforexitandrun", game, steam_profile=steam)
        self.assertEqual(lines[0], "tool_a")
        # The runtime is gone: refused before any tool runs, data untouched.
        shutil.rmtree(a)
        result, lines = self.run_entry(folder, "waitforexitandrun", game, steam_profile=steam)
        self.assertEqual((result.returncode, lines), (1, None))
        self.assertIn("no installed Lepton tool has it", result.stderr)
        self.assertTrue((root / "compatdata/org.example.game/baked/data_overlay/save").is_file())
        # Removing the tool that installed it never breaks it: it carries its own code.
        source = self.work / "source"
        shutil.copytree(TOOLS, source, ignore=shutil.ignore_patterns("__pycache__"))
        refreshed = dispatch.install(tools_dir, source=source)
        shutil.rmtree(source)
        self.assertEqual(refreshed, folder)
        result, lines = self.run_entry(folder, "waitforexitandrun", str(self.work / "x/y/other.apk"),
                                       steam_profile=steam)
        self.assertEqual(lines[:3], ["tool_b", str(steam), ""], result.stderr)
        self.assertEqual([p.name for p in tools_dir.iterdir()], ["Leptron"])
        self.assertEqual(dispatch.remove(tools_dir), folder)
        self.assertFalse(folder.exists())
        self.assertTrue(b.exists())

    def test_foreign_folder_is_never_replaced(self):
        tools_dir = self.work / "tools"
        (tools_dir / "Leptron").mkdir(parents=True)
        (tools_dir / "Leptron/mine").write_text("keep")
        with self.assertRaisesRegex(ValueError, "not the Leptron dispatcher"):
            dispatch.install(tools_dir)
        self.assertIsNone(dispatch.remove(tools_dir))
        self.assertEqual((tools_dir / "Leptron/mine").read_text(), "keep")


class StandaloneSelectTests(DispatchCase):
    """leptron run/apply: an existing profile runs on its pinned runtime."""

    def manager(self, *roots):
        installs = [dict(id=root.name, dir=str(root), capabilities={}) for root in roots]
        manager = mock.Mock()
        manager.valid_installs.return_value = installs
        manager.select_tool.side_effect = AssertionError("must not prompt")
        return mock.patch("lepton_steam.manage_module", return_value=manager)

    def test_pinned_profile_overrides_the_assignment(self):
        import lepton_standalone as standalone
        root = self.library()
        a = self.tool("tool_a")
        b = self.tool("tool_b", image="image-2")
        profile = self.pinned_profile(root / "compatdata/org.example.game", a)
        config = dict(standalone_tool=dict(tool_id="tool_b"))
        with self.manager(a, b):
            entry, source = standalone.select(root, "org.example.game", config, profile=profile)
        self.assertEqual((entry["dir"], source), (str(a), "profile"))

    def test_missing_runtime_stops_without_prompting(self):
        import lepton_standalone as standalone
        root = self.library()
        a = self.tool("tool_a")
        b = self.tool("tool_b", image="image-2")
        profile = self.pinned_profile(root / "compatdata/org.example.game", a)
        shutil.rmtree(a)
        with self.manager(b), self.assertRaisesRegex(ValueError, "no installed Lepton tool has it"):
            standalone.select(root, "org.example.game", {}, profile=profile)

    def test_new_profile_keeps_the_existing_policy(self):
        import lepton_standalone as standalone
        root = self.library()
        b = self.tool("tool_b")
        with self.manager(b):
            entry, source = standalone.select(root, "org.example.game", dict(standalone_tool=dict(tool_id="tool_b")),
                                              profile=root / "compatdata/org.example.game")
        self.assertEqual((entry["dir"], source), (str(b), "application"))


if __name__ == "__main__":
    unittest.main()
