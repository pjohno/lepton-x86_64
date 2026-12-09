#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Preparation regressions using temporary Git repositories; no network/build."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'image-14/scripts'


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, capture_output=True, **kwargs)


class PreparationTests(unittest.TestCase):
    def test_manifest_fetch_uses_pinned_local_hardware(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            source = work / 'hardware source'
            mirror = work / 'state/waydroid-mirror.git'
            run('git', 'init', '-q', str(source))
            run('git', '-C', str(source), 'config', 'user.name', 'Test')
            run('git', '-C', str(source), 'config', 'user.email', 'test@example.org')
            (source / 'hardware.txt').write_text('pinned Android 14 hardware\n')
            run('git', '-C', str(source), 'add', '.')
            run('git', '-C', str(source), 'commit', '-qm', 'Pinned hardware')
            pin = run('git', '-C', str(source), 'rev-parse', 'HEAD').stdout.strip()
            # Exercise the same URL rewrite passed to the builder, including
            # repo's trailing slash and branch/tag fetch refspecs from the bug.
            wrapper = (SCRIPTS / 'prepare-x86_64.sh').read_text()
            key = re.search(r'-e GIT_CONFIG_KEY_0=(\S+)', wrapper)[1]
            value = re.search(r'-e GIT_CONFIG_VALUE_0=(\S+)', wrapper)[1]
            key = key.replace('/workspace/output/.lepton-clean14-state/waydroid-mirror.git', str(mirror))
            env = dict(os.environ, GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0=key,
                       GIT_CONFIG_VALUE_0=value, GIT_TERMINAL_PROMPT='0')
            checkout = work / 'checkout'
            run('git', 'init', '-q', str(checkout))
            run('git', '-C', str(checkout), 'remote', 'add', 'steamos_cloud', value + '/')
            for update in (False, True):
                if update:
                    (source / 'hardware.txt').write_text('new pinned hardware\n')
                    run('git', '-C', str(source), 'commit', '-qam', 'Updated pin')
                    pin = run('git', '-C', str(source), 'rev-parse', 'HEAD').stdout.strip()
                run('bash', str(SCRIPTS / 'internal/seed-waydroid-mirror.sh'), str(source), str(mirror))
                run('git', '-C', str(checkout), 'fetch', '--quiet', 'steamos_cloud',
                    '--prune', '--recurse-submodules=no', '--tags',
                    '+refs/heads/*:refs/remotes/steamos_cloud/*',
                    '+refs/heads/lineage-18.1-new:refs/remotes/steamos_cloud/lineage-18.1-new',
                    '+refs/tags/*:refs/tags/*', env=env)
                fetched = run('git', '-C', str(checkout), 'rev-parse',
                              'refs/remotes/steamos_cloud/lineage-18.1-new').stdout.strip()
                self.assertEqual(fetched, pin)

    def test_reset_installclean_uses_selected_variant(self):
        for variant in ('user', 'userdebug'):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                (work / '.repo/repo').mkdir(parents=True)
                (work / '.repo/manifest.xml').touch()
                (work / '.repo/project.list').touch()
                repo = work / '.repo/repo/repo'
                repo.write_text('#!/bin/bash\n[[ "$1" == forall ]]\n')
                repo.chmod(0o755)
                (work / 'build').mkdir()
                (work / 'build/envsetup.sh').write_text(
                    'lunch() { printf "%s\\n" "$*" > selected-target; }\n'
                    'm() { [[ "$*" == installclean ]] && touch cleaned; }\n')
                target = f'aosp_lepton_x86_64-ap2a-{variant}'
                run('bash', str(SCRIPTS / 'internal/reset-sources.sh'), str(work),
                    env=dict(os.environ, LEPTON_BUILD_TARGET=target))
                self.assertEqual((work / 'selected-target').read_text().strip(), target)
                self.assertTrue((work / 'cleaned').is_file())
        wrapper = (SCRIPTS / 'prepare-x86_64.sh').read_text()
        self.assertIn('-e LEPTON_BUILD_TARGET="$LEPTON_BUILD_TARGET"', wrapper)


if __name__ == '__main__':
    unittest.main()
