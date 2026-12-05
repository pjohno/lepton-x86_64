#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Install/update intent and preservation, against real production CLI processes."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import sys
import time
import unittest
ROOT=Path(__file__).resolve().parents[1];TOOLS=ROOT/'compat_tool/tools';sys.path.insert(0,str(TOOLS))
loader=importlib.machinery.SourceFileLoader('existing_install_fixtures',str(ROOT/'tests/test-game-management.py'))
G=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(G)
F=G.F
import android_library as lib
import lepton_menu as menu

class ExistingInstallTests(F.ProfileCase):
    tool=G.GameTests.tool

    def interact(self,source,answer,change=None):
        master,slave=pty.openpty()
        p=subprocess.Popen([sys.executable,'-B',str(TOOLS/'leptron'),'install',str(source)],stdin=slave,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        os.close(slave);prefix=b''
        try:
            deadline=time.monotonic()+15
            while b'[y/N]' not in prefix and time.monotonic()<deadline:
                if select.select([p.stdout],[],[],.1)[0]:
                    chunk=os.read(p.stdout.fileno(),4096)
                    if not chunk:break
                    prefix+=chunk
            self.assertIn(b'[y/N]',prefix)
            if change:change()
            os.write(master,(answer+'\n').encode())
            output,error=p.communicate(timeout=20)
            return p.returncode,(prefix+output).decode(),error.decode()
        finally:
            if p.poll() is None:p.kill()
            p.communicate();os.close(master)

    def test_first_install_dry_run_does_not_create_library_or_settings(self):
        lib.forget();source=self.apk('first.apk')
        target=self.home/'Android_Library'
        self.assertFalse(target.exists())
        result=self.leptron('install',str(source),'--dry-run')
        self.assertIn('Would store',result.stdout)
        self.assertFalse(target.exists());self.assertIsNone(lib.configured())

    def test_new_and_identical_packages_ignore_filename(self):
        source=self.apk('com.other.fake-name-version99.apk',version=1)
        self.leptron('install',str(source))
        self.assertEqual([p.name for p in lib.app_entries(self.root)],[F.PACKAGE])
        renamed=self.home/'arbitrary renamed file.apk';shutil.copyfile(source,renamed)
        before=F.tree(self.root)
        result=self.leptron('install',str(renamed))
        self.assertIn('already installed',result.stdout)
        self.assertEqual(F.tree(self.root),before)

    def test_noninteractive_requires_update_intent_even_with_yes(self):
        self.app();newer=self.apk('arbitrary.apk',version=2);before=F.tree(self.root)
        for flags in ([],['--yes']):
            result=self.leptron('install',str(newer),*flags,check=False)
            self.assertNotEqual(result.returncode,0);self.assertIn('Explicit update intent',result.stderr)
            self.assertIn('existing 1 (1), proposed 2 (2)',result.stdout)
            self.assertEqual(F.tree(self.root),before)
        self.leptron('install',str(newer),'--dry-run');self.assertEqual(F.tree(self.root),before)
        self.leptron('install',str(newer),'--update')
        self.assertEqual(lib.load_candidate(self.root/F.PACKAGE,lib.load_app(self.root,F.PACKAGE)[1])['config']['version_code'],2)
        before=F.tree(self.root)
        self.assertIn('already prepared',self.leptron('install',str(newer)).stdout)
        self.assertEqual(F.tree(self.root),before)

    def test_interactive_confirmation_and_cancellation(self):
        self.app();newer=self.apk('newer.apk',version=2);before=F.tree(self.root)
        for answer in ('n',''):
            rc,output,error=self.interact(newer,answer)
            self.assertNotEqual(rc,0);self.assertIn('Cancelled',error);self.assertEqual(F.tree(self.root),before)
        rc,output,error=self.interact(newer,'y')
        self.assertEqual(rc,0,error);self.assertIn('Update prepared',output);self.assertNotIn('Next:',output)
        self.assertEqual(lib.load_app(self.root,F.PACKAGE)[1]['version_code'],1)
        lib.promote_candidate(self.root/F.PACKAGE)
        self.assertEqual(lib.load_app(self.root,F.PACKAGE)[1]['version_code'],2)
        self.assertTrue((self.root/F.PACKAGE/lib.PREVIOUS/(F.PACKAGE+'.apk')).exists())

    def test_conflicts_downgrades_and_format_switches_preserve_existing(self):
        self.install(self.apk('existing.apk',version=2));before=F.tree(self.root)
        for source in (self.apk('older.apk',version=1),self.apk('different.apk',version=2),self.bundle('other.apkm',version=3)):
            for flags in ([],['--update']):
                result=self.leptron('install',str(source),*flags,check=False)
                self.assertNotEqual(result.returncode,0);self.assertEqual(F.tree(self.root),before)
        self.leptron('update',str(self.apk('explicit-replacement.apk',version=2)),'--replace-same-version')
        self.assertIsNotNone(lib.load_candidate(self.root/F.PACKAGE,lib.load_app(self.root,F.PACKAGE)[1]))

    def test_apkm_update_keeps_one_entry(self):
        self.leptron('install',str(self.bundle('one.apkm',version=1)))
        self.leptron('install',str(self.bundle('renamed-later.apkm',version=2)),'--update')
        self.assertEqual(len(list(lib.app_entries(self.root))),1)
        _,active,_=lib.load_app(self.root,F.PACKAGE)
        self.assertEqual(lib.load_candidate(self.root/F.PACKAGE,active)['config']['version_code'],2)

    def test_changed_file_or_library_during_confirmation_is_refused(self):
        self.app()
        for which in ('file','library'):
            source=self.apk(which+'.apk',version=2)
            snapshot=[]
            def mutate():
                if which=='file':self.apk(which+'.apk',version=3)
                else:self.install(self.apk('other-update.apk',version=3),mode='update')
                snapshot.append(F.tree(self.root))
            rc,output,error=self.interact(source,'yes',mutate)
            self.assertNotEqual(rc,0);self.assertIn('changed since inspection',error)
            self.assertEqual(F.tree(self.root),snapshot[0])

    def test_update_preserves_all_launchers_settings_artwork_and_app_data(self):
        self.world();self.tool()
        apk=self.root/F.PACKAGE/(F.PACKAGE+'.apk')
        vdf=self.user/'shortcuts.vdf'
        vdf.write_bytes(b'\x00shortcuts\x00'+F.add_game.shortcut_entry(0,self.appid,'My custom name',apk,'USER_OPTION=1 %command%')+b'\x08\x08')
        config=self.steam/'config/config.vdf';config.parent.mkdir(exist_ok=True)
        config.write_text('"CompatToolMapping" { "'+str(self.appid)+'" { "name" "game_runtime" "priority" "250" } }')
        grid=self.user/'grid';grid.mkdir();(grid/(str(self.appid)+'.png')).write_bytes(b'owned-artwork')
        self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime')
        for index,state in enumerate(('both','steam','none','menu'),2):
            with self.subTest(state=state):
                if state=='steam':self.leptron('remove-from-menu',F.PACKAGE,'--yes')
                if state=='none':self.leptron('remove-from-steam',F.PACKAGE,'--yes')
                if state=='menu':self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime')
                paths=(self.steam,Path(os.environ['XDG_DATA_HOME']),self.standalone)
                snapshots=[F.tree(path) for path in paths]
                self.leptron('install',str(self.apk('revision-'+str(index)+'.apk',version=index)),'--update')
                self.assertEqual([F.tree(path) for path in paths],snapshots)
                self.assertEqual(len(list(lib.app_entries(self.root))),1)

    def test_launcher_add_is_idempotent_for_account_and_preserves_configuration(self):
        self.world();self.tool()
        config=self.steam/'config/config.vdf';config.parent.mkdir(exist_ok=True)
        config.write_text('"CompatToolMapping" { "'+str(self.appid)+'" { "name" "game_runtime" } }')
        for flags in ([],['--tool-id','game_runtime']):
            before=F.tree(self.steam)
            result=self.leptron('add-to-steam',F.PACKAGE,'--userdata',str(self.user.parent),'--name','Another name',*flags)
            self.assertIn('Already in Steam',result.stdout);self.assertEqual(F.tree(self.steam),before)
        before_steam=F.tree(self.steam)
        self.assertNotEqual(self.leptron('add-to-steam',F.PACKAGE,'--userdata',str(self.user.parent),'--tool-id','different-tool',check=False).returncode,0)
        self.assertEqual(F.tree(self.steam),before_steam)
        self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime')
        before=F.tree(Path(os.environ['XDG_DATA_HOME']))
        self.leptron('add-to-menu',F.PACKAGE)
        self.assertEqual(F.tree(Path(os.environ['XDG_DATA_HOME'])),before)
        self.assertNotEqual(self.leptron('add-to-menu',F.PACKAGE,'--tool-id','another-tool',check=False).returncode,0)
        self.assertEqual(F.tree(Path(os.environ['XDG_DATA_HOME'])),before)

if __name__=='__main__':unittest.main()
