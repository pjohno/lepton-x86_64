#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Shortcut repair races and conservative cleanup, using disposable fixtures."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('maintenance_fixtures', REPO / 'tests/test-compat-maintenance.py')
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)
import lepton_clean_slate as cleanup
import lepton_tool_health as health
import lepton_steam as steam
import android_profiles as profiles


class SafetyTests(unittest.TestCase):
    install = fixtures.InstallCase.install

    def setUp(self):
        fixtures.InstallCase.setUp(self)
        self.config = self.steam / 'config/config.vdf'
        self.config.parent.mkdir()
        self.config.write_text('"CompatToolMapping" { "3000000001" { "name" "lepton_missing" } "456" { "name" "proton_experimental" } }')
        self.vdf = self.steam / 'userdata/1/config/shortcuts.vdf'
        self.vdf.parent.mkdir(parents=True)
        self.vdf.write_bytes(b'shortcut fixture snapshot')
        self.target = self.home / 'google-play.lepton-launch'
        self.target.write_text('package=com.android.vending')
        self.shortcut = dict(appid=3000000001, user='1', name='Google Play', exe=str(self.target),
                             vdf=str(self.vdf), launch_options='')
        self.entry = self.manager.lookup(self.manager.discover(), 'lepton_b')
        self.entry['capabilities']['gapps'] = True
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(steam, 'manage_module', return_value=self.manager))
        self.stack.enter_context(patch.object(self.manager, 'select_tool', return_value=self.entry))
        self.stack.enter_context(patch.object(steam, 'all_shortcuts', return_value=([self.shortcut], True)))
        self.stack.enter_context(patch.object(steam, 'google_play_target', return_value=self.target))
        self.stack.enter_context(patch.object(steam, 'steam_running', return_value=False))
        self.stack.enter_context(patch.object(profiles, 'launcher_lock', contextlib.nullcontext))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def test_repair_backs_up_and_preserves_unrelated_mapping_and_profile(self):
        before = self.config.read_bytes()
        persistent = self.home / 'profile-data'
        persistent.write_bytes(b'saves')
        health.change_shortcut(3000000001, 'lepton_b', None, yes=True)
        self.assertEqual(self.config.with_name('config.vdf.leptron-backup').read_bytes(), before)
        self.assertIn('"456" { "name" "proton_experimental" }', self.config.read_text())
        self.assertIn('lepton_b', self.config.read_text())
        self.assertEqual(self.vdf.read_bytes(), b'shortcut fixture snapshot')
        self.assertEqual(persistent.read_bytes(), b'saves')

    def test_library_shortcut_switches_to_the_installed_dispatcher_only(self):
        import android_library as lib
        import lepton_dispatch as dispatch
        library = self.home / 'Android_Library'
        (library / 'org.example.game').mkdir(parents=True)
        game = library / 'org.example.game/game.apk'
        game.write_text('apk')
        self.shortcut['exe'] = f'"{game}"'
        self.stack.enter_context(patch.object(lib, 'configured', return_value=(library, {})))
        before = self.config.read_bytes()
        with self.assertRaisesRegex(ValueError, 'leptron dispatcher install'):
            health.change_shortcut(3000000001, dispatch.TOOL_ID, None, yes=True)
        self.assertEqual(self.config.read_bytes(), before)
        tools = self.manager.compat_tools_dir(create=True)
        dispatch.install(tools)
        health.change_shortcut(3000000001, dispatch.TOOL_ID, None, yes=True)
        self.assertIn('"name" "lepton_leptron"', self.config.read_text())
        self.assertIn('"456" { "name" "proton_experimental" }', self.config.read_text())
        audit = health.registrations(self.manager)
        self.assertEqual([r['problems'] for r in audit if r['id'] == dispatch.TOOL_ID], [[]])

    def test_google_play_is_not_switched_to_the_dispatcher(self):
        import lepton_dispatch as dispatch
        dispatch.install(self.manager.compat_tools_dir(create=True))
        before = self.config.read_bytes()
        with self.assertRaisesRegex(ValueError, 'Google Play requires'):
            health.change_shortcut(3000000001, dispatch.TOOL_ID, None, yes=True)
        self.assertEqual(self.config.read_bytes(), before)

    def test_change_during_confirmation_refuses_without_overwriting(self):
        def change(_):
            self.config.write_text('Steam changed this after the plan')
            return 'y'
        with patch.object(health.os, 'isatty', return_value=True), patch('builtins.input', side_effect=change):
            with self.assertRaisesRegex(ValueError, 'Steam files changed'):
                health.change_shortcut(3000000001, 'lepton_b', None)
        self.assertEqual(self.config.read_text(), 'Steam changed this after the plan')
        self.assertFalse(self.config.with_name('config.vdf.leptron-backup').exists())

    def test_cancellation_dry_run_and_store_game_are_preserved(self):
        before = self.config.read_bytes()
        health.change_shortcut(3000000001, 'lepton_b', None, dry_run=True)
        with patch.object(health.os, 'isatty', return_value=False), self.assertRaisesRegex(ValueError, 'Cancelled'):
            health.change_shortcut(3000000001, 'lepton_b', None)
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            health.change_shortcut(456, 'lepton_b', None, yes=True)
        self.assertEqual(self.config.read_bytes(), before)

    def test_active_steam_and_legacy_launch_options_refused(self):
        for active, options, message in ((True, '', 'Exit Steam'), (False, 'lepton-gamescope-bridge', 'Legacy')):
            self.shortcut['launch_options'] = options
            before = self.config.read_bytes()
            with patch.object(steam, 'steam_running', return_value=active), self.assertRaisesRegex(ValueError, message):
                health.change_shortcut(3000000001, 'lepton_b', None, yes=True)
            self.assertEqual(before, self.config.read_bytes())

    def test_install_removal_refuses_changed_confirmed_plan(self):
        entry = self.manager.lookup(self.manager.discover(), 'lepton_a')
        snapshot = self.manager.removal_snapshot([entry])
        moved = self.a.with_name('preserved-original')
        self.a.rename(moved)
        self.a.mkdir()
        (self.a / 'compat_tool/liblepton').mkdir(parents=True)
        (self.a / 'compat_tool/lepton').touch()
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.manager.remove([str(self.a)], True, snapshot)
        self.assertTrue(moved.exists())
        self.assertTrue(self.a.exists())

    def test_cleanup_identity_mount_library_and_symlink_safeguards(self):
        identity = cleanup.identity(self.a)
        with patch.object(profiles, 'mount_points', return_value=({str(self.a / 'nested')}, True)):
            with self.assertRaisesRegex(profiles.Refused, 'mounted'):
                cleanup.guard(self.a, identity)
        with patch.object(profiles, 'mount_points', return_value=(set(), True)):
            marker = self.a / '.lepton-library.json'
            marker.write_text('{}')
            with self.assertRaisesRegex(profiles.Refused, 'Library'):
                cleanup.guard(self.a, cleanup.identity(self.a))
            marker.unlink()
            original = self.a.with_name('moved')
            self.a.rename(original)
            self.a.mkdir()
            with self.assertRaisesRegex(profiles.Refused, 'changed'):
                cleanup.guard(self.a, identity)
        unknown = self.home / 'lepton-unknown.tar.gz'
        unknown.write_text('original download')
        self.assertEqual(cleanup.identify([unknown]), [])
        linked = self.home / 'linked-install'
        linked.symlink_to(self.b, target_is_directory=True)
        self.assertEqual(cleanup.identify([linked]), [])


if __name__ == '__main__':
    unittest.main()
