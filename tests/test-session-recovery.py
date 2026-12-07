#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Explicit confirmation, profile protection and central shutdown recovery."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'compat_tool/tools'))
import lepton_session_recovery as recovery
import android_profiles as profiles


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.snapshot=dict(id='old-id',name='lepton-steamlaunch-123',data='/profile',kind='running',activity='active session',owner=None)
        self.stack=contextlib.ExitStack();self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(recovery.profiles,'launcher_lock',return_value=contextlib.nullcontext()))
        self.stack.enter_context(patch.object(recovery,'other_users'))
        self.stack.enter_context(patch.object(recovery.containers,'inspect_owned',return_value={'State':{'Running':True}}))

    def ui(self,choice='stop',confirmed=True):
        return types.SimpleNamespace(choose=Mock(return_value=choice),ask=Mock(return_value=confirmed),show=Mock())

    def test_active_and_abandoned_sessions_both_require_confirmation(self):
        for activity in ('active session','abandoned running session','owner unknown'):
            self.snapshot['activity']=activity
            with patch.object(recovery.containers,'stop') as stop:
                ui=self.ui(confirmed=False)
                with self.assertRaises(recovery.Cancelled):recovery.recover(self.snapshot,'Metrolist',ui)
                ui.ask.assert_called_once();stop.assert_not_called()

    def test_cancel_or_details_never_stops(self):
        for choice in ('cancel',None):
            with patch.object(recovery.containers,'stop') as stop:
                with self.assertRaises(recovery.Cancelled):recovery.recover(self.snapshot,'Metrolist',self.ui(choice))
                stop.assert_not_called()
        ui=self.ui();ui.choose.side_effect=['details','cancel']
        with patch.object(recovery.containers,'stop') as stop:
            with self.assertRaises(recovery.Cancelled):recovery.recover(self.snapshot,'Metrolist',ui)
            ui.show.assert_called_once();stop.assert_not_called()

    def test_confirmed_shutdown_and_removal_allow_normal_launch_checks(self):
        ui=self.ui()
        with patch.object(recovery.containers,'stop') as stop, patch.object(recovery.containers,'remove_stopped') as remove, patch.object(recovery,'probe',return_value=dict(self.snapshot,kind='absent')):
            recovery.recover(self.snapshot,'Metrolist',ui)
            stop.assert_called_once_with('old-id',yes=True)
            remove.assert_called_once_with({k:self.snapshot[k] for k in ('id','name','data')})

    def test_shutdown_failure_never_removes_or_allows_relaunch(self):
        with patch.object(recovery.containers,'stop',side_effect=ValueError('shutdown incomplete')), patch.object(recovery.containers,'remove_stopped') as remove:
            with self.assertRaisesRegex(ValueError,'shutdown incomplete'):recovery.recover(self.snapshot,'Metrolist',self.ui())
            remove.assert_not_called()

    def test_replacement_after_shutdown_refuses_relaunch(self):
        with patch.object(recovery.containers,'stop'), patch.object(recovery.containers,'remove_stopped'), patch.object(recovery,'probe',return_value=dict(self.snapshot,id='replacement')):
            with self.assertRaisesRegex(ValueError,'launch refused'):recovery.recover(self.snapshot,'Metrolist',self.ui())

    def test_noninteractive_help_identifies_application_and_exact_command(self):
        with patch.object(recovery.containers,'stop') as stop:
            with self.assertRaises(ValueError) as error:recovery.recover(self.snapshot,'Metrolist')
            self.assertIn('Metrolist',str(error.exception))
            self.assertIn('leptron containers stop lepton-steamlaunch-123',str(error.exception))
            self.assertIn('Leptron: Manage Games',str(error.exception));stop.assert_not_called()

    def test_exited_container_requires_no_confirmation_or_stop(self):
        with patch.object(recovery.containers,'stop') as stop:
            ui=self.ui();recovery.recover(dict(self.snapshot,kind='exited'),'Metrolist',ui)
            ui.ask.assert_not_called();stop.assert_not_called()

    def test_unknown_state_never_becomes_available(self):
        item=dict(Id='old-id',State={},Config={'Labels':{}})
        with patch.object(recovery.containers,'podman',return_value=subprocess.CompletedProcess([],0,json.dumps([item]),'')):
            with self.assertRaisesRegex(ValueError,'unknown'):recovery.probe(self.snapshot['name'],'/profile')

    def test_owner_absence_and_active_owner_are_distinct(self):
        item=dict(Config=dict(Labels={'lepton_pid':'999999999'}))
        self.assertEqual(recovery.owner_state(item,'/profile')[0],'abandoned running session')
        item['Config']['Labels']['lepton_pid']=str(os.getpid())
        with patch.object(Path,'read_bytes',side_effect=[b'/tool/compat_tool/lepton waitforexitandrun\0',b'STEAM_COMPAT_DATA_PATH=/profile\0']):
            activity,owner=recovery.owner_state(item,'/profile')
            self.assertEqual(activity,'active session');self.assertEqual(owner[0],os.getpid())


spec=importlib.util.spec_from_file_location('recovery_world',ROOT/'tests/test-container-shutdown.py')
fixtures=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixtures)


@unittest.skipUnless(os.environ.get('LEPTON_REAL_PODMAN')=='1','set LEPTON_REAL_PODMAN=1 for isolated real recovery')
class RealRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.RealPodmanTests.setUpClass();cls.world=fixtures.RealPodmanTests('test_concurrent_manual_requests')
    @classmethod
    def tearDownClass(cls):fixtures.RealPodmanTests.tearDownClass()

    def test_confirm_cancel_recover_and_relaunch_preserve_files(self):
        row,data=self.world.create('standalone');before=self.world.identity(data)
        snapshot=recovery.probe(row['name'],row['data'])
        ui=types.SimpleNamespace(choose=lambda *a,**k:'cancel',ask=lambda *a:False,show=lambda *a:None)
        with self.assertRaises(recovery.Cancelled):recovery.recover(snapshot,'2048',ui)
        self.assertTrue(json.loads(self.world.call('inspect',row['id']).stdout)[0]['State']['Running'])
        ui.choose=lambda *a,**k:'stop';ui.ask=lambda *a:True
        with contextlib.redirect_stdout(io.StringIO()):recovery.recover(snapshot,'2048',ui)
        self.assertEqual(self.world.call('container','exists',row['id'],check=False).returncode,1)
        self.assertEqual(self.world.identity(data),before)
        second,_=self.world.create('standalone',profile=data,container_name=row['name'])
        self.assertNotEqual(second['id'],row['id'])
        self.assertEqual(self.world.identity(data),before)
        self.world.call('ps','-a')


if __name__=='__main__':unittest.main()
