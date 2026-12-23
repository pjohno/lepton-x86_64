#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Destination-independent tool layout, with real installers and fake host tools.

No Android, Steam client, downloads or live installations are used.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('install_fixture', ROOT / 'tests/test-install-profiles.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


def tree(root):
    """Compare names, types, modes, symlink targets and every file's bytes."""
    result = {}
    for parent, dirs, files in os.walk(root, followlinks=False):
        for name in sorted(dirs + files):
            path = Path(parent) / name
            mode = path.lstat().st_mode
            value = os.readlink(path) if stat.S_ISLNK(mode) else (
                hashlib.sha256(path.read_bytes()).hexdigest() if stat.S_ISREG(mode) else '')
            result[str(path.relative_to(root))] = (stat.S_IFMT(mode), stat.S_IMODE(mode), value)
    return result


class RuntimeLayoutTests(unittest.TestCase):
    def install_fixture(self, steam=False, without_steam=False):
        case = fixture.InstallProfiles()
        case.setUp()
        self.addCleanup(case.doCleanups)
        shutil.copy2(ROOT / 'compat_tool/toolmanifest.vdf', case.payload / 'compat_tool/toolmanifest.vdf')
        manifest = case.payload / 'compat_tool/toolmanifest.vdf'
        manifest.write_text(manifest.read_text().replace('/lepton %verb%', '/lepton-x86_64-entry %verb%'))
        # Cover symlinks and non-default permissions as well as ordinary files.
        (case.payload / 'tools/payload-link').symlink_to('platform-tools/adb')
        fixture.write(case.payload / 'tools/private-data', 'payload', executable=True)
        (case.payload / 'tools/private-data').chmod(0o700)
        case.pack()
        if without_steam:
            shutil.rmtree(case.home / '.local/share/Steam')
        args = ['--steam-compat'] if steam else ['--local']
        case.install(*args)
        dest = case.home / ('.local/share/Steam/compatibilitytools.d/lepton_test' if steam
                            else '.local/share/lepton/compatibilitytools.d/lepton_test')
        return case, dest

    def test_identical_installed_trees_in_both_destinations(self):
        local, local_root = self.install_fixture()
        steam, steam_root = self.install_fixture(steam=True)
        a, b = tree(local_root), tree(steam_root)
        # The installation record differs only in when it was made.
        seals = [json.loads((root / 'compat_tool/.lepton-runtime-seal.json').read_text())
                 for root in (local_root, steam_root)]
        for seal in seals:
            seal.pop('sealed')
        self.assertEqual(seals[0], seals[1])
        for record in (a, b):
            record.pop('compat_tool/.lepton-runtime-seal.json')
            # The identity kept in the tool names where it is installed.
            record.pop('compat_tool/.lepton-runtime-identity.json')
        self.assertEqual(set(a), set(b), 'location must not add/remove tool files')
        self.assertEqual(a, b, 'contents, modes and symlink targets must match too')
        for root in (local_root, steam_root):
            self.assertIn('"install_path" "."', (root / 'compatibilitytool.vdf').read_text())
            self.assertEqual((root / 'toolmanifest.vdf').read_bytes(),
                             (root / 'compat_tool/toolmanifest.vdf').read_bytes())
            self.assertTrue(os.access(root / 'lepton-x86_64-entry', os.X_OK))
        # External registration alone is specific to a local install with Steam.
        external = local.home / '.local/share/Steam/compatibilitytools.d/lepton_test.vdf'
        self.assertIn('"install_path" "' + str(local_root) + '"', external.read_text())
        self.assertFalse((steam_root.parent / 'lepton_test.vdf').exists())

    def test_no_steam_still_has_canonical_layout_and_valid_discovery(self):
        case, root = self.install_fixture(without_steam=True)
        self.assert_valid_discovery(case, root)
        self.assertFalse((case.home / '.local/share/Steam').exists())

    def assert_valid_discovery(self, case, root):
        self.assertTrue((root / 'compatibilitytool.vdf').is_file())
        result = subprocess.run(['python3', '-B', '-c',
            'import json,runpy,sys;from pathlib import Path;'
            'sys.path.insert(0,str(Path(sys.argv[1]).parent));'
            'm=runpy.run_path(sys.argv[1]);'
            'print(json.dumps(m["valid_installs"](read_only=True)))',
            str(root / 'compat_tool/tools/lepton-manage-installs')],
            env=case.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([e['id'] for e in json.loads(result.stdout)], ['lepton_test'])
        self.assertEqual(json.loads(result.stdout)[0]['tool_layout'], 'self-contained')

    def test_standalone_discovery_without_env_survives_steam_installation(self):
        case, root = self.install_fixture(without_steam=True)
        (case.home / '.config/lepton-x86_64/lepton_test.env').unlink()
        self.assert_valid_discovery(case, root)
        # Installing Steam later does not invalidate an unregistered standalone tool.
        (case.home / '.local/share/Steam').mkdir()
        self.assert_valid_discovery(case, root)

    def test_root_entry_execs_identical_arguments_at_either_location(self):
        for steam in (False, True):
            with self.subTest(steam=steam):
                case, root = self.install_fixture(steam=steam)
                entry = root / 'compat_tool/lepton-x86_64-entry'
                entry.write_text('#!/usr/bin/env python3\nimport json,os,sys\n'
                                 'print(json.dumps([os.getpid(),sys.argv[1:]]))\n')
                args = ['waitforexitandrun', '--', '/games/a b.apk', '', '--option=$literal']
                proc = subprocess.Popen([str(root / 'lepton-x86_64-entry'), *args],
                                        env=case.env, stdout=subprocess.PIPE, text=True)
                output = proc.communicate()[0]
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(json.loads(output), [proc.pid, args])


if __name__ == '__main__':
    unittest.main()
