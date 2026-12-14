#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Runtime protection when tools are installed, replaced and removed
(Phase 3), with the real installer, installation manager and
lepton_runtime.py on a tiny fixture bundle and disposable profiles. No
Android, Podman or Steam client: profiles are pinned the way a launch pins
them (lepton_runtime.record_new)."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'compat_tool/tools'
sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location('install_fixture', ROOT / 'tests/test-install-profiles.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)

PACKAGE = 'org.example.game'


class RuntimeProtection(unittest.TestCase):
    # The installer fixture's set-up and helpers, without its own tests.
    install = fixture.InstallProfiles.install
    run_script = fixture.InstallProfiles.run_script
    pack = fixture.InstallProfiles.pack

    def setUp(self):
        fixture.InstallProfiles.setUp(self)
        self.env['XDG_CACHE_HOME'] = str(self.work / 'cache')
        self.env.pop('DISPLAY', None)
        self.env.pop('WAYLAND_DISPLAY', None)
        # The real bundle ships every module; the manager needs them to find profiles.
        for module in TOOLS.glob('*.py'):
            fixture.write(self.payload / 'compat_tool/tools' / module.name, module.read_text())
        self.pack()
        self.profile = self.home / '.local/share/lepton-compat-data' / PACKAGE

    def runtime(self, *args):
        result = subprocess.run([sys.executable, '-E', str(TOOLS / 'lepton_runtime.py'), *args], env=self.env,
                                capture_output=True, text=True)
        return result

    def pin_profile(self):
        """A profile with saved data, pinned to the installed tool, as its first launch leaves it."""
        (self.profile / 'baked/data_overlay/data').mkdir(parents=True)
        (self.profile / 'baked/data_overlay/data/save').write_text('progress')
        (self.profile / 'baked/lepton-managed.json').write_text(json.dumps(dict(schema_version=1, package=PACKAGE)))
        code = ('import sys,lepton_runtime as r;'
                'r.record_new(sys.argv[1], sys.argv[2] + "/compat_tool", package=sys.argv[3])')
        subprocess.run([sys.executable, '-c', code, str(self.profile), str(self.dest), PACKAGE],
                       env=dict(self.env, PYTHONPATH=str(TOOLS)), check=True)
        return json.loads((self.profile / 'baked/profile.json').read_text())['runtime']

    def backups(self):
        return sorted(p.name for p in self.dest.parent.glob(self.dest.name + '.previous-*'))

    def test_install_records_the_runtime_identity(self):
        self.install()
        seal = json.loads((self.dest / 'compat_tool/.lepton-runtime-seal.json').read_text())
        identity = json.loads(self.runtime('identity', str(self.dest / 'compat_tool')).stdout)
        self.assertEqual((seal['image_id'], seal['base_id']), (identity['image_id'], identity['base_id']))
        report = json.loads(self.runtime('report', '--profile', str(self.profile)).stdout)
        self.assertEqual([t['changed'] for t in report['tools']], [[]])
        # A changed image is reported as a modified install, and named in a refusal.
        jar = self.dest / 'compat_tool/images/rootfs/system/framework/services.jar'
        pin = self.pin_profile()
        jar.write_text('edited by hand\n')
        report = json.loads(self.runtime('report', '--profile', str(self.profile)).stdout)
        self.assertEqual(report['tools'][0]['changed'], ['image'])
        self.assertEqual([m['path'] for m in report['missing']], [str(self.profile)])
        check = self.runtime('launch-check', str(self.profile), '--tool', str(self.dest / 'compat_tool'))
        self.assertIn('status=refused', check.stdout)
        self.assertIn('changed after it was installed', check.stdout)
        self.assertEqual(json.loads((self.profile / 'baked/profile.json').read_text())['runtime'], pin)

    def test_replace_with_a_new_image_keeps_the_previous_copy(self):
        self.install()
        pin = self.pin_profile()
        fixture.write(self.payload / 'compat_tool/images/rootfs/system/framework/services.jar', 'new image\n')
        self.pack()
        out = self.install('--replace')
        self.assertIn('Previous copy kept at', out)
        self.assertIn('need its Android image', out)
        self.assertIn(PACKAGE, out)
        [backup] = self.backups()
        resolved = json.loads(self.runtime('resolve', str(self.profile)).stdout)
        self.assertEqual(resolved['tool'], str(self.dest.parent / backup))
        self.assertEqual(json.loads((self.profile / 'baked/profile.json').read_text())['runtime'], pin)
        self.assertEqual((self.profile / 'baked/data_overlay/data/save').read_text(), 'progress')

    def test_replace_with_the_same_image_and_a_new_base_keeps_the_profiles_own_base(self):
        self.install()
        pin = self.pin_profile()
        fixture.write(self.payload / 'compat_tool/sysbake/system/packages.xml', 'rebaked\n')
        self.pack()
        out = self.install('--replace')
        self.assertNotIn('Previous copy kept', out)
        self.assertEqual(self.backups(), [])
        self.assertFalse((self.home / '.local/share/lepton/bases').exists(), 'no global base store')
        stored = self.profile / 'lepton-base' / pin['base_id']
        self.assertEqual((stored / 'sysbake/system/packages.xml').read_text(), 'fixture\n')
        check = self.runtime('launch-check', str(self.profile), '--tool', str(self.dest / 'compat_tool'))
        self.assertIn('status=ok', check.stdout)
        self.assertIn(f'base={stored}/sysbake', check.stdout)

    def test_identical_replace_removes_the_previous_copy(self):
        self.install()
        self.pin_profile()
        out = self.install('--replace')
        self.assertIn('Previous copy removed', out)
        self.assertEqual(self.backups(), [])
        self.assertFalse((self.home / '.local/share/lepton/bases').exists())

    def test_removal_warns_and_reinstall_recovers(self):
        self.install()
        pin = self.pin_profile()
        manage = [sys.executable, str(self.dest / 'compat_tool/tools/lepton-manage-installs')]
        preview = subprocess.run([*manage, '--remove', 'lepton_test'], env=self.env, capture_output=True, text=True)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn('no other installed tool has its Android image', preview.stdout)
        kept = subprocess.run([*manage, '--remove', 'lepton_test', '--execute', '--keep-if-needed'], env=self.env,
                              capture_output=True, text=True)
        self.assertEqual(kept.returncode, 3, kept.stdout + kept.stderr)
        self.assertTrue(self.dest.is_dir())
        removed = subprocess.run([*manage, '--remove', 'lepton_test', '--execute'], env=self.env,
                                 capture_output=True, text=True)
        self.assertEqual(removed.returncode, 0, removed.stdout + removed.stderr)
        self.assertFalse(self.dest.exists())
        report = json.loads(self.runtime('report', '--profile', str(self.profile)).stdout)
        [missing] = report['missing']
        self.assertEqual(missing['pin']['image_id'], pin['image_id'])
        self.assertEqual(missing['pin']['tool_hint']['tool_id'], 'lepton_test')
        # Reinstalling the same bundle brings the runtime back; the data was never touched.
        self.install()
        self.assertEqual(json.loads(self.runtime('report', '--profile', str(self.profile)).stdout)['missing'], [])
        self.assertEqual(json.loads(self.runtime('resolve', str(self.profile)).stdout)['tool'], str(self.dest))
        self.assertEqual((self.profile / 'baked/data_overlay/data/save').read_text(), 'progress')

    def test_image_deleted_by_hand_is_reported_and_refused(self):
        self.install()
        pin = self.pin_profile()
        before = sorted(str(p.relative_to(self.profile)) for p in self.profile.rglob('*'))
        fixture.shutil.rmtree(self.dest / 'compat_tool/images/rootfs')
        report = json.loads(self.runtime('report', '--profile', str(self.profile)).stdout)
        self.assertIn('error', report['tools'][0])
        [missing] = report['missing']
        self.assertEqual(missing['pin']['image_id'], pin['image_id'])
        check = self.runtime('launch-check', str(self.profile), '--tool', str(self.dest / 'compat_tool'))
        self.assertIn('status=refused', check.stdout)
        self.assertIn('reason=tool', check.stdout)
        self.assertIn('no rootfs folder', check.stdout)
        self.assertEqual(sorted(str(p.relative_to(self.profile)) for p in self.profile.rglob('*')), before)
        self.assertEqual(json.loads((self.profile / 'baked/profile.json').read_text())['runtime'], pin)


if __name__ == '__main__':
    unittest.main()
