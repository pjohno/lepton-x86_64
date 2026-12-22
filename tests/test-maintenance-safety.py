#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Install removal and conservative cleanup safeguards, using disposable fixtures."""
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
import lepton_steam as steam
import android_profiles as profiles
import lepton_host as host


class SafetyTests(unittest.TestCase):
    install = fixtures.InstallCase.install

    def setUp(self):
        fixtures.InstallCase.setUp(self)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(host, 'launcher_lock', contextlib.nullcontext))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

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
        with patch.object(host, 'mount_points', return_value=({str(self.a / 'nested')}, True)):
            with self.assertRaisesRegex(profiles.Refused, 'mounted'):
                cleanup.guard(self.a, identity)
        with patch.object(host, 'mount_points', return_value=(set(), True)):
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
