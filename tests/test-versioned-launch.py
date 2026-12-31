#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Shared versioned launcher profile resolution and runtime validation
(lepton_runtime.profile_runtime and the launch dispatch), on disposable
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
sys.path.insert(0, str(Path(__file__).resolve().parent / 'fixtures'))  # android_library: the test Library writer
import lepton_launch as dispatch  # noqa: E402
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

    def test_profile_without_profile_json_is_unsupported(self):
        a = self.tool("tool_a")
        profile = self.work / "legacy"
        (profile / "baked").mkdir(parents=True)
        (profile / "baked/lepton-runtime-fingerprint").write_text(
            runtime.identity(a / "compat_tool")["legacy_fingerprint"] + "\n")
        # Only the fingerprint, no Android data yet: a new profile.
        self.assertEqual(runtime.profile_runtime(profile)["status"], "new")
        (profile / "baked/data_overlay").mkdir()
        result = runtime.profile_runtime(profile)
        self.assertEqual((result["status"], result["tool"]), ("unsupported", None))
        self.assertIn("before v0.5.0", result["message"])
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
        self.assertIn("leptron profile copy org.example.game --from", note)

    def test_two_profiles_with_data_are_never_chosen_between(self):
        (self.steam / "baked").mkdir()
        (self.shared / "baked").mkdir(parents=True)
        with self.assertRaisesRegex(dispatch.Refused, "will not choose"):
            dispatch.choose_profile(self.steam, "org.example.game", self.root)

    def test_non_library_games_keep_their_steam_profile(self):
        self.assertEqual(dispatch.choose_profile(self.steam, None, self.root), (self.steam, False, None))


spec = importlib.util.spec_from_file_location('library_tests', ROOT / 'tests/test-android-library.py')
library_tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(library_tests)


class VersionedLaunchTests(library_tests.LibraryCase):
    def setUp(self):
        super().setUp()
        self.package = 'org.example.game'
        self.install(self.apk('game.apk'))
        self.target = self.root / self.package / (self.package + '.apk')
        self.a = runtime_tests.make_tool(self.home / 'data', name='lepton_a')
        self.b = runtime_tests.make_tool(self.home / 'data', name='lepton_b')
        self.entries = [dict(id=t.parent.name, dir=str(t.parent)) for t in (self.a, self.b)]
        self.profile = self.root / 'compatdata' / self.package
        self.argv = ['waitforexitandrun', '--', str(self.target)]

    def prepare(self, tool=None, **environment):
        return dispatch.prepare(self.argv, tool or self.b, dict(os.environ, **environment))

    def config_bytes(self):
        return (self.root / self.package / 'config.json').read_bytes()

    def pin(self, tool=None):
        (self.profile / 'baked/data_overlay').mkdir(parents=True)
        (self.profile / 'baked/data_overlay/save').write_bytes(b'precious progress')
        runtime.record_new(self.profile, tool or self.a, package=self.package,
                           library_id=library_tests.lib.marker_id(self.root))

    def test_preparing_steam_launch_does_not_yet_change_assignment(self):
        # Only successful Android startup records the selected Runtime.
        self.pin()
        lib = library_tests.lib
        before = (self.root / self.package / 'config.json').read_bytes()
        env = self.prepare(STEAM_COMPAT_DATA_PATH=str(self.home / 'steam-profile'))
        self.assertEqual(env['STEAM_COMPAT_DATA_PATH'], str(self.profile))
        self.assertEqual(env['LEPTON_STANDALONE_PROFILE'], '1')
        self.assertEqual((self.root / self.package / 'config.json').read_bytes(), before)
        self.assertNotIn('standalone_tool', lib.load_app(self.root, self.package)[1])
        self.assertEqual((self.profile / 'baked/data_overlay/save').read_bytes(), b'precious progress')

    def test_steam_route_leaves_base_recovery_to_the_launcher(self):
        # separation-base.1 F1: the Steam entry refused a missing base before
        # the launcher saw LEPTON_RECOVER_BASE=true. Now it routes the launch,
        # and the launcher's confirmed recovery (prepare_launch) succeeds.
        self.pin()
        shutil.rmtree(self.profile / runtime.PROFILE_BASES)
        env = self.prepare(LEPTON_RECOVER_BASE='true')
        self.assertEqual(env['STEAM_COMPAT_DATA_PATH'], str(self.profile))
        refused = runtime.launch_check(self.profile, self.b, self.package, str(self.root),
                                       library_tests.lib.marker_id(self.root), managed=True, log=lambda _m: None)
        self.assertEqual(refused['reason'], 'base-missing')
        self.assertIn('lepton-runtime recover-base --profile', refused['message'])
        result = runtime.prepare_launch(self.profile, self.b, self.package, str(self.root),
                                        library_tests.lib.marker_id(self.root), managed=True, recover=True,
                                        log=lambda _m: None)
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual((self.profile / 'baked/data_overlay/save').read_bytes(), b'precious progress')

    def test_explicit_steam_tool_runs_and_leaves_the_assignment_alone(self):
        import lepton_profile_inventory as inventory
        lib = library_tests.lib
        config = lib.load_app(self.root, self.package)[1]
        # Leptron's assignment, as its run --runtime records it.
        value = dict(tool_id='lepton_a', runtime_fingerprint=inventory.runtime_fingerprint(self.a))
        lib.atomic_json(self.root / self.package / 'config.json', dict(config, preferred_runtime=value, standalone_tool=value))
        # Management preferences cannot replace Steam's explicit choice, and
        # Steam's choice does not overwrite Leptron's assignment (R11).
        (self.home / 'config/lepton-x86_64/default.env').write_text('LEPTON_X86_TOOL_ID=lepton_a\n')
        env = self.prepare()
        self.assertEqual(env['STEAM_COMPAT_DATA_PATH'], str(self.profile))
        self.assertEqual(lib.load_app(self.root, self.package)[1]['standalone_tool']['tool_id'], 'lepton_a')

    def test_trailing_launch_arguments_keep_shared_profile_and_assignment(self):
        self.pin()
        self.argv += ['--extra-option', '/elsewhere/another.apk']
        env = self.prepare(STEAM_COMPAT_DATA_PATH=str(self.home / 'steam-profile'))
        self.assertEqual(env['STEAM_COMPAT_DATA_PATH'], str(self.profile))
        self.assertEqual(env['LEPTON_STANDALONE_PROFILE'], '1')
        config = library_tests.lib.load_app(self.root, self.package)[1]
        self.assertNotIn('standalone_tool', config)
        self.assertEqual((self.profile / 'baked/data_overlay/save').read_bytes(), b'precious progress')

    def test_unmanaged_target_is_not_routed_by_a_trailing_library_path(self):
        elsewhere = self.home / 'elsewhere/game.apk'
        elsewhere.parent.mkdir(parents=True)
        elsewhere.write_bytes(b'PK')
        self.argv = ['waitforexitandrun', '--', str(elsewhere), str(self.target)]
        env = {'STEAM_COMPAT_DATA_PATH': '/old/profile'}
        self.assertEqual(dispatch.prepare(self.argv, self.b, env), env)
        self.assertFalse(self.profile.exists())

    def test_explicit_reset_can_reach_launcher_with_an_incompatible_runtime(self):
        self.pin()
        self.prepare(self.a)
        before = self.config_bytes()
        profile_before = {str(p): p.read_bytes() for p in self.profile.rglob('*') if p.is_file()}
        other = runtime_tests.make_tool(self.home / 'data', name='lepton_other', image='incompatible')
        self.entries.append(dict(id='lepton_other', dir=str(other.parent)))
        env = self.prepare(other, LEPTON_RESET_APP_DATA='true',
                           STEAM_COMPAT_DATA_PATH=str(self.home / 'steam-profile'))
        self.assertEqual(env['STEAM_COMPAT_DATA_PATH'], str(self.profile))
        self.assertEqual(env['LEPTON_RESET_APP_DATA'], 'true')
        self.assertEqual(env['LEPTON_STANDALONE_PROFILE'], '1')
        # Preparation neither deletes data nor saves a choice before the real
        # launcher has had a chance to refuse an unsafe reset.
        self.assertEqual(self.config_bytes(), before)
        self.assertEqual({str(p): p.read_bytes() for p in self.profile.rglob('*') if p.is_file()}, profile_before)
        with self.assertRaises(dispatch.Refused):
            self.prepare(other, LEPTON_RESET_APP_DATA='false')

    def test_explicit_reset_still_refuses_a_busy_profile(self):
        self.pin()
        before = self.config_bytes()
        with runtime.profile_lock(self.profile), self.assertRaises(runtime.Busy):
            self.prepare(LEPTON_RESET_APP_DATA='true')
        self.assertEqual(self.config_bytes(), before)
        self.assertEqual((self.profile / 'baked/data_overlay/save').read_bytes(), b'precious progress')

    def test_explicit_reset_still_refuses_symlinked_data(self):
        outside = self.home / 'outside-data'
        outside.mkdir()
        self.profile.mkdir(parents=True)
        (self.profile / 'baked').symlink_to(outside, target_is_directory=True)
        before = self.config_bytes()
        with self.assertRaisesRegex(dispatch.Refused, 'symbolic link'):
            self.prepare(LEPTON_RESET_APP_DATA='true')
        self.assertEqual(self.config_bytes(), before)
        self.assertTrue((self.profile / 'baked').is_symlink())

    def test_standalone_override_does_not_change_recorded_assignment(self):
        self.prepare(self.a)
        before = self.config_bytes()
        self.prepare(self.b, LEPTON_STANDALONE_PROFILE='1', STEAM_COMPAT_DATA_PATH=str(self.profile))
        self.assertEqual(self.config_bytes(), before)

    def test_another_profile_for_a_library_app_is_refused_and_nothing_changes(self):
        # Decision 141: one App Profile per Library app, for every launch.
        supplied = self.home / 'explicit-profile'
        before = self.config_bytes()
        with self.assertRaisesRegex(dispatch.Refused, 'always uses its own App Profile'):
            self.prepare(LEPTON_STANDALONE_PROFILE='1', STEAM_COMPAT_DATA_PATH=str(supplied))
        self.assertEqual(self.config_bytes(), before)
        self.assertFalse(self.profile.exists())
        self.assertFalse(supplied.exists())
        # The Library's own profile, named explicitly, is accepted.
        env = self.prepare(LEPTON_STANDALONE_PROFILE='1', STEAM_COMPAT_DATA_PATH=str(self.profile))
        self.assertEqual(env['STEAM_COMPAT_DATA_PATH'], str(self.profile))

    def test_incompatible_change_preserves_profile_and_assignment(self):
        self.pin()
        self.prepare(self.a)
        other = runtime_tests.make_tool(self.home / 'data', name='lepton_other', image='incompatible')
        self.entries.append(dict(id='lepton_other', dir=str(other.parent)))
        before = {str(p): p.read_bytes() for p in self.profile.rglob('*') if p.is_file()}
        config_before = self.config_bytes()
        with self.assertRaises(dispatch.Refused):
            self.prepare(other)
        self.assertEqual(self.config_bytes(), config_before)
        self.assertEqual({str(p): p.read_bytes() for p in self.profile.rglob('*') if p.is_file()}, before)

    def test_disconnected_library_changes_nothing(self):
        marker = self.root / '.lepton-library.json'
        marker.rename(marker.with_suffix('.offline'))
        before = self.config_bytes()
        with self.assertRaisesRegex(dispatch.Refused, 'no library marker'):
            self.prepare()
        self.assertEqual(self.config_bytes(), before)
        self.assertFalse(self.profile.exists())

    def test_existing_steam_data_requires_explicit_import(self):
        steam = self.home / 'steam-profile'
        (steam / 'baked/data_overlay').mkdir(parents=True)
        save = steam / 'baked/data_overlay/save'
        save.write_bytes(b'old save')
        (steam / 'baked/profile.json').write_text('{}')   # pinned: a v0.5.0 profile
        with self.assertRaisesRegex(dispatch.ImportOffered, 'profile copy') as caught:
            self.prepare(STEAM_COMPAT_DATA_PATH=str(steam))
        self.assertEqual((caught.exception.source, caught.exception.origin), (steam, 'steam'))
        self.assertEqual(save.read_bytes(), b'old save')
        self.assertFalse(self.profile.exists())

    def test_only_launch_ancestors_may_inherit_shortcut_path(self):
        import lepton_other_profiles as others
        steam = self.home / "steam-profile"
        steam.mkdir()
        parent = (os.getppid(), "/", str(steam), "wrapper")
        with mock.patch.dict(os.environ, STEAM_COMPAT_DATA_PATH=str(steam)), \
                mock.patch.object(others.host, "processes", return_value=[parent]) as processes:
            with self.assertRaises(others.Busy):
                others.unused(steam)
            others.unused(steam, launching=True)
            processes.return_value.append((9999999, "/", str(steam), "game"))
            with self.assertRaises(others.Busy):
                others.unused(steam, launching=True)

    def test_steam_data_from_before_v050_is_kept_and_never_offered_for_copying(self):
        # MT-005: dev.18 left data but no profile.json (unsupported, 2026-12-14 policy).
        steam = self.home / 'steam-profile'
        (steam / 'baked/data_overlay').mkdir(parents=True)
        (steam / 'baked/data_overlay/save').write_bytes(b'old save')
        (steam / 'baked/lepton-managed.json').write_text(json.dumps(
            dict(package=self.package, original_tool_version='v0.5.0-dev.18')))
        with self.assertRaisesRegex(dispatch.OldProfileData, 'before v0.5.0 \\(v0.5.0-dev.18\\)') as caught:
            self.prepare(STEAM_COMPAT_DATA_PATH=str(steam))
        self.assertNotIsInstance(caught.exception, dispatch.ImportOffered)
        self.assertIn('leptron profile remove', str(caught.exception))
        where = "Steam's profile for this shortcut"
        # Exit at either question deletes nothing.
        for answers in ([dispatch.DECLINED], [dispatch.SHOWN, dispatch.DECLINED]):
            with mock.patch.object(dispatch, 'player_dialog', side_effect=answers) as dialog, \
                 mock.patch.object(dispatch.subprocess, 'run', side_effect=AssertionError('nothing is copied')):
                self.assertFalse(dispatch.offer_start_fresh(caught.exception, where))
            self.assertEqual(dialog.call_count, len(answers))
            self.assertEqual((steam / 'baked/data_overlay/save').read_bytes(), b'old save')
        (kind, title, text, ok, cancel) = dialog.call_args_list[0][0]
        self.assertEqual((kind, ok, cancel), ('question', 'Start fresh', 'Exit'))
        self.assertIn('Lepton v0.5.0-dev.18', text)
        self.assertNotIn('leptron', text)
        self.assertFalse(self.profile.exists())
        # Start fresh, confirmed: the old data goes and the launch continues
        # with the App Profile.
        with mock.patch.object(dispatch, 'player_dialog', return_value=dispatch.SHOWN):
            self.assertTrue(dispatch.offer_start_fresh(caught.exception, where))
        self.assertFalse(steam.exists())
        environment = self.prepare(STEAM_COMPAT_DATA_PATH=str(steam))
        self.assertEqual(environment['STEAM_COMPAT_DATA_PATH'], str(self.profile))

    def test_reset_app_data_also_deletes_the_blocking_older_data(self):
        steam = self.home / 'steam-profile'
        (steam / 'baked/data_overlay').mkdir(parents=True)
        (steam / 'baked/data_overlay/save').write_bytes(b'old save')
        (steam / 'baked/lepton-managed.json').write_text(json.dumps(
            dict(package=self.package, original_tool_version='v0.4.3-beta.1')))
        with self.assertRaises(dispatch.OldProfileData):
            self.prepare(STEAM_COMPAT_DATA_PATH=str(steam))
        environment = self.prepare(STEAM_COMPAT_DATA_PATH=str(steam), LEPTON_RESET_APP_DATA='true')
        self.assertEqual(environment['STEAM_COMPAT_DATA_PATH'], str(self.profile))
        self.assertFalse(steam.exists())

    def test_data_in_two_profiles_offers_library_data_or_a_fresh_start(self):
        self.pin()
        steam = self.home / 'steam-profile'
        (steam / 'baked/data_overlay').mkdir(parents=True)
        (steam / 'baked/data_overlay/save').write_bytes(b'steam save')
        (steam / 'baked/profile.json').write_text('{}')
        with self.assertRaises(dispatch.TwoProfiles) as caught:
            self.prepare(STEAM_COMPAT_DATA_PATH=str(steam))
        with mock.patch.object(dispatch, 'player_dialog', side_effect=[dispatch.DECLINED, dispatch.DECLINED]):
            self.assertFalse(dispatch.offer_two_profiles(caught.exception))
        self.assertTrue(steam.exists())
        # Use Library data: the Steam data is set aside, kept, and not asked about again.
        with mock.patch.object(dispatch, 'player_dialog', return_value=dispatch.SHOWN):
            self.assertTrue(dispatch.offer_two_profiles(caught.exception))
        self.assertEqual((steam / 'baked/data_overlay/save').read_bytes(), b'steam save')
        environment = self.prepare(STEAM_COMPAT_DATA_PATH=str(steam))
        self.assertEqual(environment['STEAM_COMPAT_DATA_PATH'], str(self.profile))
        self.assertEqual((self.profile / 'baked/data_overlay/save').read_bytes(), b'precious progress')

    def test_two_profiles_start_fresh_deletes_both_copies(self):
        self.pin()
        steam = self.home / 'steam-profile'
        (steam / 'baked/data_overlay').mkdir(parents=True)
        (steam / 'baked/data_overlay/save').write_bytes(b'steam save')
        (steam / 'baked/profile.json').write_text('{}')
        with self.assertRaises(dispatch.TwoProfiles) as caught:
            self.prepare(STEAM_COMPAT_DATA_PATH=str(steam))
        answers = [dispatch.DECLINED, dispatch.SHOWN, dispatch.SHOWN]
        with mock.patch.object(dispatch, 'player_dialog', side_effect=answers):
            self.assertTrue(dispatch.offer_two_profiles(caught.exception))
        self.assertFalse(steam.exists())
        self.assertFalse((self.profile / 'baked/data_overlay/save').exists())

    def test_non_launch_verbs_and_unmanaged_targets_are_passed_through(self):
        env = {'STEAM_COMPAT_DATA_PATH': '/old/profile'}
        elsewhere = self.home / 'elsewhere/game.apk'
        elsewhere.parent.mkdir(parents=True)
        elsewhere.write_bytes(b'PK')
        for argv in (['getcompatpath'], ['run', '--', str(elsewhere)]):
            self.assertEqual(dispatch.prepare(argv, self.b, env), env)
        self.assertFalse(self.profile.exists())

    def test_library_launch_needs_no_leptron_settings(self):
        # R3: the target and the library's marker decide; Leptron's settings
        # may be missing, damaged or name another library.
        settings = library_tests.lib.settings_path()
        for content in (None, '{', '{"path": "/elsewhere", "id": "other"}'):
            with self.subTest(settings=content):
                settings.unlink(missing_ok=True)
                if content is not None:
                    settings.parent.mkdir(parents=True, exist_ok=True)
                    settings.write_text(content)
                env = self.prepare()
                self.assertEqual(env['STEAM_COMPAT_DATA_PATH'], str(self.profile))

    def test_a_missing_game_file_asks_for_its_drive(self):
        self.argv = ['waitforexitandrun', '--', str(self.home / 'card/Library/org.example.game/org.example.game.apk')]
        with self.assertRaisesRegex(dispatch.Refused, 'game file is missing.*reconnect'):
            self.prepare()
        self.assertFalse((self.home / 'card').exists())

    def test_an_invalid_marker_is_refused_and_kept(self):
        marker = self.root / '.lepton-library.json'
        marker.write_text('{')
        with self.assertRaisesRegex(dispatch.Refused, 'Invalid Android Library marker'):
            self.prepare()
        self.assertEqual(marker.read_text(), '{')
        self.assertFalse(self.profile.exists())

    def test_profile_lock_prevents_selection_change(self):
        self.pin()
        before = self.config_bytes()
        with runtime.profile_lock(self.profile), self.assertRaises(runtime.Busy):
            self.prepare()
        self.assertEqual(self.config_bytes(), before)

    def test_cancelled_migration_does_not_invoke_cli(self):
        import lepton_migrate
        request = dispatch.MigrationRequired('warnings', self.package, 'lepton_b',
                                               dict(classification=lepton_migrate.UNVERIFIED))
        with mock.patch.dict(os.environ, {'DISPLAY': ':1'}), \
             mock.patch.object(dispatch.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)) as run:
            self.assertFalse(dispatch.offer_migration(request, self.b))
        self.assertEqual(run.call_count, 1)
        # The Gaming Mode dialog route (lepton-launch-dialog), not a bare zenity.
        self.assertEqual(run.call_args[0][0][:2], [str(dispatch.DIALOG), 'question'])

    def test_migration_question_is_short_and_the_plan_goes_to_the_log(self):
        import io
        import lepton_migrate
        plan_text = 'Migrate pkg from image aaaa to image bbbb\nTo review and confirm the migration: leptron ...'
        request = dispatch.MigrationRequired(plan_text, self.package, 'lepton_b',
                                               dict(classification=lepton_migrate.VERIFIED), self.root)
        log = io.StringIO()
        with mock.patch.dict(os.environ, {'DISPLAY': ':1'}), mock.patch.object(sys, 'stderr', log), \
             mock.patch.object(dispatch.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)) as run:
            self.assertFalse(dispatch.offer_migration(request, self.b))
        self.assertEqual(run.call_count, 1, 'a cancelled migration shows nothing more')
        question = run.call_args[0][0][3]
        self.assertIn('requires an Android update', question)
        self.assertIn('can be restored or deleted from the Leptron Launcher', question)
        self.assertNotIn('image', question)
        self.assertNotIn('leptron profile migrate', question)
        self.assertIn(plan_text, log.getvalue())
        self.assertIn('was not migrated; its data is unchanged', log.getvalue())

    def test_failed_migration_shows_a_short_message(self):
        import io
        import lepton_migrate
        request = dispatch.MigrationRequired('plan', self.package, 'lepton_b',
                                               dict(classification=lepton_migrate.VERIFIED), self.root)
        failure = subprocess.CompletedProcess([], 3, stdout='step 1\nstep 2\n',
                                              stderr='Android did not finish starting. The profile was put back.\n')
        log = io.StringIO()
        with mock.patch.dict(os.environ, {'DISPLAY': ':1'}), mock.patch.object(sys, 'stderr', log), \
             mock.patch.object(dispatch.subprocess, 'run', side_effect=[subprocess.CompletedProcess([], 0), failure,
                                                                        subprocess.CompletedProcess([], 0)]) as run:
            self.assertFalse(dispatch.offer_migration(request, self.b))
        message = run.call_args_list[-1][0][0][3]
        self.assertIn('was not migrated, and the game did not start', message)
        self.assertIn('The profile was put back.', message)
        self.assertNotIn('step 1', message)
        self.assertIn('step 1', log.getvalue())

    def test_large_downloads_can_be_shared_with_the_backup(self):
        import lepton_migrate
        plan = dict(classification=lepton_migrate.VERIFIED, downloads_size=37 * 10**9, link_downloads=False)
        shared = dict(plan, link_downloads=True)
        request = dispatch.MigrationRequired('plan', self.package, 'lepton_b', plan, self.root)
        ok = subprocess.CompletedProcess([], 0, stdout='', stderr='')
        for answer, expected in ((0, shared), (1, plan)):
            with mock.patch.dict(os.environ, {'DISPLAY': ':1'}), \
                 mock.patch.object(lepton_migrate, 'plan', return_value=shared) as planned, \
                 mock.patch.object(dispatch.subprocess, 'run',
                                   side_effect=[ok, subprocess.CompletedProcess([], answer), ok]) as run:
                self.assertTrue(dispatch.offer_migration(request, self.b))
            question = run.call_args_list[1][0][0][3]
            self.assertIn('37.0 GB', question)
            self.assertIn('could not be brought back by the backup', question)
            command = run.call_args_list[-1][0][0]
            self.assertEqual(command[command.index('--expect') + 1], lepton_migrate.plan_digest(expected))
            self.assertEqual('--link-downloads' in command, answer == 0)
            if answer == 0:
                self.assertEqual(planned.call_args.kwargs, {'link_downloads': True})

    def test_small_downloads_are_copied_without_asking(self):
        import lepton_migrate
        request = dispatch.MigrationRequired('plan', self.package, 'lepton_b',
                                               dict(classification=lepton_migrate.VERIFIED, downloads_size=10**8),
                                               self.root)
        ok = subprocess.CompletedProcess([], 0, stdout='', stderr='')
        with mock.patch.dict(os.environ, {'DISPLAY': ':1'}), \
             mock.patch.object(dispatch.subprocess, 'run', side_effect=[ok, ok]) as run:
            self.assertTrue(dispatch.offer_migration(request, self.b))
        self.assertNotIn('--link-downloads', run.call_args_list[-1][0][0])

    def test_sharing_downloads_when_copying_does_not_fit_needs_its_own_confirmation(self):
        import lepton_migrate
        plan = dict(classification=lepton_migrate.VERIFIED, downloads_size=37 * 10**9, link_downloads=True)
        request = dispatch.MigrationRequired('plan', self.package, 'lepton_b', plan, self.root)
        ok = subprocess.CompletedProcess([], 0, stdout='', stderr='')
        with mock.patch.dict(os.environ, {'DISPLAY': ':1'}), \
             mock.patch.object(dispatch.subprocess, 'run', side_effect=[ok, subprocess.CompletedProcess([], 1)]) as run:
            self.assertFalse(dispatch.offer_migration(request, self.b))
        self.assertEqual(run.call_count, 2, 'declined: nothing runs')
        self.assertIn('not enough free space', run.call_args_list[1][0][0][3])

    def test_unverified_migration_requires_second_risk_confirmation(self):
        import lepton_migrate
        request = dispatch.MigrationRequired('warnings', self.package, 'lepton_b',
                                               dict(classification=lepton_migrate.UNVERIFIED))
        with mock.patch.dict(os.environ, {'DISPLAY': ':1'}), \
             mock.patch.object(dispatch.subprocess, 'run', side_effect=[subprocess.CompletedProcess([], 0),
                                                                       subprocess.CompletedProcess([], 1)]) as run:
            self.assertFalse(dispatch.offer_migration(request, self.b))
        self.assertEqual(run.call_count, 2)
        self.assertTrue(all(call[0][0][:2] == [str(dispatch.DIALOG), 'question'] for call in run.call_args_list))

    def test_accepted_unverified_migration_runs_the_selected_versions_own_interface(self):
        import lepton_migrate
        request = dispatch.MigrationRequired('warnings', self.package, 'lepton_b',
                                               dict(classification=lepton_migrate.UNVERIFIED), self.root)
        with mock.patch.dict(os.environ, {'DISPLAY': ':1'}), \
             mock.patch.object(dispatch.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0,
                                                                                                   stdout='', stderr='')) as run:
            self.assertTrue(dispatch.offer_migration(request, self.b))
        self.assertEqual(run.call_count, 3)
        command = run.call_args_list[-1][0][0]
        # No Leptron: the tool's own lepton-runtime migrate apply.
        self.assertEqual(command, [sys.executable, '-E', str(self.b / 'tools/lepton_interface.py'), 'migrate',
                                   'apply', '--library', str(self.root), '--package', self.package,
                                   '--runtime', str(self.b.parent), '--yes', '--expect',
                                   lepton_migrate.plan_digest(request.plan), '--accept-unverified'])


    def test_real_versioned_entry_routes_before_starting_game(self):
        steam = self.home / 'Steam'
        registrations = steam / 'compatibilitytools.d'
        registrations.mkdir(parents=True)
        for tool in (self.a, self.b):
            (tool / 'tools').symlink_to(TOOLS, target_is_directory=True)
            (tool / 'liblepton').mkdir()
            shutil.copy2(ROOT / 'compat_tool/lepton-x86_64-entry', tool / 'lepton-x86_64-entry')
            program = tool / 'lepton'
            program.write_text('#!/usr/bin/env python3\nimport os,json\n'
                               'from pathlib import Path\n'
                               'Path(os.environ["ENTRY_RECORD"]).write_text(json.dumps(dict(os.environ)))\n')
            program.chmod(0o755)
            (registrations / (tool.parent.name + '.vdf')).write_text(
                '"compatibilitytools" { "compat_tools" { "' + tool.parent.name +
                '" { "install_path" "' + str(tool) + '" } } }')
        record = self.home / 'entry-record.json'
        env = dict(os.environ, LEPTON_STEAM_ROOT=str(steam), LEPTON_NO_BRIDGE='true',
                   ENTRY_RECORD=str(record), STEAM_COMPAT_DATA_PATH=str(steam / 'steamapps/compatdata/123'))
        result = subprocess.run([str(self.b / 'lepton-x86_64-entry'), *self.argv],
                                env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(record.read_text())
        self.assertEqual(actual['STEAM_COMPAT_DATA_PATH'], str(self.profile))
        self.assertEqual(actual['LEPTON_STANDALONE_PROFILE'], '1')
        config = library_tests.lib.load_app(self.root, self.package)[1]
        self.assertNotIn('standalone_tool', config)

    def test_steam_refuses_to_create_a_profile_beside_unimported_cli_data(self):
        import lepton_host
        old = lepton_host.standalone_root() / self.package
        (old / 'baked').mkdir(parents=True)
        (old / 'baked/save').write_bytes(b'legacy data')
        (old / 'baked/profile.json').write_text('{}')   # pinned: a v0.5.0 profile
        before = self.config_bytes()
        with self.assertRaisesRegex(dispatch.ImportOffered, '--from .*lepton-compat-data'):
            self.prepare()
        self.assertEqual(self.config_bytes(), before)
        self.assertFalse(self.profile.exists())
        self.assertEqual((old / 'baked/save').read_bytes(), b'legacy data')


class RetireRegistrationTests(unittest.TestCase):
    def test_duplicates_retire_without_touching_versioned_bundles_or_unknown_files(self):
        import lepton_legacy_tools as legacy
        with tempfile.TemporaryDirectory() as tmp:
            tools = Path(tmp)
            def registration(path, tool):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('"compatibilitytools" { "compat_tools" { "' + tool +
                                '" { "install_path" "." "display_name" "test" } } }')
            for name in ('Leptron', 'Leptron-copy'):
                registration(tools / name / 'compatibilitytool.vdf', 'lepton_leptron')
                (tools / name / 'unknown-save').write_bytes(b'keep')
            registration(tools / 'old.vdf', 'lepton_leptron')
            (tools / 'old.vdf.retired').symlink_to(tools / 'missing-unknown-file')
            registration(tools / 'development.vdf', 'lepton_x86_64_dev')
            registration(tools / 'version/compatibilitytool.vdf', 'lepton_version')
            (tools / 'version/BUNDLE.json').write_text('{}')
            registration(tools / 'ambiguous/compatibilitytool.vdf', 'lepton_leptron')
            (tools / 'ambiguous/BUNDLE.json').write_text('{}')
            (tools / 'linked').symlink_to(tools / 'version', target_is_directory=True)
            self.assertEqual(len(legacy.cleanup(tools)), 4)
            self.assertEqual(legacy.cleanup(tools), [])
            self.assertTrue((tools / 'old.vdf.retired').is_symlink())
            self.assertTrue((tools / 'old.vdf.retired.1').is_file())
            self.assertTrue((tools / 'version/compatibilitytool.vdf').is_file())
            self.assertTrue((tools / 'ambiguous/compatibilitytool.vdf').is_file())
            self.assertTrue((tools / 'linked').is_symlink())
            for name in ('Leptron', 'Leptron-copy'):
                self.assertFalse((tools / name / 'compatibilitytool.vdf').exists())
                self.assertTrue((tools / name / 'compatibilitytool.vdf.retired').exists())
                self.assertEqual((tools / name / 'unknown-save').read_bytes(), b'keep')


if __name__ == "__main__":
    unittest.main()
