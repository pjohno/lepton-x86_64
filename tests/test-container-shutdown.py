#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Bounded clients and coordinated game shutdown; optional isolated real Podman."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'compat_tool/tools'))
import android_profiles as profiles
import lepton_host as host
import lepton_stale_resources as containers


class ClientTests(unittest.TestCase):
    def test_timeout_terminates_descendants_even_after_parent_exits(self):
        with tempfile.TemporaryDirectory() as scratch:
            marker = Path(scratch) / 'child'
            code = ('import subprocess,sys,time; '
                    'p=subprocess.Popen([sys.executable,"-c",'
                    '"import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)"]); '
                    'open(sys.argv[1],"w").write(str(p.pid)); time.sleep(60)')
            start = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                profiles.run_bounded([sys.executable, '-c', code, str(marker)], timeout=0.5)
            self.assertLess(time.monotonic() - start, 3)
            child = Path('/proc') / marker.read_text()
            deadline = time.monotonic() + 2
            while child.exists() and time.monotonic() < deadline:
                if '\nState:\tZ' in (child/'status').read_text():
                    break
                time.sleep(0.02)
            self.assertTrue(not child.exists() or '\nState:\tZ' in (child/'status').read_text())
            self.assertEqual(profiles.run_bounded([sys.executable, '-c', 'print("recovered")'], 2).stdout, 'recovered\n')

    def test_stopped_client_is_resumed_then_terminated(self):
        start = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            profiles.run_bounded([sys.executable, '-c', 'import os,signal; os.kill(os.getpid(),signal.SIGSTOP)'], 0.2)
        self.assertLess(time.monotonic() - start, 2)

    def test_noninteractive_session_and_stdin(self):
        code = 'import os,sys; print(os.getsid(0)==os.getpid(),sys.stdin.read()=="",os.isatty(0))'
        self.assertEqual(profiles.run_bounded([sys.executable, '-c', code], 2).stdout, 'True True False\n')

    def test_management_timeout_is_actionable_without_wrapper_dump(self):
        with patch.object(host, 'run_podman', side_effect=subprocess.TimeoutExpired(['bash', '-c', 'secret wrapper'], 8)):
            with self.assertRaisesRegex(ValueError, 'Podman did not respond.*profile') as error:
                containers.inventory()
            self.assertNotIn('secret wrapper', str(error.exception))


class ShutdownTests(unittest.TestCase):
    row = dict(id='immutable-id', name='lepton-game', state='running', data='/profile')

    def setUp(self):
        self.stack = contextlib.ExitStack(); self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stack.enter_context(patch.object(host, 'launcher_lock', return_value=contextlib.nullcontext()))
        self.stack.enter_context(patch.object(containers.time, 'sleep'))

    def test_disappears_during_home(self):
        with patch.object(containers, 'stopped', side_effect=[False, True]), patch.object(containers, 'podman', return_value=subprocess.CompletedProcess([], 125, '', 'gone')) as run:
            containers.request_stop(self.row)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[:2], ('exec', 'immutable-id'))

    def test_disappears_on_reinspection_is_success_only_if_exists_says_absent(self):
        responses = [subprocess.CompletedProcess([], 125, '', 'not found'), subprocess.CompletedProcess([], 1, '', '')]
        with patch.object(containers, 'podman', side_effect=responses):
            self.assertIsNone(containers.inspect_owned(self.row, missing_ok=True))
        responses[1] = subprocess.CompletedProcess([], 125, '', 'database error')
        with patch.object(containers, 'podman', side_effect=responses), self.assertRaisesRegex(ValueError, 'Cannot inspect'):
            containers.inspect_owned(self.row, missing_ok=True)

    def test_failed_exec_timeout_does_not_start_conflicting_stop_or_cleanup(self):
        with patch.object(containers, 'stopped', return_value=False), patch.object(host, 'run_podman', side_effect=subprocess.TimeoutExpired('podman', 5)) as run:
            with self.assertRaisesRegex(ValueError, 'state is unknown'):
                containers.request_stop(self.row)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0], 'exec')

    def test_fallback_rechecks_after_releasing_global_lock(self):
        with patch.dict(os.environ, {'LEPTON_STOP_SAVE_WAIT':'0','LEPTON_STOP_SHUTDOWN_WAIT':'0'}), patch.object(containers, 'stopped', side_effect=[False,False,False,False,True]), patch.object(containers, 'podman', return_value=subprocess.CompletedProcess([], 0, '', '')) as run:
            containers.request_stop(self.row)
        self.assertEqual(run.call_args_list[-1].args, ('stop','--ignore','-t','0','immutable-id'))
        self.assertTrue(all(call.args[0] not in ('rm','unshare') for call in run.call_args_list))

    def test_save_wait_does_not_block_owner_cleanup(self):
        active=[False]
        @contextlib.contextmanager
        def lock():
            self.assertFalse(active[0]);active[0]=True
            try:
                yield
            finally:
                active[0]=False
        def save_wait(seconds):
            self.assertFalse(active[0], 'owner must be able to acquire the launcher lock during save wait')
        with patch.object(host, 'launcher_lock',side_effect=lock), patch.object(containers.time,'sleep',side_effect=save_wait), patch.object(containers,'stopped',side_effect=[False,False,True]), patch.object(containers,'podman',return_value=subprocess.CompletedProcess([],0,'','')):
            containers.request_stop(self.row)

    def test_unknown_state_retains_container(self):
        with patch.object(containers,'inspect_owned',return_value={'State':{}}):
            with self.assertRaisesRegex(ValueError,'state is unknown'):
                containers.request_stop(self.row)

    def test_wait_options_are_bounded(self):
        for value, expected in [('10000000000000000',10),('invalid',3),('-1',3),('0',0),('03',3)]:
            with patch.dict(os.environ, {'LEPTON_STOP_SAVE_WAIT':value}):
                self.assertEqual(containers.stop_wait('LEPTON_STOP_SAVE_WAIT',3), expected)


# This fixture exercises real rootless Podman, conmon, exec/cleanup locks and
# process groups, without modifying any installed Android image or user store.
@unittest.skipUnless(os.environ.get('LEPTON_REAL_PODMAN') == '1', 'set LEPTON_REAL_PODMAN=1 for isolated real containers')
class RealPodmanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix='lepton-shutdown-real-', dir='/tmp'))
        cls.runtime = cls.work/'runtime'; cls.runtime.mkdir(mode=0o700)
        import shutil
        cls.command = [shutil.which('podman'),'--root',str(cls.work/'storage'),'--runroot',str(cls.work/'run'),
                       '--tmpdir',str(cls.work/'tmp'),'--storage-driver','vfs',
                       '--cgroup-manager','cgroupfs','--events-backend','file']
        cls.environment = {**os.environ, 'XDG_RUNTIME_DIR':str(cls.runtime)}
        # Compile a tiny Android-command fixture. All execs and lifecycle
        # operations still use the real Podman/OCI runtime, with real mounts.
        source = cls.work/'fixture.c'
        source.write_text(r'''
#include <unistd.h>
#include <signal.h>
#include <string.h>
#include <fcntl.h>
#include <stdlib.h>
static void done(int s) { _exit(0); }
int main(int argc, char **argv) {
 const char *name=strrchr(argv[0],'/'); name=name?name+1:argv[0];
 if (!strcmp(name,"init")) { signal(SIGTERM,done); for (;;) pause(); }
 if (!strcmp(name,"hang")) { signal(SIGTERM,SIG_IGN); for (;;) pause(); }
 int fd=open("/profile/events",O_WRONLY|O_APPEND|O_CREAT,0600);
 if(fd>=0) { write(fd,name,strlen(name)); write(fd,"\n",1); close(fd); }
 if (!strcmp(name,"reboot")) kill(1,SIGTERM);
 return 0;
}
''')
        binary=cls.work/'fixture'
        subprocess.run(['gcc','-O2','-o',str(binary),str(source)],check=True,capture_output=True)
        cls.rootfs=cls.work/'tool-old/compat_tool/images/rootfs'
        (cls.rootfs/'system/bin').mkdir(parents=True)
        (cls.rootfs/'profile').mkdir()
        import shutil,re
        shutil.copy2(binary,cls.rootfs/'system/bin/init')
        for name in ('input','reboot','hang'):
            (cls.rootfs/'system/bin'/name).symlink_to('init')
        libs=subprocess.check_output(['ldd',str(binary)],text=True)
        for library in re.findall(r'(/[^\s()]+)',libs):
            destination=cls.rootfs/library.lstrip('/'); destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(library,destination)
        cls.wrapper=cls.work/'podman-isolated'
        import shlex
        cls.wrapper.write_text('#!/bin/sh\nexport XDG_RUNTIME_DIR='+shlex.quote(str(cls.runtime))+'\nexec '+shlex.join(cls.command)+' "$@"\n')
        cls.wrapper.chmod(0o755)
        cls.envpatch=patch.dict(os.environ, {'XDG_RUNTIME_DIR':str(cls.runtime),'LEPTON_PODMAN':str(cls.wrapper),
                                           'LEPTON_STOP_SAVE_WAIT':'0','LEPTON_STOP_SHUTDOWN_WAIT':'2'})
        cls.envpatch.start()
        print('\nReal Podman evidence: '+str(cls.work),file=sys.stderr,flush=True)
        cls.call('info','--format','json')
        cls.ids=[]

    @classmethod
    def call(cls,*args,check=True,timeout=12):
        response=profiles.run_bounded([*cls.command,*args], timeout,env=cls.environment)
        if check and response.returncode:
            raise AssertionError(response.stderr)
        return response

    @classmethod
    def tearDownClass(cls):
        for identifier in cls.ids:
            cls.call('stop','--ignore','-t','0',identifier,check=False)
            cls.call('rm','--ignore',identifier,check=False)
        cls.envpatch.stop()
        # Leave evidence/profile files on disk for inspection, never reset a store.

    def create(self,launch,extra_labels=(),profile=None,container_name=None):
        token=str(time.monotonic_ns())
        name=container_name or ('lepton-steamlaunch-' if launch=='steam' else 'lepton-shutdown-'+launch+'-')+token
        data=profile or self.work/('profile-'+token)/('compatdata/'+token if launch=='steam' else 'org.example.fixture')
        data.mkdir(mode=0o700,parents=True,exist_ok=True)
        (data/'lepton-runtime-fingerprint').write_text('fixture-fingerprint')
        (data/'lepton-managed.json').write_text('{"schema_version":1}')
        (data/'save').write_text('persistent save')
        result=self.call('run','-d','--name',name,'--network','none','--cgroups','disabled',
                         '--security-opt','label=disable','--label','lepton=true',
                         '--label','STEAM_COMPAT_DATA_PATH='+str(data),
                         '--mount','type=bind,source='+str(data)+',destination=/profile',
                         *extra_labels,'--rootfs',str(self.rootfs),'/system/bin/init')
        identifier=result.stdout.strip();self.ids.append(identifier)
        row=dict(id=identifier,name=name,state='running',data=str(data))
        return row,data

    def identity(self,data):
        return {p.name:(hashlib.sha256(p.read_bytes()).hexdigest(),p.stat().st_uid,p.stat().st_gid,p.stat().st_mode)
                for p in data.iterdir() if p.name!='events'}

    def test_steam_and_standalone_requests_with_owner_cleanup(self):
        for launch in ('steam','standalone'):
            with self.subTest(launch=launch):
                row,data=self.create(launch);before=self.identity(data)
                # The owner waits for exit and removes its container while the
                # manager polls. Both disappearances and stopped state are valid.
                import shlex
                owner=subprocess.Popen(['sh','-c',shlex.join([str(self.wrapper),'wait',row['id']])+' >/dev/null && '+shlex.join([str(self.wrapper),'rm',row['id']])],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
                with contextlib.redirect_stdout(io.StringIO()):
                    containers.request_stop(row)
                owner.communicate(timeout=10)
                self.assertEqual(owner.returncode,0)
                self.assertEqual(self.identity(data),before)
                self.assertEqual(self.call('container','exists',row['id'],check=False).returncode,1)
                self.call('ps','-a');self.call('info')

    def test_concurrent_manual_requests(self):
        row,data=self.create('concurrent');before=self.identity(data)
        clients=[subprocess.Popen([sys.executable,str(REPO/'compat_tool/tools/leptron'),'containers','stop',row['id'],'--yes'],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True) for _ in range(2)]
        results=[(p.communicate(timeout=15),p.returncode) for p in clients]
        self.assertTrue(any(status==0 for _,status in results),results)
        self.assertTrue(all(status==0 or b'Shutdown is already in progress' in streams[1] for streams,status in results),results)
        self.assertEqual((data/'events').read_text().splitlines().count('reboot'),1)
        self.assertEqual(self.identity(data),before)
        self.call('ps','-a')

    def test_manual_stop_from_a_controlling_terminal(self):
        import pty,select
        row,data=self.create('terminal');before=self.identity(data)
        code='import sys;sys.path.insert(0,sys.argv[1]);import lepton_stale_resources as c;c.stop(sys.argv[2],yes=True)'
        pid,terminal=pty.fork()
        if pid==0:
            os.environ['LEPTON_STOP_SAVE_WAIT']='1'
            os.execv(sys.executable,[sys.executable,'-c',code,str(REPO/'compat_tool/tools'),row['id']])
        output=b'';status=None;deadline=time.monotonic()+15
        try:
            while time.monotonic()<deadline:
                if select.select([terminal],[],[],0.1)[0]:
                    try:
                        output+=os.read(terminal,65536)
                    except OSError:
                        pass
                exited,value=os.waitpid(pid,os.WNOHANG)
                if exited:
                    status=value;break
        finally:
            os.close(terminal)
            if status is None:
                os.kill(pid,signal.SIGKILL);os.waitpid(pid,0)
        self.assertEqual(status,0,output.decode(errors='replace'))
        self.assertEqual((data/'events').read_text().splitlines(),['input','reboot'])
        self.assertEqual(self.identity(data),before)
        self.call('ps','-a');self.call('inspect',row['id'])

    def test_current_and_previous_owner_shutdown_libraries(self):
        libraries = [REPO/'compat_tool/liblepton/liblepton.sh']
        libraries += sorted((Path.home()/'.local/share').glob('lepton_x86_64_v0_4_[01]_beta_1/compat_tool/liblepton/liblepton.sh'))
        # Use the real supported tool libraries if installed; the fixture only
        # substitutes the Android payload, never Podman/exec/locks/cleanup.
        bindir=self.work/'bin';bindir.mkdir(exist_ok=True)
        if not (bindir/'podman').exists():
            (bindir/'podman').symlink_to(self.wrapper)
        for library in libraries:
            for launch in ('steam','standalone'):
                with self.subTest(library=str(library),launch=launch):
                    row,data=self.create(launch);before=self.identity(data)
                    script = r'''
source "$1"
export LEPTON_CONTEXT="$2"
exec {LEPTON_LOCKFD}>"$XDG_RUNTIME_DIR/lepton.lock"
lock_lepton() { flock -w 10 "$LEPTON_LOCKFD"; }
unlock_lepton() { flock -u "$LEPTON_LOCKFD"; }
systemctl() { :; }
is_app() { return 1; }
# wait_for_container runs in the same background-then-wait pattern as the tool.
# Use an explicit path function rather than the caller's profile discovery.
EXIT_MARKER="$3"
onexit_path() { printf '%s' "$EXIT_MARKER"; }
lock_lepton
wait_for_container "$LEPTON_CONTEXT"
cleanup_container "$LEPTON_CONTEXT"
'''
                    env={**os.environ,'PATH':str(bindir)+os.pathsep+os.environ['PATH'],'TERM':'dumb'}
                    owner=subprocess.Popen(['bash','-c',script,'owner',str(library),row['name'][len('lepton-'):],str(data/'exit-marker')],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
                    # Wait until the owner has released its startup lock.
                    time.sleep(0.15)
                    with contextlib.redirect_stdout(io.StringIO()):
                        containers.request_stop(row)
                    try:
                        stdout,stderr=owner.communicate(timeout=12)
                    finally:
                        if owner.poll() is None:
                            os.killpg(owner.pid,signal.SIGKILL)
                            owner.communicate(timeout=2)
                    self.assertEqual(owner.returncode,0,(stdout,stderr))
                    after=self.identity(data);after.pop('exit-marker',None)
                    self.assertEqual(after,before)
                    self.assertEqual(self.call('container','exists',row['id'],check=False).returncode,1)
                    print('Validated owner '+str(library)+' '+launch,file=sys.stderr,flush=True)

    def test_exec_timeout_and_failure_recovery(self):
        row,data=self.create('timeout');before=self.identity(data)
        with self.assertRaises(subprocess.TimeoutExpired):
            profiles.run_bounded([str(self.wrapper),'exec',row['id'],'/system/bin/hang'],0.5)
        self.call('ps','-a');self.call('inspect',row['id'])
        with contextlib.redirect_stdout(io.StringIO()):
            containers.request_stop(row)
        self.assertEqual(self.identity(data),before)
        self.call('ps','-a')


if __name__ == '__main__':
    unittest.main()
