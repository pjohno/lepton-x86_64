#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Real process regression for a progress dialog that closes or stops reading."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'compat_tool/tools'))
loader=importlib.machinery.SourceFileLoader('progress_manager',str(ROOT/'compat_tool/tools/lepton-release-manager'))
M=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(M)

class ProgressTests(unittest.TestCase):
    def test_real_stalled_and_exited_dialogs_close_and_reap(self):
        with tempfile.TemporaryDirectory() as temp:
            tool=Path(temp)/'zenity'
            class UI:
                tool='zenity'
                def note(self,text):pass
            for body in ('import time; time.sleep(60)','import sys; sys.exit(0)'):
                tool.write_text('#!'+sys.executable+'\n'+body+'\n');tool.chmod(0o755)
                start=time.monotonic()
                with patch.dict(os.environ,{'PATH':temp+os.pathsep+os.environ['PATH']}):
                    with M._Progress(UI(),'real child '+('x'*20000)) as progress:
                        pipe=progress.proc.stdin
                        try:
                            for i in range(100):progress(i,100)
                        except M.Cancelled:pass
                self.assertLess(time.monotonic()-start,5)
                self.assertIsNotNone(progress.proc.returncode)
                self.assertIsNone(progress.proc.stdin)
                self.assertTrue(pipe.closed)

if __name__=='__main__':unittest.main()
