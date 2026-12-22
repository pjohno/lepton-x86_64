#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""v0.4.2 container regressions: only Lepton containers are stopped, by exact ID.

The v0.4.2 XAPK, listing and standalone checks tested app management, which
moved to Leptron (Phase 3g)."""
import contextlib
import io
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'compat_tool/tools'))
import lepton_stale_resources as containers


class ContainerTests(unittest.TestCase):
    def test_protected_contexts_and_no_profile_are_excluded(self):
        for name,data in [('lepton-sysbake','/data'),('lepton-build','/data'),('other','/data'),('lepton-game','')]:
            self.assertFalse(containers.eligible(name,data))
        self.assertTrue(containers.eligible('lepton-game','/data'))

    def test_reinspection_rejects_replacement_and_dry_run_never_stops(self):
        row=dict(id='id',name='lepton-game',state='running',data='/data')
        item=dict(Id='different',Name='lepton-game',Config=dict(Labels={'lepton':'true','STEAM_COMPAT_DATA_PATH':'/data'}),State=dict(Running=True))
        with patch.object(containers,'inventory',return_value=[row]),patch.object(containers.host,'run_podman',return_value=types.SimpleNamespace(returncode=0,stdout=json.dumps([item]))) as run,contextlib.redirect_stdout(io.StringIO()):
            containers.stop('id',dry_run=True)
            run.assert_not_called()
            with self.assertRaisesRegex(ValueError,'ownership'):
                containers.inspect_owned(row,True)

    def test_stop_requests_exact_id_without_sourcing_a_tool(self):
        row=dict(id='id',name='lepton-game',state='running',data='/data')
        with patch.object(containers,'inventory',return_value=[row]), patch.object(containers,'stopped',side_effect=[False,False,True]), patch.object(containers.host,'launcher_lock',return_value=contextlib.nullcontext()), patch.object(containers,'podman',return_value=types.SimpleNamespace(returncode=0)) as podman, patch.object(containers.time,'sleep'), contextlib.redirect_stdout(io.StringIO()):
            containers.stop('id',yes=True)
        self.assertEqual(podman.call_args_list, [unittest.mock.call('exec','id','/system/bin/input','keyevent','KEYCODE_HOME',timeout=5), unittest.mock.call('exec','id','/system/bin/reboot','-p',timeout=5)])


if __name__=='__main__':unittest.main()
