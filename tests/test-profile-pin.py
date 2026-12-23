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

    def run_pin(self, *extra):
        return subprocess.run([sys.executable, '-I', str(PIN), str(self.profile), '--rootfs', str(self.rootfs),
                               '--sysbake', str(self.sysbake), *extra], env=self.env, capture_output=True, text=True,
                              timeout=120)

    def test_library_profile_keeps_its_base_in_the_library_store(self):
        root = self.work / 'Android_Library'
        self.profile = root / 'compatdata/com.example.game'
        (self.profile / 'baked').mkdir(parents=True)
        (self.profile / 'baked/lepton-runtime-fingerprint').write_text(self.legacy_fingerprint() + '\n')
        result = self.run_pin('--library-root', str(root))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('kept in the library', result.stdout)
        data = json.loads((self.profile / 'baked/profile.json').read_text())
        self.assertEqual(data['base']['store'], 'library')
        self.assertFalse((self.profile / 'lepton-base').exists())
        runtime = self.runtime_module()
        found = runtime.check_base(runtime.library_base_store(root), data['runtime']['base_id'], full=True)
        self.assertEqual(found['status'], 'ok')
        # What Lepton v0.5.0's migration looks for (lepton_migrate.plan).
        self.assertIsNotNone(runtime.stored_base(data['runtime']['base_id'], root))
        self.assertEqual(runtime.base_store_of(self.profile, data, str(root), managed=True),
                         (root / '.lepton/bases', 'library'))

    def test_profile_outside_the_library_folder_keeps_its_own_base(self):
        (self.profile / 'baked/lepton-runtime-fingerprint').write_text(self.legacy_fingerprint() + '\n')
        result = self.run_pin('--library-root', str(self.work / 'Android_Library'))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((self.profile / 'baked/profile.json').read_text())['base']['store'], 'profile')
        self.assertTrue((self.profile / 'lepton-base').is_dir())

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
        self.assertEqual(data['base']['store'], 'profile')
        base = self.profile / 'lepton-base' / data['runtime']['base_id']
        self.assertEqual((base / 'sysbake/system/packages.xml').read_text(), '<packages/>\n')
        record = json.loads((base / 'base.json').read_text())
        self.assertEqual(record['base_id'], data['runtime']['base_id'])
        self.assertEqual(record['source']['tool_id'], 'lepton_test_tool')
        before = (self.profile / 'baked/profile.json').read_bytes()
        again = self.run_pin()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('already recorded', again.stdout)
        self.assertEqual((self.profile / 'baked/profile.json').read_bytes(), before)

    def runtime_module(self):
        sys.path.insert(0, str(PIN_DIR))
        try:
            import lepton_runtime
        finally:
            sys.path.remove(str(PIN_DIR))
        return lepton_runtime

    def test_kept_base_is_the_profiles_own_for_lepton_v050(self):
        (self.profile / 'baked/lepton-runtime-fingerprint').write_text(self.legacy_fingerprint() + '\n')
        self.assertEqual(self.run_pin().returncode, 0)
        runtime = self.runtime_module()
        data = runtime.read_profile(self.profile)
        pin = runtime.profile_pin(self.profile)
        self.assertTrue(runtime.base_preserved(self.profile, pin))
        store, kind = runtime.base_store_of(self.profile, data)
        self.assertEqual((store, kind), (self.profile / 'lepton-base', 'profile'))
        self.assertEqual(runtime.check_base(store, pin['base_id'], full=True)['status'], 'ok')
        # The tool's base can go: the profile no longer depends on it.
        import shutil
        shutil.rmtree(self.sysbake)
        self.assertEqual(runtime.check_base(store, pin['base_id'], full=True)['status'], 'ok')

    def test_reset_profile_reuses_its_kept_base(self):
        (self.profile / 'baked/lepton-runtime-fingerprint').write_text(self.legacy_fingerprint() + '\n')
        self.assertEqual(self.run_pin().returncode, 0)
        base = next((self.profile / 'lepton-base').glob('[0-9a-f]*'))
        stored = json.loads((base / 'base.json').read_text())['stored']
        (self.profile / 'baked/profile.json').unlink()  # what a v0.4.x reset leaves: the fingerprint only
        result = self.run_pin()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((base / 'base.json').read_text())['stored'], stored)
        self.assertEqual(sorted(p.name for p in (self.profile / 'lepton-base').iterdir() if p.name != '.locks'),
                         [base.name])

    def test_damaged_kept_base_writes_no_profile_json(self):
        (self.profile / 'baked/lepton-runtime-fingerprint').write_text(self.legacy_fingerprint() + '\n')
        self.assertEqual(self.run_pin().returncode, 0)
        base = next((self.profile / 'lepton-base').glob('[0-9a-f]*'))
        (base / 'sysbake/system/packages.xml').write_text('changed')
        (self.profile / 'baked/profile.json').unlink()
        result = self.run_pin()
        self.assertEqual(result.returncode, 1)
        self.assertIn('not recorded:', result.stderr)
        self.assertFalse((self.profile / 'baked/profile.json').exists())

    def test_profile_manager_owns_the_kept_base(self):
        sys.path.insert(0, str(ROOT / 'compat_tool/tools'))
        try:
            import android_profiles
        finally:
            sys.path.remove(str(ROOT / 'compat_tool/tools'))
        self.assertIn('lepton-base', android_profiles.OWNED)
        (self.profile / 'baked/lepton-runtime-fingerprint').write_text(self.legacy_fingerprint() + '\n')
        self.assertEqual(self.run_pin().returncode, 0)
        found = android_profiles.identify(self.profile)
        self.assertIn('lepton-base', found['owned'])
        self.assertNotIn('lepton-base', found['others'])
        self.assertTrue(found['identified'], found['problems'])
        text = (ROOT / 'compat_tool/tools/android_profiles.py').read_text()
        reset = text[text.index('def reset_actions('):]
        reset = reset[:reset.index('\ndef ', 1)]
        self.assertNotIn('lepton-base', reset, 'a reset keeps the kept base')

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
function lepton_managed_app() {{ return 1; }}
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

    def test_launcher_hook_names_the_library_for_a_library_launch(self):
        root = self.work / 'Android_Library'
        self.profile = root / 'compatdata/com.example.game'
        (self.profile / 'baked').mkdir(parents=True)
        (self.profile / 'baked/lepton-runtime-fingerprint').write_text(self.legacy_fingerprint() + '\n')
        script = f'''
set -euo pipefail
eval "$(sed -n '/^function lepton_pin_profile()/,/^}}/p' "{LIBLEPTON}")"
function println() {{ printf '%s\\n' "$*"; }}
function get_baked_app_data_dir() {{ printf '%s\\n' "{self.profile}/baked"; }}
function lepton_managed_app() {{ return 0; }}
LEPTON_LIBRARY_ROOT="{root}"
LEPTON_DIR="{self.compat}/liblepton"
mkdir -p "$LEPTON_DIR" "{self.compat}/tools"
ln -sfn "{PIN_DIR}" "{self.compat}/tools/profile-pin"
BAKED_SYSTEM_DATA_DIR="{self.sysbake}"
lepton_pin_profile
'''
        result = subprocess.run(['bash', '-c', script], env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('kept in the library', result.stdout)
        self.assertEqual(json.loads((self.profile / 'baked/profile.json').read_text())['base']['store'], 'library')
        self.assertTrue((root / '.lepton/bases').is_dir())


if __name__ == '__main__':
    unittest.main()
