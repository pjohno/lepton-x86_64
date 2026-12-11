#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The bundle installer in a terminal: where a new tool goes (with the real
paths), updating in place, the default tool for new applications, the
Leptron dispatcher and the closing summary. Nothing is asked without a
terminal or when options decide; scripts keep their behaviour.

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
DEFAULT_Q = 'the default for new applications? [Y/n]'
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
        return self.home / '.local/share/lepton_test2'

    def app_default(self):
        path = self.config / 'standalone-tool.json'
        return json.loads(path.read_text()).get('tool_id') if path.exists() else None

    # Location --------------------------------------------------------------

    def test_location_choice_shows_real_paths_and_installs_into_steam(self):
        out = self.terminal(answers=[(r'Choose 1 or 2', '2'), (r'dispatcher', 'n')])
        self.assertIn(LOCATION, out)
        self.assertIn(f'1. Local user folder (recommended): {self.dest}', out)
        self.assertIn(f"2. Steam's compatibility tools folder: {self.steam_tools / 'lepton_test'}", out)
        self.assertTrue((self.steam_tools / 'lepton_test/compatibilitytool.vdf').is_file())
        self.assertFalse(self.dest.exists())
        self.assertIn('Default for new applications: yes', out)

    def test_enter_chooses_the_local_folder(self):
        out = self.terminal(answers=[(r'Choose 1 or 2', ''), (r'dispatcher', 'n')])
        self.assertTrue((self.dest / 'compat_tool').is_dir())
        self.assertTrue((self.steam_tools / 'lepton_test.vdf').is_file(), 'Steam still finds it')
        self.assertIn(f'Directory:        {self.dest}', out)

    def test_options_and_non_interactive_ask_nothing(self):
        # --local decides the location only; the other questions remain.
        out = self.terminal('--local', answers=[(r'dispatcher', 'n')])
        self.assertNotIn(LOCATION, out)
        shutil.rmtree(self.dest)
        out = self.terminal('--non-interactive')
        self.assertNotIn(LOCATION, out)
        self.assertNotIn(DISPATCHER_Q, out)
        shutil.rmtree(self.dest)
        (self.steam_tools / 'lepton_test.vdf').unlink()  # as removing the install does
        out = self.terminal('--steam-compat', '--no-dispatcher')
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
        self.assertTrue(self.dest.is_dir())

    def test_an_update_keeps_the_location(self):
        self.terminal(answers=[(r'Choose 1 or 2', '2'), (r'dispatcher', 'n')])
        out = self.terminal(answers=[(UPDATE_Q, ''), (r'dispatcher', 'n')])
        self.assertIn(f"is already installed in {self.steam_tools / 'lepton_test'}", out)
        self.assertTrue((self.steam_tools / 'lepton_test/compatibilitytool.vdf').is_file())
        self.assertFalse(self.dest.exists())
        self.assertNotIn(DEFAULT_Q, out)  # not a new tool
        # Declining changes nothing.
        out = self.terminal(answers=[(UPDATE_Q, 'n')], success=False)
        self.assertIn('nothing was changed', out)
        # Scripts: --replace keeps it there too.
        self.install('--replace')
        self.assertTrue((self.steam_tools / 'lepton_test/compatibilitytool.vdf').is_file())
        self.assertFalse(self.dest.exists())

    # Default for new applications -----------------------------------------

    def test_first_tool_is_the_default_and_a_second_is_offered(self):
        out = self.install('--no-dispatcher')
        self.assertIn('lepton_test is the default for new applications (the only Lepton compatibility tool)', out)
        second = self.second_bundle()
        out = self.terminal('--local', '--no-dispatcher', answers=[(DEFAULT_Q.replace('?', r'\?').replace('[', r'\[')
                                                                      .replace(']', r'\]'), 'n')])
        self.assertIn('New applications currently start on lepton_test.', out)
        self.assertIn('does not move applications you already have', out)
        self.assertEqual(self.app_default(), 'lepton_test', 'keeping the default holds after a newer tool')
        self.assertIn('Default for new applications: no (lepton_test)', out)
        self.assertTrue(second.is_dir())

    def test_yes_makes_the_new_tool_the_default(self):
        self.install('--no-dispatcher')
        self.second_bundle()
        out = self.terminal('--local', '--no-dispatcher', answers=[(r'default for new applications', '')])
        self.assertEqual(self.app_default(), 'lepton_test2')
        self.assertIn('existing applications keep their tool', out)
        self.assertIn('Default for new applications: yes', out)

    def test_scripts_choose_with_options_or_keep_behaviour(self):
        self.install()
        self.second_bundle()
        out = self.install('--new')
        self.assertIsNone(self.app_default(), 'no option, no terminal: unchanged as before')
        self.assertNotIn(DEFAULT_Q, out)
        shutil.rmtree(self.home / '.local/share/lepton_test2')
        self.install('--new', '--make-default')
        self.assertEqual(self.app_default(), 'lepton_test2')

    # Dispatcher ------------------------------------------------------------

    def test_dispatcher_is_offered_once_and_never_duplicated(self):
        out = self.terminal('--local', answers=[(r'Install the Leptron dispatcher', '')])
        self.assertIn('Leptron dispatcher installed', out)
        self.assertIn('Steam lists it as Leptron when it next starts', out)
        registrations = [p for p in self.steam_tools.rglob('compatibilitytool.vdf') if 'lepton_leptron' in p.read_text()]
        self.assertEqual(len(registrations), 1)
        # Again: already there, not asked, not duplicated.
        out = self.terminal(answers=[(UPDATE_Q, '')])
        self.assertIn('Leptron dispatcher: already installed (version', out)
        registrations = [p for p in self.steam_tools.rglob('compatibilitytool.vdf') if 'lepton_leptron' in p.read_text()]
        self.assertEqual(len(registrations), 1)

    def test_dispatcher_options_and_steam_running(self):
        fixture.write(self.bin / 'pgrep', '#!/bin/sh\nexit 0\n', True)  # Steam is running
        out = self.install('--dispatcher')
        self.assertIn('Leptron dispatcher installed; restart Steam to see it', out)
        self.assertIn('restart Steam to see it (Steam menu > Exit, then start Steam again)', out)
        self.assertTrue((self.steam_tools / 'Leptron/dispatcher.json').is_file())

    def test_dispatcher_is_independent_of_the_location(self):
        self.install('--steam-compat', '--dispatcher')
        self.assertTrue((self.steam_tools / 'Leptron/dispatcher.json').is_file())
        self.assertTrue((self.steam_tools / 'lepton_test/compatibilitytool.vdf').is_file())

    # Summary ---------------------------------------------------------------

    def test_summary(self):
        out = self.install('--no-dispatcher')
        summary = out[out.index('Installed Lepton compatibility tool'):]
        for line in ('Tool ID:          lepton_test', f'Directory:        {self.dest}',
                     'Android build:    user;', 'ARM64 translator:', 'Optional parts:   none',
                     'Default for new applications: yes',
                     f"Steam:            registered as lepton_test ({self.steam_tools / 'lepton_test.vdf'})",
                     'Leptron dispatcher: not installed (add it later with: leptron dispatcher install)',
                     'leptron install GAME.apk', 'leptron run PACKAGE', 'leptron add-to-steam PACKAGE'):
            self.assertIn(line, summary)


# Only this file's tests: the fixture's own run in test-install-profiles.py.
for _name in dir(fixture.InstallProfiles):
    if _name.startswith('test_'):
        setattr(InstallerUsability, _name, None)


if __name__ == '__main__':
    unittest.main()
