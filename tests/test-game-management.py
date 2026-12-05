#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Game-level operations and real generated application-menu launchers."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
ROOT=Path(__file__).resolve().parents[1];TOOLS=ROOT/'compat_tool/tools';sys.path.insert(0,str(TOOLS))
loader=importlib.machinery.SourceFileLoader('game_fixtures',str(ROOT/'tests/test-profile-management.py'))
F=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(F)
import lepton_menu as menu
import lepton_retention as retention

class GameTests(F.ProfileCase):
    def tool(self):
        root=self.home/'Runtime';tools=root/'compat_tool/tools';tools.mkdir(parents=True)
        for source in TOOLS.glob('*.py'):shutil.copyfile(source,tools/source.name)
        for name in ('leptron','lepton-add-game'):shutil.copyfile(TOOLS/name,tools/name)
        for name in ('lepton','images/rootfs/system/build.prop','images/rootfs/vendor/build.prop','images/rootfs/system/framework/services.jar','sysbake/system/packages.xml'):
            path=root/'compat_tool'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('fixture')
        (root/'compat_tool/liblepton').mkdir()
        (root/'BUNDLE.json').write_text(json.dumps(dict(tool_id='game_runtime',bundle_id='v0.4.1-beta.1',gapps=False,ndk=False,widevine=False)))
        registrations=self.steam/'compatibilitytools.d';registrations.mkdir(exist_ok=True)
        (registrations/'game_runtime.vdf').write_text('"compatibilitytools" { "compat_tools" { "game_runtime" { "install_path" '+json.dumps(str(root/'compat_tool'))+' "display_name" "Test runtime" } } }')
        self.runlog=self.home/'run.json'
        F.library_tests.script(tools/'lepton-play',"#!/usr/bin/env bash\nexec python3 -c 'import json,os,sys; from pathlib import Path; Path(os.environ[\"GAME_RUN_LOG\"]).write_text(json.dumps(sys.argv[1:]))' \"$@\"\n")
        os.environ['GAME_RUN_LOG']=str(self.runlog)
        manager=F.lepton_steam.manage_module();entries=manager.valid_installs();self.assertEqual(len(entries),1)
        manager.refresh_desktop_dispatcher(entries[0])
        private=Path(os.environ['XDG_DATA_HOME'])/'lepton-commands'
        (private/'lepton-play').symlink_to(tools/'lepton-play')
        return root

    def test_add_menu_is_idempotent_and_launches_actual_desktop_exec(self):
        os.environ['XDG_DATA_HOME']=str(self.home/'Menu $d "q" 50%')
        self.app(name='2048 $test "quoted" 50%');self.tool()
        import base64
        artwork=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aHioAAAAASUVORK5CYII=')
        (self.root/F.PACKAGE/'icon.png').write_bytes(artwork)
        before=(self.root/F.PACKAGE/(F.PACKAGE+'.apk')).read_bytes()
        self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime')
        self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime')
        record=menu.lookup(self.library_id,F.PACKAGE);path=menu.filename(record['id'])
        self.assertEqual(list(menu.applications().glob('leptron-game-*.desktop')),[path])
        self.assertFalse((self.home/'Desktop').exists())
        text=path.read_text();self.assertIn('Categories=Game;',text);self.assertIn('Terminal=false',text)
        self.assertEqual((self.root/F.PACKAGE/(F.PACKAGE+'.apk')).read_bytes(),before)
        self.assertFalse((self.root/'compatdata').exists())
        gio=shutil.which('gio')
        if not gio and os.environ.get('LEPTON_REQUIRE_DESKTOP_TESTS'):self.fail('gio required for desktop launcher validation')
        if not gio:self.skipTest('gio needed to execute generated desktop commands; required on release validation host')
        result=subprocess.run([gio,'launch',str(path)],capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        until=time.monotonic()+5
        while not self.runlog.exists() and time.monotonic()<until:time.sleep(.02)
        self.assertTrue(self.runlog.exists(),text+result.stdout+result.stderr)
        args=json.loads(self.runlog.read_text());self.assertEqual(args[0],str(self.root/F.PACKAGE/(F.PACKAGE+'.apk')))
        self.assertIn('--tool',args);self.assertIn('Runtime',args[args.index('--tool')+1])
        self.assertIn('--data-root',args)
        self.assertEqual(Path(record['icon']).read_bytes(),artwork)
        self.leptron('remove-from-menu',F.PACKAGE,'--yes')
        self.assertFalse(Path(record['icon']).exists())
        self.assertEqual((self.root/F.PACKAGE/'icon.png').read_bytes(),artwork)

    def test_menu_remove_disconnected_library_and_unrelated_entry_protection(self):
        self.app();self.tool();self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime')
        record=menu.lookup(self.library_id,F.PACKAGE);path=menu.filename(record['id'])
        original=path.read_bytes();path.write_text('[Desktop Entry]\nName=User file\n')
        result=self.leptron('remove-from-menu',F.PACKAGE,'--yes',check=False)
        self.assertNotEqual(result.returncode,0);self.assertIn('User file',path.read_text())
        path.write_bytes(original)
        applications=menu.applications();saved=self.home/'original-applications';applications.rename(saved)
        elsewhere=self.home/'unrelated-applications';elsewhere.mkdir();foreign=elsewhere/path.name;foreign.write_bytes(original)
        applications.symlink_to(elsewhere,target_is_directory=True)
        self.assertNotEqual(self.leptron('remove-from-menu',F.PACKAGE,'--yes',check=False).returncode,0)
        self.assertEqual(foreign.read_bytes(),original)
        applications.unlink();saved.rename(applications)
        self.root.rename(self.home/'disconnected')
        self.leptron('remove-from-menu',F.PACKAGE,'--yes');self.assertFalse(path.exists())

    def test_external_deletion_and_new_launcher_no_clobber(self):
        self.app();self.tool();identity=menu.key(self.library_id,F.PACKAGE)
        menu.applications().mkdir(parents=True,exist_ok=True);path=menu.filename(identity)
        path.write_text('user-created')
        self.assertNotEqual(self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime',check=False).returncode,0)
        self.assertEqual(path.read_text(),'user-created');path.unlink()
        self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime');path.unlink()
        self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime');self.assertTrue(path.exists())
        path.unlink();self.leptron('remove-from-menu',F.PACKAGE,'--yes')
        self.assertIsNone(menu.lookup(self.library_id,F.PACKAGE))

    def test_reset_requires_explicit_multiple_data_selection_and_preserves_launchers(self):
        self.world();before=F.tree(self.standalone)
        self.assertNotEqual(self.leptron('reset',F.PACKAGE,'--yes',check=False).returncode,0)
        self.leptron('reset',F.PACKAGE,'--steam','--yes')
        self.assertEqual(F.tree(self.standalone),before)
        self.assertTrue((self.root/F.PACKAGE/(F.PACKAGE+'.apk')).exists())
        self.assertTrue(F.lepton_steam.all_shortcuts(self.steam)[0])
        self.leptron('reset',F.PACKAGE,'--standalone','--dry-run');self.assertEqual(F.tree(self.standalone),before)
        self.leptron('reset',F.PACKAGE,'--standalone','--yes')
        self.assertTrue((self.standalone/'external/Documents/note.txt').exists())
        self.assertTrue((self.standalone/'baked'/F.profiles.FINGERPRINT).exists())

    def test_uninstall_defaults_still_refuse_launchers_and_explicit_removal_retains_data(self):
        self.world();self.tool();self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime')
        self.assertNotEqual(self.leptron('uninstall',F.PACKAGE,'--yes',check=False).returncode,0)
        self.leptron('uninstall',F.PACKAGE,'--remove-launchers','--yes')
        self.assertTrue(self.managed.exists());self.assertTrue(self.standalone.exists())
        self.assertEqual(len(retention.read_all()),2);self.assertEqual(menu.records(),[])
        self.assertEqual(F.lepton_steam.all_shortcuts(self.steam)[0],[])

    def test_real_cli_recovery_after_reinstall_and_changed_steam_appid(self):
        self.world();root=self.tool();fp=F.profiles.runtime_fingerprint(root/'compat_tool')
        for path in (self.managed,self.standalone):(path/'baked'/F.profiles.FINGERPRINT).write_text(fp)
        self.leptron('uninstall',F.PACKAGE,'--remove-launchers','--yes')
        saved=retention.read_all();self.app(name='Changed label')
        standalone=next(r for r in saved if r['launch']=='standalone')
        self.assertNotEqual(self.leptron('run',F.PACKAGE,'--dry-run',check=False).returncode,0)
        self.leptron('retained','recover',standalone['id'],'--tool-id','game_runtime','--yes')
        steam=next(r for r in saved if r['launch']=='steam')
        apk=self.root/F.PACKAGE/(F.PACKAGE+'.apk');appid=self.steam_appid(apk,'Changed label')
        self.shortcut(self.user,appid,'Changed label',apk)
        config=self.steam/'config/config.vdf';config.parent.mkdir(exist_ok=True)
        config.write_text('"CompatToolMapping" { "'+str(appid)+'" { "name" "game_runtime" } }')
        original=config.read_bytes();before=F.tree(self.managed)
        self.leptron('retained','recover',steam['id'],'--tool-id','game_runtime','--appid',str(appid),'--steam-user','123','--yes')
        self.assertEqual(config.read_bytes(),original)
        self.assertEqual(F.tree(self.compat/str(appid)),before);self.assertFalse(self.managed.exists())

    def test_library_reset_removes_owned_menu_and_preserves_unrelated_entries(self):
        self.world();self.tool();self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime')
        unrelated=menu.applications()/'my-game.desktop';unrelated.write_text('user launcher')
        self.leptron('library','reset','--yes')
        self.assertEqual(menu.records(),[]);self.assertEqual(unrelated.read_text(),'user launcher')
        self.assertTrue((self.root/'Container_Storage').exists() or (self.root/F.lib.STORAGE).exists())
        self.assertFalse(self.managed.exists());self.assertFalse(self.standalone.exists())

    def test_menu_runtime_fallback_requires_exact_original_fingerprint(self):
        self.app();root=self.tool();self.leptron('add-to-menu',F.PACKAGE,'--tool-id','game_runtime')
        newer=self.home/'Newer';shutil.copytree(root,newer)
        metadata=json.loads((newer/'BUNDLE.json').read_text());metadata.update(tool_id='newer',bundle_id='v0.4.2')
        (newer/'BUNDLE.json').write_text(json.dumps(metadata))
        registrations=self.steam/'compatibilitytools.d'
        (registrations/'newer.vdf').write_text('"compatibilitytools" { "compat_tools" { "newer" { "install_path" '+json.dumps(str(newer/'compat_tool'))+' } } }')
        (registrations/'game_runtime.vdf').unlink();shutil.rmtree(root)
        record=menu.lookup(self.library_id,F.PACKAGE)
        command=menu.launch(record['id'])
        result=subprocess.run(command,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn(str(newer),json.loads(self.runlog.read_text()))
        variant=self.home/'Compatible-custom';shutil.copytree(newer,variant)
        metadata.update(tool_id='custom_variant',ndk=True)
        (variant/'BUNDLE.json').write_text(json.dumps(metadata))
        variant_registration=registrations/'custom_variant.vdf'
        variant_registration.write_text('"compatibilitytools" { "compat_tools" { "custom_variant" { "install_path" '+json.dumps(str(variant/'compat_tool'))+' } } }')
        fakebin=self.home/'bin';fakebin.mkdir(exist_ok=True)
        F.library_tests.script(fakebin/'zenity','#!/bin/sh\nexit 1\n')
        os.environ['PATH']=str(fakebin)+os.pathsep+os.environ['PATH']
        receipt=(menu.directory()/(record['id']+'.json')).read_bytes()
        self.assertIsNone(menu.launch(record['id']))  # runtime-selection cancellation
        self.assertEqual((menu.directory()/(record['id']+'.json')).read_bytes(),receipt)
        variant_registration.unlink()
        (newer/'compat_tool/sysbake/system/packages.xml').write_text('independent sysbake identity')
        with self.assertRaisesRegex(ValueError,'unavailable'):menu.launch(record['id'])

    def test_retained_data_inside_tool_blocks_removal_and_replacement(self):
        self.app();root=self.tool();path=self.profile(root/'custom-data'/F.PACKAGE,managed=True)
        env=F.profiles.Environment(tools=False)
        profile=F.profiles.find(F.profiles.discover(env)[0],str(path))
        record=retention.record_for(profile);retention.write(record)
        command=[sys.executable,str(TOOLS/'lepton-manage-installs')]
        for args in (['--remove','game_runtime','--execute'],['--check-free','game_runtime']):
            result=subprocess.run(command+args,capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0);self.assertIn('Protected app data',result.stderr)
            self.assertTrue(path.exists());self.assertTrue(root.exists())
        self.leptron('retained','remove',record['id'],'--yes')
        result=subprocess.run(command+['--check-free','game_runtime'],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)

if __name__=='__main__':unittest.main()
