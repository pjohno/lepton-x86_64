#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Signal delivery and Steam-like process-group termination, without a Steam UI."""
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'compat_tool/tools'))
import lepton_lifecycle as lifecycle
import android_profiles as profiles


def function(text,name):
    return re.search(r'(?ms)^function '+name+r'\(\)\n\{.*?^\}',text).group()


class SignalTests(unittest.TestCase):
    def probe(self,contended=False):
        with tempfile.TemporaryDirectory() as directory:
            work=Path(directory)
            source=(ROOT/'compat_tool/lepton').read_text()
            utils=(ROOT/'compat_tool/liblepton/utils.sh').read_text()
            start=source.index('        function teardown()');end=source.index('        app_start_time=',start)
            script='set -euo pipefail\n'+'\n'.join(function(utils,n) for n in ('println','print','log_to_file'))+'\n'
            script+='''
uninherit_lepton_lock() { :; }
lepton_log_file() { echo "$PROBE/log"; }
lepton_version() { echo fixture; }; lepton_rootfs_version() { echo fixture; }
lepton_try_acquire_lock() { touch "$PROBE/locking"; sleep .2; [[ "$CONTENDED" == 0 ]]; }
strace_enabled() { return 1; }; ndk_note_early_exit() { :; }
logcat_debug_dir() { echo "$PROBE/logcat"; }; dump_logcat() { :; }
stop_lepton_hotplug_watcher() { :; }
kill_container() { println 'Stopping fixture: sending HOME'; touch "$PROBE/stopped"; }
logcat_debug() { :; }; cleanup_container() { touch "$PROBE/removed"; }
remove_prefix() { :; }; is_steamlaunch() { return 0; }; log_moved_dirs() { :; }; kill_descendants() { :; }
LEPTON_CONTEXT=steamlaunch-probe; MOVED_INACCESSIBLE=''; app_start_time=$(( $(date +%s) - 100 ))
'''+source[start:end]+'''
log_to_file
trap 'handle_signal SIGTERM' TERM
println READY
while true; do sleep .1; done
'''
            path=work/'probe.sh';path.write_text(script)
            process=subprocess.Popen(['bash',str(path)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                env={**os.environ,'PROBE':str(work),'CONTENDED':str(int(contended))},start_new_session=True)
            try:
                deadline=time.monotonic()+4
                while not (work/'log').exists() or 'READY' not in (work/'log').read_text():
                    self.assertLess(time.monotonic(),deadline);time.sleep(.01)
                process.send_signal(signal.SIGTERM)
                while not (work/'locking').exists():
                    self.assertLess(time.monotonic(),deadline);time.sleep(.01)
                # Steam/Gamescope may then terminate the rest of the original
                # group, including the logger. The launcher must not die of PIPE.
                os.killpg(process.pid,signal.SIGTERM)
                process.communicate(timeout=4)
                self.assertNotEqual(process.returncode,-signal.SIGPIPE)
                text=(work/'log').read_text()
                if contended:
                    self.assertIn('shutdown lock unavailable',text)
                    self.assertFalse((work/'stopped').exists())
                else:
                    self.assertTrue((work/'stopped').exists(),text)
                    self.assertTrue((work/'removed').exists(),text)
                    self.assertEqual(text.count('Stopping fixture: sending HOME'),1)
            finally:
                with contextlib.suppress(ProcessLookupError):os.killpg(process.pid,signal.SIGKILL)
                process.communicate(timeout=2)

    def test_repeated_signals_and_killed_logging_pipeline(self):self.probe()
    def test_lock_failure_is_diagnostic_and_never_bypassed(self):self.probe(contended=True)

    def test_guardian_rejects_replaced_container(self):
        record=dict(name='lepton-steamlaunch-1',token='original',owner=10,data='/profile')
        item=dict(Id='new',Config=dict(Labels={'lepton_lifecycle_token':'different'}))
        with patch.object(lifecycle.containers,'podman',return_value=subprocess.CompletedProcess([],0,json.dumps([item]),'')):
            self.assertIsNone(lifecycle.lookup(record))

    def test_diagnostic_write_failure_does_not_abort_shutdown(self):
        with patch.object(lifecycle,'read_record',return_value={'token':'fixture'}), patch.object(lifecycle.core,'atomic_json',side_effect=OSError('disk full')), patch('builtins.print',side_effect=OSError('closed output')):
            lifecycle.status(Path('/unused'),'stopping','shutdown must continue')

    def test_process_identity_uses_start_time_and_detects_exit(self):
        process=subprocess.Popen(['sleep','10'])
        try:self.assertIsNotNone(lifecycle.process_start(process.pid))
        finally:process.terminate();process.wait()
        self.assertIsNone(lifecycle.process_start(process.pid))


spec=importlib.util.spec_from_file_location('shutdown_fixture',ROOT/'tests/test-container-shutdown.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)


@unittest.skipUnless(os.environ.get('LEPTON_REAL_PODMAN')=='1','set LEPTON_REAL_PODMAN=1 for real Podman and user-service tests')
class GuardianTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bus=os.environ.get('DBUS_SESSION_BUS_ADDRESS') or 'unix:path=/run/user/'+str(os.getuid())+'/bus'
        fixture.RealPodmanTests.setUpClass()
        cls.buspatch=patch.dict(os.environ,{'DBUS_SESSION_BUS_ADDRESS':bus});cls.buspatch.start()
        cls.world=fixture.RealPodmanTests('test_concurrent_manual_requests')
        cls.work=fixture.RealPodmanTests.work
        cls.service_environment=lifecycle.manager_environment()

    @classmethod
    def tearDownClass(cls):
        cls.buspatch.stop()
        fixture.RealPodmanTests.tearDownClass()

    def arm(self,owner,data,name):
        helper=ROOT/'compat_tool/tools/lepton_lifecycle.py'
        result=profiles.run_bounded([sys.executable,'-E',str(helper),'arm','--owner',str(owner.pid),'--context',name[len('lepton-'):],'--data',str(data)],10)
        self.assertEqual(result.returncode,0,result.stderr)
        path=Path(result.stdout.strip())
        self.addCleanup(self.stop_service,path)
        return path

    def stop_service(self,path):
        # Only this test's exact transient service; never touch unrelated games.
        profiles.run_bounded(['systemctl','--user','stop','lepton-lifecycle-'+path.stem],5,env=self.service_environment)

    def wait_done(self,path):
        deadline=time.monotonic()+25
        while time.monotonic()<deadline:
            state=json.loads(Path(str(path)+'.status').read_text())
            if state['state']=='done':return
            if state['state']=='failed':self.fail(state['message'])
            time.sleep(.1)
        self.fail(Path(str(path)+'.log').read_text())

    def owner(self):
        process=subprocess.Popen(['sleep','60'],start_new_session=True)
        def cleanup():
            if process.poll() is None:process.kill()
            process.wait(timeout=2)
        self.addCleanup(cleanup)
        return process

    def create(self,owner,path,data,name):
        return self.world.create('steam',profile=data,container_name=name,extra_labels=(
            '--label','lepton_pid='+str(owner.pid),'--label','lepton_lifecycle_token='+path.stem))

    def test_launcher_killed_during_contention_then_relaunch(self):
        import fcntl
        data=self.work/('persistent-'+str(time.monotonic_ns()));data.mkdir()
        name='lepton-steamlaunch-'+str(time.monotonic_ns())
        for cycle in range(2):
            owner=self.owner();path=self.arm(owner,data,name)
            row,data=self.create(owner,path,data,name);before=self.world.identity(data)
            lock=fixture.RealPodmanTests.runtime/'lepton.lock'
            with lock.open('w') as held:
                fcntl.flock(held,fcntl.LOCK_EX)
                owner.kill();owner.wait()
                if cycle == 0:
                    deadline=time.monotonic()+18
                    while json.loads(Path(str(path)+'.status').read_text())['state']!='retrying':
                        self.assertLess(time.monotonic(),deadline);time.sleep(.1)
                else:
                    time.sleep(.5)
                self.assertFalse(self.world.call('container','inspect',row['id']).returncode)
                # No unlocked cleanup: it remains running while another actor
                # owns the lifecycle lock, but Podman itself stays responsive.
                self.assertTrue(json.loads(self.world.call('container','inspect',row['id']).stdout)[0]['State']['Running'])
            self.wait_done(path)
            self.assertEqual(self.world.call('container','exists',row['id'],check=False).returncode,1)
            self.assertEqual(self.world.identity(data),before)
            self.world.call('ps','-a')

    def test_repeated_requests_and_concurrent_manual_stop(self):
        owner=self.owner();data=self.work/('manual-'+str(time.monotonic_ns()));data.mkdir()
        name='lepton-steamlaunch-'+str(time.monotonic_ns());path=self.arm(owner,data,name)
        row,data=self.create(owner,path,data,name);before=self.world.identity(data)
        lifecycle.request(path,0);lifecycle.request(path,0)
        with contextlib.redirect_stdout(__import__('io').StringIO()):
            try:fixture.containers.stop(row['id'],yes=True)
            except profiles.Refused as exc:self.assertIn('already in progress',str(exc))
        self.wait_done(path)
        self.assertEqual(self.world.call('container','exists',row['id'],check=False).returncode,1)
        self.assertEqual(self.world.identity(data),before)
        owner.terminate();owner.wait()

    def test_exited_or_disappeared_container_and_interrupting_guardian(self):
        for remove_first in (False,True):
            with self.subTest(remove_first=remove_first):
                owner=self.owner();data=self.work/('gone-'+str(time.monotonic_ns()));data.mkdir()
                name='lepton-steamlaunch-'+str(time.monotonic_ns());path=self.arm(owner,data,name)
                row,data=self.create(owner,path,data,name);before=self.world.identity(data)
                self.world.call('stop','-t','0',row['id'])
                if remove_first:self.world.call('rm',row['id'])
                result=profiles.run_bounded(['systemctl','--user','kill','--kill-whom=main','--signal=TERM','lepton-lifecycle-'+path.stem],5,env=self.service_environment)
                self.assertEqual(result.returncode,0,result.stderr)
                self.wait_done(path)
                self.assertEqual(self.world.call('container','exists',row['id'],check=False).returncode,1)
                self.assertEqual(self.world.identity(data),before)
                owner.terminate();owner.wait()


if __name__=='__main__':unittest.main()
