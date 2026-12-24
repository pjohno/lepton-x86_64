#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Install removal safeguards, using disposable fixtures."""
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


if __name__ == '__main__':
    unittest.main()
