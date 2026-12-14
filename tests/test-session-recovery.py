#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Explicit confirmation, profile protection and central shutdown recovery."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'compat_tool/tools'))
import lepton_session_recovery as recovery
recovery._other_users_unpatched=recovery.other_users  # setUp patches other_users out
import android_profiles as profiles


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.snapshot=dict(id='old-id',name='lepton-steamlaunch-123',data='/profile',kind='running',activity='active session',owner=None)
        self.stack=contextlib.ExitStack();self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(recovery.host,'launcher_lock',return_value=contextlib.nullcontext()))
        self.stack.enter_context(patch.object(recovery,'other_users'))
        self.stack.enter_context(patch.object(recovery.containers,'inspect_owned',return_value={'State':{'Running':True}}))

    def ui(self,choice='stop',confirmed=True):
        return types.SimpleNamespace(choose=Mock(return_value=choice),ask=Mock(return_value=confirmed),show=Mock())

    def test_dialogs_come_from_the_runtime_not_leptrons_gui(self):
        # Phase 2b: a launch never loads lepton-manage-games to ask the player.
        before=set(sys.modules)
        calls=[]
        with patch.dict(os.environ,{'DISPLAY':':9','LEPTON_DIALOG':'zenity'}), \
                patch.object(recovery.shutil,'which',return_value='/usr/bin/zenity'), \
                patch.object(recovery.host,'run_bounded',side_effect=lambda args,**_: calls.append(args) or
                             types.SimpleNamespace(returncode=0,stdout='stop\n')):
            ui=recovery.interface()
            self.assertEqual(ui.choose('Pick',[('details','Details'),('stop','Stop')]),'stop')
            self.assertTrue(ui.ask('Stop it?','Stop previous session'))
        self.assertEqual(type(ui).__module__,'lepton_dialogs')
        self.assertEqual([args[0] for args in calls],['zenity','zenity'])
        self.assertIn('--title=Leptron: previous session',calls[1])
        self.assertFalse({name for name in set(sys.modules)-before if 'manage' in name or 'dialogs'==name})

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
            self.assertIn('lepton-runtime stop lepton-steamlaunch-123',str(error.exception))
            self.assertIn('leptron containers stop lepton-steamlaunch-123',str(error.exception))
            self.assertIn('Leptron: Manage Games',str(error.exception));stop.assert_not_called()

    def test_profile_used_by_another_container_names_only_that_container(self):
        # leptron run (context 4084590530) while a Steam launch (AppID 3000000001) of the same profile runs.
        rows=[dict(name='lepton-steamlaunch-3000000001',data='/profile')]
        snapshot=dict(self.snapshot,name='lepton-steamlaunch-4084590530',kind='absent')
        argv=['lepton_session_recovery.py','--name','lepton-steamlaunch-4084590530','--data','/profile','--check']
        stderr=io.StringIO()
        with patch.object(recovery,'other_users',recovery.__dict__['_other_users_unpatched']), \
                patch.object(recovery,'probe',return_value=snapshot), \
                patch.object(recovery.containers,'inventory',return_value=rows), \
                patch.object(sys,'argv',argv), contextlib.redirect_stderr(stderr):
            self.assertEqual(recovery.main(),1)
        text=stderr.getvalue()
        self.assertIn('lepton-runtime stop lepton-steamlaunch-3000000001',text)
        self.assertNotIn('4084590530',text)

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


class LauncherRecoveryTests(unittest.TestCase):
    def test_confirmed_recovery_relaunch_owns_all_temporary_resources(self):
        self.recover_and_relaunch(direct_apk=False)

    def test_direct_apk_recovery_keeps_prepared_apk_in_its_owned_prefix(self):
        self.recover_and_relaunch(direct_apk=True)

    def recover_and_relaunch(self,direct_apk):
        """One real launcher invocation, including the actual recovery flow.

        Substitute the dialog and container/hardware boundary, not determine_app,
        setup_container, recovery, locking, prefix ownership or teardown.
        """
        with tempfile.TemporaryDirectory() as directory:
            work=Path(directory);tool=work/'tool';tool.mkdir()
            shutil.copy2(ROOT/'compat_tool/lepton',tool/'lepton')
            shutil.copytree(ROOT/'compat_tool/liblepton',tool/'liblepton')
            (tool/'tools').mkdir();(work/'bin').mkdir()
            # The real per-profile lock (lepton_runtime.py hold-lock) and what it imports.
            for name in ('lepton_runtime.py','lepton_bundle_lib.py','android_profiles.py','android_library.py','lepton_host.py','lepton_library_core.py','lepton_reset.py','lepton_steam.py'):
                shutil.copy2(ROOT/'compat_tool/tools'/name,tool/'tools'/name)
            # Shell-launched helpers must use this matrix interpreter too.
            (work/'bin/python3').symlink_to(sys.executable)
            home=work/'home';home.mkdir(mode=0o700)
            runtime=work/'runtime';runtime.mkdir(mode=0o700)
            profile=work/'profile';profile.mkdir()
            for name in ('save','lepton-runtime-fingerprint','lepton-managed.json'):
                (profile/name).write_text('preserve '+name)
            before={p.name:(p.read_bytes(),p.stat().st_ino) for p in profile.iterdir()}
            with tempfile.TemporaryDirectory(prefix='lepton-context.',dir='/tmp') as old:
                (work/'old-prefix').write_text(old)
                (work/'state').write_text('old')
                # Actual recovery and its CLI run in the launcher subprocess.
                # Model central stop and the old owner's prefix cleanup at the
                # external boundary, so reusing that prefix fails deterministically.
                helper='''import os,sys,json,shutil
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,REPO_TOOLS)
import lepton_session_recovery as r
assert Path(sys.executable).resolve()==Path(os.environ['RECOVERY_PYTHON']).resolve()
w=Path(os.environ['RECOVERY_WORK'])
def probe(name,data):
    if (w/'state').read_text()=='absent':return dict(kind='absent',name=name,data=data)
    return dict(kind='running',id='old-id',name=name,data=data,activity='active session',owner=None)
def stop(identifier,yes=False):
    assert identifier=='old-id' and yes
    assert (w/'confirmed').exists()
    shutil.rmtree((w/'old-prefix').read_text())
    (w/'state').write_text('stopped')
def remove(row):
    assert row['id']=='old-id' and (w/'state').read_text()=='stopped'
    (w/'state').write_text('absent')
class UI:
    def choose(self,*a,**k):return 'stop'
    def ask(self,*a,**k):
        (w/'confirmed').touch();return True
with patch.object(r,'probe',side_effect=probe), patch.object(r,'other_users'), patch.object(r,'interface',return_value=UI()), patch.object(r.containers,'inspect_owned'), patch.object(r.containers,'stop',side_effect=stop), patch.object(r.containers,'remove_stopped',side_effect=remove):
    sys.exit(r.main())
'''.replace('REPO_TOOLS',repr(str(ROOT/'compat_tool/tools')))
                (tool/'tools/lepton_session_recovery.py').write_text(helper)
                (tool/'tools/lepton_lifecycle.py').write_text('''import os,sys
from pathlib import Path
w=Path(os.environ['RECOVERY_WORK'])
if sys.argv[1]=='arm':
    prefix=Path(sys.argv[sys.argv.index('--prefix')+1])
    assert prefix.is_dir() and str(prefix)!=(w/'old-prefix').read_text()
    assert all((prefix/name).is_file() for name in ('ipconfig.txt','app.rc','zygote.rc'))
    if os.environ.get('RECOVERY_DIRECT_APK'):
        assert (prefix/'tmp/game.apk').read_text()=='fixture apk'
    (w/'guardian-prefix').write_text(str(prefix))
    print(w/'record.json')
else:(w/'state').write_text('absent')
''')
                podman=work/'bin/podman'
                podman.write_text('''#!/bin/bash
case "$1 ${2:-}" in
    'container exists') [[ "$(cat "$RECOVERY_WORK/state")" != absent ]]; exit $? ;;
    'inspect -f') cat "$RECOVERY_WORK/old-prefix" ;;
esac
''');podman.chmod(0o755)
                systemctl=work/'bin/systemctl';systemctl.write_text('#!/bin/sh\nexit 1\n');systemctl.chmod(0o755)
                # Provide the process group with start_new_session below. CI's
                # util-linux need not include the launcher's setpgid executable.
                setpgid=work/'bin/setpgid'
                setpgid.write_text('#!/bin/sh\necho "unexpected setpgid invocation" >&2\nexit 99\n');setpgid.chmod(0o755)
                # Keep the launcher orchestration and setup_container intact.
                # The networking write is the production ipconfig redirection.
                mounts=(ROOT/'compat_tool/liblepton/mounting.sh').read_text()
                ipconfig=next(line.strip() for line in mounts.splitlines() if 'generate_ipconfig_txt >' in line)
                with (tool/'liblepton/liblepton.sh').open('a') as stream:
                    stream.write('''
lepton_library_resolve() { :; }
get_app_id() { echo org.andstatus.game2048; }; get_app_activity() { echo .Main; }
print_apk_info() { :; }; ensure_permissions_ok() { :; }; autobake() { :; }
check_host_gpu() { :; }; check_kept_app_data() { :; }; enable_vulkan_layers() { :; }
setup_mounts() { :; }; setup_podman_base() { :; }; setup_podman_network() { :; }; setup_props() { :; }
generate_ipconfig_txt() { echo network-config; }
setup_podman_mounts() { '''+ipconfig+'''; }
generate_app_launch_rc() { echo app > "$(prefix)/app.rc"; }
generate_zygote_launch_rc() { echo zygote > "$(prefix)/zygote.rc"; }
list_live_contexts() { [[ "$(cat "$RECOVERY_WORK/state")" != old ]] || echo "${RECOVERY_CONTEXT:-steamlaunch-123}"; }
start_container() {
    [[ "$LEPTON_PREFIX_OWNED" == "$LEPTON_PREFIX" ]]
    [[ "$(cat "$RECOVERY_WORK/state")" == absent ]]
    echo "$LEPTON_PREFIX" > "$RECOVERY_WORK/new-prefix"
    echo new > "$RECOVERY_WORK/state"
}
app_install_needed() { return 1; }; auto_install_apps() { :; }
wait_for_container() { [[ -f "$(prefix)/ipconfig.txt" ]]; }
dump_logcat() { :; }; ndk_note_early_exit() { :; }; remove_baked_workdirs() { :; }
''')
                environment=dict(PATH=str(work/'bin')+':/usr/bin:/bin',HOME=str(home),TERM='dumb',
                                 XDG_RUNTIME_DIR=str(runtime),RECOVERY_WORK=str(work),
                                 IS_PARENT='true',RECOVERY_PYTHON=sys.executable,
                                 SteamAppId='123',STEAM_COMPAT_DATA_PATH=str(profile))
                command=['bash',str(tool/'lepton'),'waitforexitandrun','steamlaunch-123']
                if direct_apk:
                    apk=work/'game.apk';apk.write_text('fixture apk')
                    environment.pop('SteamAppId')
                    environment.update(RECOVERY_CONTEXT='game.apk',RECOVERY_DIRECT_APK='1')
                    command=['bash',str(tool/'lepton'),'start',str(apk)]
                result=subprocess.run(command,
                                      env=environment,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                      start_new_session=True,timeout=20)
                self.assertEqual(result.returncode,0,result.stdout)
                self.assertTrue((work/'confirmed').exists(),result.stdout)
                self.assertFalse(Path(old).exists())
                new=(work/'new-prefix').read_text().strip()
                self.addCleanup(shutil.rmtree,new,True)
                self.assertNotEqual(new,old)
                self.assertEqual((work/'guardian-prefix').read_text(),new)
                self.assertFalse(Path(new).exists(),'replacement teardown must remove its own prefix')
                self.assertEqual((work/'state').read_text(),'absent')
                self.assertEqual({p.name:(p.read_bytes(),p.stat().st_ino) for p in profile.iterdir()},before)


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
