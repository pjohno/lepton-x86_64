#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Actual shell functions/engines and the production read-only completion backend."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time
import unittest
ROOT=Path(__file__).resolve().parents[1];TOOLS=ROOT/'compat_tool/tools'
sys.path.insert(0,str(TOOLS))
loader=importlib.machinery.SourceFileLoader('completion_fixtures',str(ROOT/'tests/test-profile-management.py'))
F=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(F)
import leptron_completion as completion

class CompletionTests(F.ProfileCase):
    def setUp(self):
        super().setUp()
        self.app(pkg='org.andstatus.game2048',name='2048')
        self.bin=self.home/'bin';self.bin.mkdir()
        (self.bin/'leptron').symlink_to(TOOLS/'leptron')
        os.environ['PATH']=str(self.bin)+os.pathsep+os.environ['PATH']

    def query(self,*words):
        p=self.leptron('__complete',*words)
        self.assertEqual(p.stderr,'')
        return p.stdout.splitlines()

    def test_dynamic_packages_partial_matching_and_live_changes(self):
        self.assertEqual(self.query('add-to-s'),['add-to-steam'])
        self.assertEqual(self.query('add-to-steam','org.and'),['org.andstatus.game2048'])
        self.assertEqual(self.query('run','org.no'),[])
        self.app(pkg='org.example.second',name='Second')
        self.assertIn('org.example.second',self.query('run','org.'))
        shutil.rmtree(self.root/'org.example.second')
        self.assertNotIn('org.example.second',self.query('run','org.'))

    def test_contextual_steam_menu_and_app_data_ids(self):
        apk=self.root/'org.andstatus.game2048/org.andstatus.game2048.apk'
        appid=self.steam_appid(apk,'2048');self.shortcut(self.user,appid,'2048',apk)
        self.assertEqual(self.query('add-to-steam','org.and'),['org.andstatus.game2048'])  # other account is eligible
        shutil.rmtree(self.other_user.parent)
        self.assertEqual(self.query('add-to-steam','org.and'),[])
        self.assertEqual(self.query('remove-from-steam','org.and'),['org.andstatus.game2048'])
        self.assertEqual(self.query('add-to-menu','org.and'),['org.andstatus.game2048'])
        self.assertEqual(self.query('remove-from-menu','org.and'),[])
        path=self.profile(self.compat/str(appid),package='org.andstatus.game2048',managed=True)
        self.assertIn('steam-'+str(appid),self.query('profiles','info','steam-'))
        self.assertEqual(self.query('tools','set-'),['set-default'])
        self.assertEqual(self.query('--shell=bash','run',"'org.and"),['org.andstatus.game2048'])
        self.assertIn('--standalone',self.query('reset','org.andstatus.game2048','--sta'))

    def test_filename_completion_and_nested_options(self):
        (self.home/'A game.apk').write_text('apk');(self.home/'update.APKM').write_text('split')
        (self.home/'archive.xapk').write_text('xapk')
        (self.home/'notes.txt').write_text('not an APK');(self.home/'APK folder').mkdir()
        rows=self.query('install',str(self.home)+'/')
        self.assertIn(str(self.home/'A game.apk'),rows);self.assertIn(str(self.home/'update.APKM'),rows)
        self.assertIn(str(self.home/'archive.xapk'),rows)
        self.assertIn(str(self.home/'APK folder')+'/',rows);self.assertNotIn(str(self.home/'notes.txt'),rows)
        self.assertEqual(self.query('config','org.andstatus.game2048','share-'),['share-add','share-remove'])
        self.assertEqual(self.query('profiles','reset','--dr'),['--dry-run'])
        self.assertEqual(self.query('install','--up'),['--update'])

    def test_unavailable_library_silent_fast_and_read_only(self):
        before=F.tree(self.home)
        start=time.monotonic();self.query('run','org.and')
        self.assertLess(time.monotonic()-start,2)
        self.assertFalse(self.podman_log.exists())
        # Ignore no files: the query must not create settings, locks or caches.
        self.assertEqual(F.tree(self.home),before)
        moved=self.home/'disconnected';self.root.rename(moved)
        self.assertEqual(self.query('run','org.and'),[])
        self.assertEqual(self.query('profiles','info',''),[])
        self.assertFalse(self.root.exists())

    def test_bash_actual_function_completes_commands_packages_and_nested_flags(self):
        definition=TOOLS/'completions/leptron.bash'
        for words,wanted in ((['leptron','add-to-s'],'add-to-steam'),(['leptron','add-to-steam','org.and'],'org.andstatus.game2048'),(['leptron','profiles','reset','--dr'],'--dry-run'), (['leptron','run','org.andstatus.game2048','--tool-'],'--tool-id'), (['leptron','containers','st'],'stop')):
            command='source '+shlex.quote(str(definition))+'; COMP_WORDS=('+shlex.join(words)+'); COMP_CWORD='+str(len(words)-1)+'; _leptron_complete; printf "%s\\n" "${COMPREPLY[@]}"'
            p=subprocess.run(['bash','--noprofile','--norc','-c',command],text=True,capture_output=True)
            self.assertEqual(p.returncode,0,p.stderr);self.assertIn(wanted,p.stdout.splitlines())

    def shell(self,name):
        path=shutil.which(name)
        if not path:
            if os.environ.get('LEPTON_REQUIRE_SHELL_TESTS'):self.fail(name+' required for shell completion validation')
            self.skipTest(name+' unavailable; required in the dedicated CI shell job')
        return path

    def test_fish_actual_completion_engine(self):
        fish=self.shell('fish')
        (self.home/'A game.apk').write_text('apk')
        for line,wanted in ((('leptron install '+str(self.home)+'/A\\ ga'),str(self.home/'A game.apk')),('leptron tools ','set-default'),('leptron add-to-s','add-to-steam'),('leptron add-to-steam org.and','org.andstatus.game2048'),('leptron tools set-','set-default'),('leptron containers st','stop'),('leptron run org.andstatus.game2048 --tool-','--tool-id')):
            code='source '+shlex.quote(str(TOOLS/'completions/leptron.fish'))+'; complete -C '+shlex.quote(line)
            p=subprocess.run([fish,'--no-config','-c',code],text=True,capture_output=True)
            self.assertEqual(p.returncode,0,p.stderr);self.assertIn(wanted,[v.split('\t')[0] for v in p.stdout.splitlines()])

    def test_zsh_actual_function_and_argument_expansion(self):
        zsh=self.shell('zsh')
        for words,wanted in ((['leptron','add-to-s'],'add-to-steam'),(['leptron','add-to-steam','org.and'],'org.andstatus.game2048'),(['leptron','tools','set-'],'set-default'),(['leptron','containers','st'],'stop'),(['leptron','run','org.andstatus.game2048','--tool-'],'--tool-id')):
            # Capture the arguments passed to Zsh's completion API; all parsing,
            # backend queries, quoting and array expansion execute in real Zsh.
            code='compadd() { print -rl -- "${suggestions[@]}"; }; words=('+shlex.join(words)+'); CURRENT='+str(len(words))+'; source '+shlex.quote(str(TOOLS/'completions/_leptron'))
            p=subprocess.run([zsh,'-f','-c',code],text=True,capture_output=True)
            self.assertEqual(p.returncode,0,p.stderr);self.assertIn(wanted,p.stdout.splitlines())

    def test_zsh_actual_tab_keys_expand_command_and_package(self):
        self.zsh_tab_keys()

    def test_zsh_actual_tab_keys_ignore_insecure_completion_directories(self):
        self.zsh_tab_keys(insecure=True)

    def zsh_tab_keys(self,insecure=False):
        import pty,select,signal
        zsh=self.shell('zsh')
        # The checkout's parent directories may be group-writable on CI.
        # Test the actual shipped definition from an owned private directory,
        # independently of the runner's checkout permissions.
        definitions=self.home/'zsh-completions';definitions.mkdir(mode=0o700)
        shutil.copyfile(TOOLS/'completions/_leptron',definitions/'_leptron')
        paths=[definitions]
        sentinel=self.home/'untrusted-completion-loaded'
        if insecure:
            untrusted=self.home/'insecure-completions';untrusted.mkdir();untrusted.chmod(0o777)
            (untrusted/'_leptron').write_text('#compdef leptron\nprint untrusted > '+shlex.quote(str(sentinel))+'\n')
            paths.insert(0,untrusted)
        pid,master=pty.fork()
        if pid==0:
            os.execve(zsh,[zsh,'-f','-i'],dict(os.environ,TERM='xterm'))
        output=b''
        def read_until(marker):
            nonlocal output
            until=time.monotonic()+10
            while marker not in output and time.monotonic()<until:
                if select.select([master],[],[],.1)[0]:
                    try:chunk=os.read(master,65536)
                    except OSError as error:
                        import errno
                        if error.errno==errno.EIO:break  # child exited; report its transcript
                        raise
                    if not chunk:break
                    output+=chunk
            self.assertIn(marker,output,output.decode(errors='replace'))
        try:
            definition=' '.join(shlex.quote(str(path)) for path in paths)
            # Readiness must follow successful registration and ZLE startup.
            # Split the marker so terminal echo cannot satisfy read_until.
            # -i skips insecure ambient paths; it never trusts their contents
            # (-u would). The private production definition must be registered.
            code="fpath=("+definition+" $fpath); autoload -Uz compinit; compinit -D -i && [[ ${_comps[leptron]-} == _leptron ]] || exit 1; _capture() { print -r -- CAPTURE:$BUFFER; BUFFER=''; zle accept-line; }; zle -N _capture; bindkey '^X' _capture; zle-line-init() { print -r -- SHELL_''READY; }; zle -N zle-line-init"
            os.write(master,(code+'\n').encode());read_until(b'SHELL_READY\r\n')
            output=b''
            os.write(master,b'leptron add-to-s\torg.and\t\x18')
            read_until(b'CAPTURE:leptron add-to-steam org.andstatus.game2048')
            (self.home/'A game.apk').write_text('apk')
            output=b''
            os.write(master,('leptron install '+str(self.home)+'/A\\ ga\t\x18').encode())
            read_until(('CAPTURE:leptron install '+str(self.home)+'/A\\ game.apk').encode())
            (self.home/'A folder').mkdir()
            output=b''
            os.write(master,('leptron install '+str(self.home)+'/A\\ fo\tinside.apkm\x18').encode())
            read_until(('CAPTURE:leptron install '+str(self.home)+'/A\\ folder/inside.apkm').encode())
            self.assertFalse(sentinel.exists(),'Zsh loaded an insecure completion definition')
        finally:
            try:os.kill(pid,signal.SIGKILL)
            except ProcessLookupError:pass
            os.waitpid(pid,0);os.close(master)

    def test_real_installed_tool_ids_and_menu_eligibility_update_live(self):
        loader=importlib.machinery.SourceFileLoader('completion_game_fixtures',str(ROOT/'tests/test-game-management.py'))
        fixture=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(fixture)
        runtime=fixture.GameTests.tool(self)
        custom=self.profile(runtime/'custom-data/org.andstatus.game2048',package='org.andstatus.game2048',managed=True)
        data=json.loads(self.leptron('profiles','list','--json','--no-sizes').stdout)
        custom_id=next(p['id'] for p in data['profiles'] if p['path']==str(custom))
        self.assertIn(custom_id,self.query('profiles','info',''))
        self.assertEqual(self.query('tools','set-default','game_'),['game_runtime'])
        self.assertEqual(self.query('tools','rem'),['remove'])
        self.assertEqual(self.query('tools','remove','game_'),['game_runtime'])
        self.assertEqual(self.query('tools','remove','game_runtime','game_'),['game_runtime'])
        self.assertEqual(self.query('tools','remove','game_runtime','--ex'),['--execute'])
        (runtime/'compat_tool/images/rootfs/system/build.prop').unlink()
        self.assertEqual(self.query('tools','remove','game_'),['game_runtime'])
        (runtime/'compat_tool/images/rootfs/system/build.prop').write_text('fixture')
        self.assertEqual(self.query('add-to-menu','org.andstatus.game2048','--tool-id','game_'),['game_runtime'])
        code='source '+shlex.quote(str(TOOLS/'completions/leptron.bash'))+'; COMP_WORDS=(leptron add-to-menu org.andstatus.game2048 --tool-id = game_); COMP_CWORD=5; _leptron_complete; printf \"%s\\n\" \"${COMPREPLY[@]}\"'
        result=subprocess.run(['bash','--noprofile','--norc','-c',code],text=True,capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(result.stdout.splitlines(),['game_runtime'])
        self.leptron('add-to-menu','org.andstatus.game2048','--tool-id','game_runtime')
        self.assertEqual(self.query('add-to-menu','org.and'),[])
        self.assertEqual(self.query('remove-from-menu','org.and'),['org.andstatus.game2048'])
        self.leptron('remove-from-menu','org.andstatus.game2048','--yes')
        self.assertEqual(self.query('add-to-menu','org.and'),['org.andstatus.game2048'])

    def test_completion_never_recovers_a_default_transaction(self):
        import lepton_steam
        manager=lepton_steam.manage_module()
        manager.CONFIG.mkdir(parents=True,exist_ok=True)
        journal=manager.CONFIG/'.default-transaction.json';journal.write_text('invalid pending transaction')
        before=F.tree(self.home)
        self.assertEqual(self.query('tools','set-default',''),[])
        self.assertEqual(F.tree(self.home),before)

    def test_user_level_install_is_owned_and_does_not_edit_shell_config(self):
        rc=self.home/'.bashrc';rc.write_text('user configuration')
        completion.install()
        bash=Path(os.environ['XDG_DATA_HOME'])/'bash-completion/completions/leptron'
        zsh=Path(os.environ['XDG_DATA_HOME'])/'zsh/site-functions/_leptron'
        fish=Path(os.environ['XDG_CONFIG_HOME'])/'fish/completions/leptron.fish'
        for path in (bash,zsh,fish):self.assertIn('LEPTRON_COMPLETION=1',path.read_text())
        bash.write_text('user-owned completion');completion.install()
        self.assertEqual(bash.read_text(),'user-owned completion');self.assertEqual(rc.read_text(),'user configuration')

if __name__=='__main__':unittest.main()
