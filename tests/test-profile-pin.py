#!/usr/bin/env python3
"""v0.4.4 bridge: the launcher records a validated profile for Lepton v0.5.0
(compat_tool/tools/profile-pin), and only then."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PIN_DIR = ROOT / 'compat_tool/tools/profile-pin'
PIN = PIN_DIR / 'lepton_profile_pin.py'
LIBLEPTON = ROOT / 'compat_tool/liblepton/liblepton.sh'


class ProfilePin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        tool = self.work / 'lepton_test_tool'
        self.compat = tool / 'compat_tool'
        self.rootfs = self.compat / 'images/rootfs'
        self.sysbake = self.compat / 'sysbake'
        for path, text in ((self.rootfs / 'system/build.prop', 'ro.build.id=test\n'),
                           (self.rootfs / 'vendor/build.prop', 'ro.vendor=test\n'),
                           (self.rootfs / 'system/framework/services.jar', 'jar'),
                           (self.sysbake / 'system/packages.xml', '<packages/>\n')):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        (tool / 'BUNDLE.json').write_text(json.dumps({'tool_id': 'lepton_test_tool', 'display_name': 'Test tool'}))
        self.profile = self.work / 'profile'
        (self.profile / 'baked').mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.work / 'home'), XDG_CACHE_HOME=str(self.work / 'cache'),
                        XDG_DATA_HOME=str(self.work / 'data'))

    def tearDown(self):
        self.tmp.cleanup()

    def legacy_fingerprint(self):
        digest = hashlib.sha256()
        for path in (self.rootfs / 'system/build.prop', self.rootfs / 'vendor/build.prop',
                     self.rootfs / 'system/framework/services.jar', self.sysbake / 'system/packages.xml'):
            digest.update(path.read_bytes())
        return digest.hexdigest()

    def run_pin(self):
        return subprocess.run([sys.executable, '-I', str(PIN), str(self.profile), '--rootfs', str(self.rootfs),
                               '--sysbake', str(self.sysbake)], env=self.env, capture_output=True, text=True,
                              timeout=120)

    def test_matching_profile_is_recorded_once(self):
        (self.profile / 'baked/lepton-runtime-fingerprint').write_text(self.legacy_fingerprint() + '\n')
        result = self.run_pin()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('recorded (image ', result.stdout)
        data = json.loads((self.profile / 'baked/profile.json').read_text())
        self.assertEqual(data['state'], 'ready')
        self.assertEqual(data['runtime']['legacy_fingerprint'], self.legacy_fingerprint())
        self.assertEqual(data['tool_hint']['tool_id'], 'lepton_test_tool')
        self.assertEqual([row['event'] for row in data['history']], ['pinned by v0.4.4'])
        self.assertEqual(data['app'], {'package': None, 'library_id': None})
        self.assertFalse((self.profile / 'lepton-base').exists(), 'the bridge copies no base')
        before = (self.profile / 'baked/profile.json').read_bytes()
        again = self.run_pin()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('already recorded', again.stdout)
        self.assertEqual((self.profile / 'baked/profile.json').read_bytes(), before)

    def test_mismatched_or_missing_fingerprint_writes_nothing(self):
        for stored in ('0' * 64 + '\n', None):
            fingerprint = self.profile / 'baked/lepton-runtime-fingerprint'
            if stored is None:
                fingerprint.unlink()
            else:
                fingerprint.write_text(stored)
            with self.subTest(stored=stored):
                result = self.run_pin()
                self.assertEqual(result.returncode, 1)
                self.assertIn('not recorded:', result.stderr)
                self.assertFalse((self.profile / 'baked/profile.json').exists())

    def test_symlinked_baked_folder_is_refused(self):
        real = self.work / 'elsewhere'
        (self.profile / 'baked').rename(real)
        (self.profile / 'baked').symlink_to(real)
        result = self.run_pin()
        self.assertEqual(result.returncode, 1)
        self.assertFalse((real / 'profile.json').exists())

    def test_fingerprint_name_matches_the_launcher(self):
        sys.path.insert(0, str(PIN_DIR))
        try:
            import lepton_runtime
        finally:
            sys.path.remove(str(PIN_DIR))
        launcher = LIBLEPTON.read_text()
        self.assertIn(lepton_runtime.FINGERPRINT, launcher)

    def test_launcher_pins_only_after_validation_or_creation(self):
        text = LIBLEPTON.read_text()
        body = text[text.index('function check_kept_app_data()'):]
        body = body[:body.index('\nfunction ', 1)]
        self.assertEqual(body.count('lepton_pin_profile'), 2)
        validated = body.index('println "Existing profile validated for reuse"')
        self.assertLess(validated, body.index('lepton_pin_profile'))
        created = body.index('lepton_managed_profile "$DIR" new || return 1')
        self.assertLess(created, body.rindex('lepton_pin_profile'))

    def test_launcher_hook_only_warns_when_recording_fails(self):
        script = f'''
set -euo pipefail
eval "$(sed -n '/^function lepton_pin_profile()/,/^}}/p' "{LIBLEPTON}")"
function println() {{ printf '%s\\n' "$*"; }}
function get_baked_app_data_dir() {{ printf '%s\\n' "{self.profile}/baked"; }}
LEPTON_DIR="{self.compat}/liblepton"
mkdir -p "$LEPTON_DIR" "{self.compat}/tools"
ln -s "{PIN_DIR}" "{self.compat}/tools/profile-pin"
BAKED_SYSTEM_DATA_DIR="{self.sysbake}"
lepton_pin_profile
echo "status=$?"
'''
        result = subprocess.run(['bash', '-c', script], env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('status=0', result.stdout)
        self.assertIn('WARNING: profile not recorded for Lepton v0.5.0', result.stderr)
        self.assertFalse((self.profile / 'baked/profile.json').exists())
        (self.profile / 'baked/lepton-runtime-fingerprint').write_text(self.legacy_fingerprint() + '\n')
        result = subprocess.run(['bash', '-c', script.replace('ln -s', 'ln -sfn')], env=self.env,
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Profile for Lepton v0.5.0: recorded', result.stdout)
        self.assertTrue((self.profile / 'baked/profile.json').is_file())


if __name__ == '__main__':
    unittest.main()
