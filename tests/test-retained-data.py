#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Retention must survive app removal and must disable unsafe automatic cleanup."""
import importlib.machinery,importlib.util
import json,os,shutil,subprocess
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'compat_tool/tools'))
import lepton_retention as retention
import android_profiles as profiles
loader=importlib.machinery.SourceFileLoader('retention_fixtures',str(ROOT/'tests/test-profile-management.py'))
F=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(F)

class RetentionTests(F.ProfileCase):
    def test_runtime_matching_uses_existing_fingerprint_not_version(self):
        self.world()
        tool=self.home/'renamed-tool'
        for file in ('images/rootfs/system/build.prop','images/rootfs/vendor/build.prop',
                     'images/rootfs/system/framework/services.jar','sysbake/system/packages.xml'):
            path=tool/'compat_tool'/file;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(file.encode())
        fingerprint=profiles.runtime_fingerprint(tool/'compat_tool')
        other=self.home/'other-version';shutil.copytree(tool,other)
        bad=self.home/'independent-build';shutil.copytree(tool,bad)
        (bad/'compat_tool/sysbake/system/packages.xml').write_bytes(b'different Android system state')
        entries=[dict(id='older',dir=str(tool)),dict(id='newer',dir=str(other)),
                 dict(id='same-version-incompatible-build',dir=str(bad)),dict(id='missing',dir=str(self.home/'missing'))]
        record=dict(fingerprint=fingerprint,original_tool_id='removed')
        self.assertEqual([t['id'] for t in retention.require_compatible(record,entries=entries)],['older','newer'])
        self.assertEqual(retention.require_compatible(record,'newer',entries)[0]['id'],'newer')
        for fingerprint in (None,'unknown','0'*64):
            with self.subTest(fingerprint=fingerprint),self.assertRaisesRegex(ValueError,'Data is preserved'):
                retention.require_compatible(dict(record,fingerprint=fingerprint),entries=entries)
        with self.assertRaises(ValueError):retention.require_compatible(record,entries=[])
        self.assertTrue(self.managed.exists())

    def test_new_receipt_records_original_tool_and_never_rewrites_fingerprint(self):
        root=self.home/'tool';tools=root/'compat_tool/tools';tools.mkdir(parents=True)
        for path in (ROOT/'compat_tool/tools').glob('*.py'):shutil.copyfile(path,tools/path.name)
        shutil.copyfile(ROOT/'compat_tool/tools/android-library-runtime',tools/'android-library-runtime')
        (root/'BUNDLE.json').write_text(json.dumps(dict(tool_id='original',bundle_id='v0.4.1-beta.1')))
        baked=self.home/'new-data/baked';baked.mkdir(parents=True)
        fingerprint=baked/profiles.FINGERPRINT;fingerprint.write_text(F.FINGERPRINT)
        command=[sys.executable,str(tools/'android-library-runtime'),'profile',str(baked),F.PACKAGE]
        subprocess.run(command+['new'],check=True,capture_output=True)
        receipt=json.loads((baked/'lepton-managed.json').read_text())
        self.assertEqual(receipt['original_tool_id'],'original')
        (root/'BUNDLE.json').write_text(json.dumps(dict(tool_id='replacement',bundle_id='v0.4.2')))
        subprocess.run(command+['existing'],check=True,capture_output=True)
        self.assertEqual(json.loads((baked/'lepton-managed.json').read_text()),receipt)
        self.assertEqual(fingerprint.read_text(),F.FINGERPRINT)

if __name__=='__main__':unittest.main()
