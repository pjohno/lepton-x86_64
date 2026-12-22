#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Profile receipts keep the tool that first made them (retained data stays matched to it)."""
import importlib.machinery,importlib.util
import json,os,shutil,subprocess
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'compat_tool/tools'))
import lepton_reset as reset
loader=importlib.machinery.SourceFileLoader('retention_fixtures',str(ROOT/'tests/test-profile-management.py'))
F=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(F)

class RetentionTests(F.ProfileCase):
    def test_new_receipt_records_original_tool_and_never_rewrites_fingerprint(self):
        root=self.home/'tool';tools=root/'compat_tool/tools';tools.mkdir(parents=True)
        for path in (ROOT/'compat_tool/tools').glob('*.py'):shutil.copyfile(path,tools/path.name)
        shutil.copyfile(ROOT/'compat_tool/tools/android-library-runtime',tools/'android-library-runtime')
        (root/'BUNDLE.json').write_text(json.dumps(dict(tool_id='original',bundle_id='v0.4.1-beta.1')))
        baked=self.home/'new-data/baked';baked.mkdir(parents=True)
        fingerprint=baked/reset.FINGERPRINT;fingerprint.write_text(F.FINGERPRINT)
        command=[sys.executable,str(tools/'android-library-runtime'),'profile',str(baked),F.PACKAGE]
        subprocess.run(command+['new'],check=True,capture_output=True)
        receipt=json.loads((baked/'lepton-managed.json').read_text())
        self.assertEqual(receipt['original_tool_id'],'original')
        (root/'BUNDLE.json').write_text(json.dumps(dict(tool_id='replacement',bundle_id='v0.4.2')))
        subprocess.run(command+['existing'],check=True,capture_output=True)
        self.assertEqual(json.loads((baked/'lepton-managed.json').read_text()),receipt)
        self.assertEqual(fingerprint.read_text(),F.FINGERPRINT)

if __name__=='__main__':unittest.main()
