#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The bundle installer in a terminal: where a new tool goes (with the real
paths), updating in place, no default tool (each game is given its tool
when it is installed) and the closing summary. Nothing is asked without a
terminal or when options decide. New installs prefer supported Steam.

Uses the tiny bundle of test-install-profiles.py with the real installer,
installation manager and Python modules; the terminal is a real pty.
"""
import importlib.util
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'compat_tool/tools'
spec = importlib.util.spec_from_file_location('install_fixture', ROOT / 'tests/test-install-profiles.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)

LOCATION = 'Where should the Lepton compatibility tool'
DISPATCHER_Q = 'Install the Leptron dispatcher in Steam? [Y/n]'
UPDATE_Q = 'Update it there?'


class InstallerUsability(fixture.InstallProfiles):
    def setUp(self):
        super().setUp()
        # The real modules the installer's questions and summary use.
        for path in TOOLS.glob('*.py'):
            shutil.copy2(path, self.payload / 'compat_tool/tools' / path.name)
        shutil.copy2(TOOLS / 'leptron', self.payload / 'compat_tool/tools/leptron')
        fixture.write(self.payload / 'compat_tool/toolmanifest.vdf',
                      '"manifest"\n{\n  "commandline" "/lepton-x86_64-entry %verb%"\n}\n')
        fixture.write(self.payload / 'compat_tool/images/rootfs/system/build.prop', 'ro.build.type=user\n')
        self.pack()
        self.steam_tools = self.home / '.local/share/Steam/compatibilitytools.d'
        self.config = self.home / '.config/lepton-x86_64'

    # Running ---------------------------------------------------------------

    def terminal(self, *args, answers=(), success=True, timeout=180):
        """Runs the installer on a pty. ANSWERS: (pattern, reply) in the order
        the questions come; an unexpected question fails the test."""
        argv = ['bash', str(self.installer), '--allow-non-amd', '--adb-zip', str(self.work / 'adb.zip'), *args]
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.transfer)
            os.execvpe('bash', argv, self.env)
        replies, out, pending = list(answers), b'', b''
        deadline = time.time() + timeout
        try:
            while time.time() < deadline:
                ready, _, _ = select.select([fd], [], [], 0.5)
                if not ready:
                    text = pending.decode(errors='replace')
                    if re.search(r'(\?|\]:?) $', text):  # waiting at a question
                        if not replies or not re.search(replies[0][0], text):
                            os.kill(pid, 9)
                            self.fail('Unexpected question:\n' + out.decode(errors='replace')[-2000:])
                        os.write(fd, (replies.pop(0)[1] + '\n').encode())
                        pending = b''
                    continue
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                out += data
                pending += data
        finally:
            _, status = os.waitpid(pid, 0)
        text = out.decode(errors='replace').replace('\r\n', '\n')
        code = os.waitstatus_to_exitcode(status)
        self.assertEqual(replies, [], 'questions not asked:\n' + text[-3000:])
        if success:
            self.assertEqual(code, 0, text[-3000:])
        else:
            self.assertNotEqual(code, 0, text[-3000:])
        return text

    def second_bundle(self):
        """The same fixture as another tool, as a later version would be."""
        meta = json.loads((self.payload / 'BUNDLE.json').read_text())
        meta.update(tool_id='lepton_test2', display_name='Lepton Test 2', install_directory='lepton_test2',
                    bundle_id='test2')
        (self.payload / 'BUNDLE.json').write_text(json.dumps(meta))
        self.pack()
        return self.home / '.local/share/lepton/compatibilitytools.d/lepton_test2'

    def no_default(self, out):
        self.assertNotIn('default for new applications', out.lower())
        self.assertFalse((self.config / 'standalone-tool.json').exists())

    # Location --------------------------------------------------------------

    def test_location_choice_shows_real_paths_and_installs_into_steam(self):
        out = self.terminal(answers=[(r'Choose 1 or 2', '')])
        self.assertIn(LOCATION, out)
        self.assertIn(f"1. Lepton's own folder: {self.standalone}", out)
        self.assertIn(f"2. Steam's compatibility tools folder (recommended): {self.steam_tools / 'lepton_test'}", out)
        self.assertTrue((self.steam_tools / 'lepton_test/compatibilitytool.vdf').is_file())
        self.assertFalse(self.standalone.exists())
        self.no_default(out)

    def test_explicit_local_choice(self):
        out = self.terminal(answers=[(r'Choose 1 or 2', '1')])
        self.assertTrue((self.standalone / 'compat_tool').is_dir())
        self.assertTrue((self.steam_tools / 'lepton_test.vdf').is_file(), 'Steam still finds it')
        self.assertIn(f'Directory:        {self.standalone}', out)

    def test_options_and_non_interactive_ask_nothing(self):
        # --local decides the location only; the other questions remain.
        out = self.terminal('--local', answers=[])
        self.assertNotIn(LOCATION, out)
        shutil.rmtree(self.standalone)
        (self.steam_tools / 'lepton_test.vdf').unlink()
        out = self.terminal('--non-interactive')
        self.assertNotIn(LOCATION, out)
        self.assertNotIn(DISPATCHER_Q, out)
        shutil.rmtree(self.dest)
        out = self.terminal('--steam-compat')
        self.assertNotIn(LOCATION, out)
        self.assertTrue((self.steam_tools / 'lepton_test').is_dir())
        self.terminal('--local', '--steam-compat', success=False)

    def test_without_a_terminal_nothing_is_asked(self):
        out = self.install()
        self.assertNotIn(LOCATION, out)
        self.assertNotIn(DISPATCHER_Q, out)
        self.assertTrue(self.dest.is_dir())
        self.assertFalse((self.steam_tools / 'Leptron').exists())

    def test_without_steam_there_is_no_steam_choice(self):
        shutil.rmtree(self.home / '.local/share/Steam')
        out = self.terminal()
        self.assertNotIn(LOCATION, out)
        self.assertNotIn('dispatcher', out.lower().split('installed lepton compatibility tool')[0][-400:])
        self.assertIn('Steam:            not registered (Steam is not available', out)
        self.assertTrue(self.standalone.is_dir())

    def test_an_update_keeps_the_location(self):
        self.terminal(answers=[(r'Choose 1 or 2', '2')])
        out = self.terminal(answers=[(UPDATE_Q, '')])
        self.assertIn(f"is already installed in {self.steam_tools / 'lepton_test'}", out)
        self.assertTrue((self.steam_tools / 'lepton_test/compatibilitytool.vdf').is_file())
        self.assertFalse(self.standalone.exists())
        self.no_default(out)
        # Declining changes nothing.
        out = self.terminal(answers=[(UPDATE_Q, 'n')], success=False)
        self.assertIn('nothing was changed', out)
        # Scripts: --replace keeps it there too.
        self.install('--replace')
        self.assertTrue((self.steam_tools / 'lepton_test/compatibilitytool.vdf').is_file())
        self.assertFalse(self.standalone.exists())

    # No default tool -------------------------------------------------------

    def test_a_second_tool_asks_nothing_about_defaults(self):
        self.no_default(self.install())
        second = self.second_bundle()
        out = self.terminal('--local')
        self.no_default(out)
        self.assertTrue(second.is_dir())
        shutil.rmtree(second)
        (self.steam_tools / 'lepton_test2.vdf').unlink()
        self.no_default(self.install('--new'))
        self.assertTrue((self.steam_tools / 'lepton_test2/compatibilitytool.vdf').is_file())
        # The removed options are refused, not silently ignored.
        self.install('--new', '--make-default', success=False)

    def test_summary(self):
        out = self.install()
        summary = out[out.index('Installed Lepton compatibility tool'):]
        for line in ('Tool ID:          lepton_test', f'Directory:        {self.dest}',
                     'Android build:    user;', 'ARM64 translator:', 'Optional parts:   none',
                     f"Steam:            registered as lepton_test ({self.dest / 'compatibilitytool.vdf'})",
                     'leptron install GAME.apk', 'leptron run PACKAGE', 'leptron add-to-steam PACKAGE'):
            self.assertIn(line, summary)
        self.no_default(summary)

    def test_install_retires_duplicate_development_registrations_and_preserves_data(self):
        self.steam_tools.mkdir(parents=True, exist_ok=True)
        for name in ('Leptron', 'renamed-copy'):
            directory = self.steam_tools / name
            directory.mkdir()
            (directory / 'compatibilitytool.vdf').write_text(
                '"compatibilitytools" { "compat_tools" { "lepton_leptron" '
                '{ "install_path" "." } } }')
            (directory / 'unknown-file').write_bytes(b'keep this')
        old_version = self.steam_tools / 'lepton_v043.vdf'
        old_version.write_text('"compatibilitytools" { "compat_tools" { "lepton_v043" '
                               '{ "install_path" "/missing/version/compat_tool" } } }')
        before = old_version.read_bytes()
        out = self.install()
        self.assertIn('Retired obsolete Steam development registration', out)
        for name in ('Leptron', 'renamed-copy'):
            directory = self.steam_tools / name
            self.assertFalse((directory / 'compatibilitytool.vdf').exists())
            self.assertTrue((directory / 'compatibilitytool.vdf.retired').is_file())
            self.assertEqual((directory / 'unknown-file').read_bytes(), b'keep this')
        self.assertEqual(old_version.read_bytes(), before)
        self.assertTrue((self.dest / 'compatibilitytool.vdf').is_file())
        self.install('--replace')  # repeat cleanup is harmless

    def test_obsolete_dispatcher_options_are_rejected(self):
        for option in ('--dispatcher', '--no-dispatcher'):
            self.assertIn('Unknown option', self.install(option, success=False))


# Only this file's tests: the fixture's own run in test-install-profiles.py.
for _name in dir(fixture.InstallProfiles):
    if _name.startswith('test_'):
        setattr(InstallerUsability, _name, None)


if __name__ == '__main__':
    unittest.main()
